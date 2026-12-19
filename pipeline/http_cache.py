"""Polite, cached HTTP GET for Pikalytics.

- One request at a time, spaced by MIN_REQUEST_INTERVAL_SECONDS.
- Responses are cached on disk; entries younger than max_age are reused.
- 404 responses are cached too, so missing pages are not requested again.
- 429 and 5xx responses are retried with backoff (Retry-After is honoured).
- A Cloudflare managed challenge stops the run. It is never solved or bypassed.
"""

import hashlib
import json
import logging
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import config

logger = logging.getLogger(__name__)


class ChallengeError(RuntimeError):
    """The site asked for a browser challenge. The pipeline stops; it does not bypass it."""


class FetchError(RuntimeError):
    """A page could not be fetched after retries."""


class CachedClient:
    def __init__(
        self,
        cache_dir: Path = config.CACHE_DIR,
        max_age: float = config.DEFAULT_MAX_AGE_SECONDS,
        offline: bool = False,
        min_interval: float = config.MIN_REQUEST_INTERVAL_SECONDS,
    ):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.max_age = max_age
        self.offline = offline
        self.min_interval = min_interval
        self._last_request = 0.0
        self.network_requests = 0
        self.cache_hits = 0
        # When each page in use was fetched (ISO timestamps, UTC).
        self.fetched_at_values: list[str] = []

    def _cache_path(self, url: str) -> Path:
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def _read_cache(self, url: str) -> Optional[dict]:
        path = self._cache_path(url)
        if not path.exists():
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        fetched = datetime.fromisoformat(entry["fetched_at"])
        age = (datetime.now(timezone.utc) - fetched).total_seconds()
        if self.offline or age <= self.max_age:
            self.fetched_at_values.append(entry["fetched_at"])
            return entry
        return None

    def _write_cache(self, url: str, status: int, body: Optional[str]) -> None:
        entry = {
            "url": url,
            "status": status,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "body": body,
        }
        tmp = self._cache_path(url).with_suffix(".tmp")
        tmp.write_text(json.dumps(entry), encoding="utf-8")
        tmp.replace(self._cache_path(url))
        self.fetched_at_values.append(entry["fetched_at"])

    def _wait_turn(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def get(self, path_or_url: str) -> Optional[str]:
        """Return the body, or None for a page that does not exist (404)."""
        url = path_or_url if path_or_url.startswith("http") else config.BASE_URL + path_or_url
        cached = self._read_cache(url)
        if cached is not None:
            self.cache_hits += 1
            if cached["status"] == 404:
                return None
            return cached["body"]
        if self.offline:
            raise FetchError(f"Offline mode and no fresh cache for {url}")

        for attempt in range(config.MAX_RETRIES + 1):
            self._wait_turn()
            self.network_requests += 1
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": config.USER_AGENT,
                    "Accept": "text/markdown, text/plain, application/xml;q=0.9, */*;q=0.5",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=config.REQUEST_TIMEOUT_SECONDS) as resp:
                    body = resp.read().decode("utf-8")
                    status = resp.status
                    headers = resp.headers
            except urllib.error.HTTPError as err:
                status = err.code
                headers = err.headers
                body = err.read().decode("utf-8", errors="replace")
            except (urllib.error.URLError, TimeoutError) as err:
                logger.warning("Network error for %s: %s (attempt %d)", url, err, attempt + 1)
                if attempt == config.MAX_RETRIES:
                    raise FetchError(f"Network error for {url}: {err}") from err
                time.sleep(2 ** attempt)
                continue

            if headers.get("cf-mitigated") == "challenge" or "Just a moment" in body[:2000]:
                raise ChallengeError(
                    f"Pikalytics answered {url} with a Cloudflare challenge. "
                    "Stopping. This pipeline does not solve or bypass challenges."
                )
            if status == 200:
                self._write_cache(url, 200, body)
                return body
            if status == 404:
                self._write_cache(url, 404, None)
                return None
            if status == 429 or status >= 500:
                retry_after = headers.get("Retry-After")
                delay = 2 ** attempt
                if retry_after and retry_after.isdigit():
                    delay = min(int(retry_after), config.MAX_RETRY_AFTER_SECONDS)
                logger.warning("HTTP %s for %s; retrying in %ss", status, url, delay)
                if attempt == config.MAX_RETRIES:
                    break
                time.sleep(delay)
                continue
            raise FetchError(f"HTTP {status} for {url}")
        raise FetchError(f"Giving up on {url} after {config.MAX_RETRIES} retries")
