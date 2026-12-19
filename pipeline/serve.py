"""Local server for the counter page.

Serves counter/counter.html on 127.0.0.1 and a small JSON API:
  GET  /api/rulesets              -> list of rulesets
  GET  /api/data?ruleset=ID       -> saved ladder and in-game data for a ruleset
  POST /api/refresh?ruleset=ID    -> runs the pipeline refresh (cached, rate-limited) from Pikalytics

Only known ruleset ids are accepted. POST needs the header X-Counter-Client: 1, which a
cross-site page cannot send without a preflight this server never grants, so other sites
cannot trigger a fetch. The server binds to 127.0.0.1 only.
"""

import json
import logging
import threading
from argparse import Namespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config
from .build_counter import OUTPUT as COUNTER_HTML
from .rulesets import list_rulesets, load_ruleset, RulesetError

log = logging.getLogger("pipeline.serve")
REFRESH_LOCK = threading.Lock()
EXIT_MESSAGES = {
    0: "Refreshed from Pikalytics.",
    1: "Bad request for this ruleset.",
    2: "Some Pikalytics pages failed; the saved data was not replaced.",
    3: "Pikalytics returned a bot challenge. Nothing was fetched past it. Try again later.",
    4: "Pokemon Showdown is not built. Run setup.sh.",
}


def _json(handler, status, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(data)


def make_handler(simulator: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "CounterServer/0.1"

        def log_message(self, fmt, *args):  # quieter than the default
            log.info("%s - %s", self.address_string(), fmt % args)

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _ruleset_from(self, query):
            ids = query.get("ruleset", [""])[0]
            if ids not in list_rulesets():
                return None
            try:
                return load_ruleset(ids)
            except RulesetError:
                return None

        def do_GET(self):
            if not self._host_ok():
                return _json(self, 403, {"error": "Only local access is allowed."})
            url = urlparse(self.path)
            query = parse_qs(url.query)
            if url.path in ("/", "/counter.html"):
                if not COUNTER_HTML.exists():
                    return _json(self, 404, {"error": "counter.html not built. Run: python3 -m pipeline counter-html"})
                data = COUNTER_HTML.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if url.path == "/api/rulesets":
                items = []
                for rid in list_rulesets():
                    r = load_ruleset(rid)
                    items.append({"id": r.id, "regulation_code": r.regulation_code, "description": r.description})
                return _json(self, 200, {"rulesets": items})
            if url.path == "/api/data":
                ruleset = self._ruleset_from(query)
                if ruleset is None:
                    return _json(self, 404, {"error": "Unknown ruleset."})
                folder = ruleset.output_dir
                ladder_file = folder / "showdown_ladder.json"
                if not ladder_file.exists():
                    return _json(self, 404, {"error": f"No saved data for {ruleset.id}. Fetch it first."})
                ingame_file = folder / "ingame_ranked.json"
                return _json(self, 200, {
                    "ladder": json.loads(ladder_file.read_text(encoding="utf-8")),
                    "ingame": json.loads(ingame_file.read_text(encoding="utf-8")) if ingame_file.exists() else None,
                })
            return _json(self, 404, {"error": "Not found."})

        def do_POST(self):
            if not self._host_ok():
                return _json(self, 403, {"error": "Only local access is allowed."})
            url = urlparse(self.path)
            if url.path != "/api/refresh":
                return _json(self, 404, {"error": "Not found."})
            if self.headers.get("X-Counter-Client") != "1":
                return _json(self, 403, {"error": "Missing X-Counter-Client header."})
            ruleset = self._ruleset_from(parse_qs(url.query))
            if ruleset is None:
                return _json(self, 404, {"error": "Unknown ruleset."})
            if not REFRESH_LOCK.acquire(blocking=False):
                return _json(self, 409, {"error": "A refresh is already running."})
            try:
                from .cli import refresh  # imported here to avoid a circular import at load time
                ns = Namespace(ruleset=ruleset.id, max_age=config.DEFAULT_MAX_AGE_SECONDS, offline=False,
                               simulator=simulator, output=None, allow_partial=False)
                code = refresh(ns)
            except Exception as err:  # report, don't crash the server
                log.exception("refresh failed")
                code = -1
                message = f"Refresh failed: {err}"
            else:
                message = EXIT_MESSAGES.get(code, f"Refresh stopped with exit code {code}.")
            finally:
                REFRESH_LOCK.release()
            return _json(self, 200 if code == 0 else 502, {"ok": code == 0, "exit_code": code, "message": message})

    return Handler


def serve(port: int, simulator: str) -> None:
    if not COUNTER_HTML.exists():
        from .build_counter import build_counter_html
        build_counter_html(simulator)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(simulator))
    print(f"Counter page: http://127.0.0.1:{port}/  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
