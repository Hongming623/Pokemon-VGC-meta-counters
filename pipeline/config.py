"""Settings shared by every ruleset. Per-format settings live in pipeline/rulesets/."""

import os
from pathlib import Path

PIPELINE_VERSION = "0.1.0"

# Pikalytics. Only the AI Markdown endpoints (/ai/...) and the sitemap are used.
# /api/... list endpoints are behind a Cloudflare challenge and are not used.
BASE_URL = "https://www.pikalytics.com"
SITEMAP_PATH = "/ai-sitemap.xml"
USER_AGENT = "PokemonVGC-Ruleset-Pipeline/0.2 (data pipeline; +respects robots.txt)"

# Politeness: one request at a time, at least this many seconds apart.
MIN_REQUEST_INTERVAL_SECONDS = 1.0
REQUEST_TIMEOUT_SECONDS = 30
MAX_RETRIES = 3
MAX_RETRY_AFTER_SECONDS = 60
# Pikalytics sends Cache-Control: max-age=86400 on these pages.
DEFAULT_MAX_AGE_SECONDS = 24 * 60 * 60

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache"

# Local Pokemon Showdown checkout (run setup.sh first). Override with SHOWDOWN_DIR.
DEFAULT_SHOWDOWN_DIR = os.environ.get(
    "SHOWDOWN_DIR", "/Users/hongmingweiming/Downloads/pokemon-showdown-master"
)
