"""Builds counter/counter.html: the counter-generator page with the simulator's type data inserted.

The page is static: open it in a browser, load a ladder file, get counters. Rebuild after a
simulator update so the type and move data stays current.
"""

import json
import subprocess
from pathlib import Path

from .validation import ShowdownUnavailable

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "counter" / "template.html"
OUTPUT = ROOT / "counter" / "counter.html"
EXPORTER = Path(__file__).resolve().parent / "export_counter_data.js"


def export_type_data(sim_dir) -> dict:
    proc = subprocess.run(["node", str(EXPORTER), str(sim_dir)], capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise ShowdownUnavailable(f"export_counter_data.js failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def embedded_meta(ruleset_id: str):
    """Saved ladder and in-game data for a ruleset, or None if it hasn't been fetched."""
    folder = ROOT / "data" / ruleset_id
    ladder = folder / "showdown_ladder.json"
    if not ladder.exists():
        return None
    ingame = folder / "ingame_ranked.json"
    return {
        "ladder": json.loads(ladder.read_text(encoding="utf-8")),
        "ingame": json.loads(ingame.read_text(encoding="utf-8")) if ingame.exists() else None,
    }


def build_counter_html(sim_dir, output: Path = OUTPUT, embed: str = None) -> Path:
    """Build the page. `embed` is a ruleset id whose saved data is built in (None = no built-in data)."""
    data = export_type_data(sim_dir)
    template = TEMPLATE.read_text(encoding="utf-8")
    for placeholder in ("__TYPE_DATA__", "__EMBEDDED__"):
        if template.count(placeholder) != 1:
            raise RuntimeError(f"Template must contain the {placeholder} placeholder exactly once.")
    embedded = embedded_meta(embed) if embed else None
    html = template.replace("__TYPE_DATA__", json.dumps(data, separators=(",", ":")))
    html = html.replace("__EMBEDDED__", json.dumps(embedded, separators=(",", ":")) if embedded else "null")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")
    return output
