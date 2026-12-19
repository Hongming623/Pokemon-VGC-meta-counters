"""Legality checks through the local Pokemon Showdown simulator (validate_sets.js)."""

import json
import shutil
import subprocess
from pathlib import Path

HELPER = Path(__file__).resolve().parent / "validate_sets.js"


class ShowdownUnavailable(RuntimeError):
    pass


def run_checks(sim_dir: str, showdown_format: str, request: dict) -> dict:
    """Send one request to the simulator helper and return its JSON response."""
    if shutil.which("node") is None:
        raise ShowdownUnavailable("Node.js is not installed. Run setup.sh first.")
    sim = Path(sim_dir)
    if not (sim / "dist" / "sim" / "index.js").exists():
        raise ShowdownUnavailable(
            f"Pokemon Showdown is not built at {sim}. Run setup.sh first, or set SHOWDOWN_DIR."
        )
    payload = dict(request, format=showdown_format)
    proc = subprocess.run(
        ["node", str(HELPER), str(sim)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=600,
    )
    if proc.returncode != 0:
        raise ShowdownUnavailable(f"validate_sets.js failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def simulator_version(sim_dir: str) -> str:
    package = Path(sim_dir) / "package.json"
    try:
        return json.loads(package.read_text(encoding="utf-8")).get("version", "unknown")
    except (OSError, json.JSONDecodeError):
        return "unknown"
