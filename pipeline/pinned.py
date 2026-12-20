"""A pinned copy of the derived Pikalytics datasets, kept in git (data/pinned/<ruleset>/).

Refresh never writes here, so the pinned copy stays the same until someone runs `pin` again.
The server restores it into data/<ruleset>/ when those files are missing, so the site still
works when Pikalytics is down and nothing has been fetched yet.
"""

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import config

PINNED_FILES = ["showdown_ladder.json", "tournament.json", "ingame_ranked.json", "manifest.json"]


def pinned_dir(ruleset_id: str) -> Path:
    return config.ROOT / "data" / "pinned" / ruleset_id


def data_dir(ruleset_id: str) -> Path:
    return config.ROOT / "data" / ruleset_id


def pin(ruleset_id: str) -> Path:
    """Copy the current derived datasets of a ruleset into data/pinned/<ruleset>/."""
    src = data_dir(ruleset_id)
    missing = [f for f in PINNED_FILES[:3] if not (src / f).exists()]
    if missing:
        raise FileNotFoundError(f"Cannot pin {ruleset_id}: missing {', '.join(missing)} in {src}")
    out = pinned_dir(ruleset_id)
    out.mkdir(parents=True, exist_ok=True)
    for name in PINNED_FILES:
        if (src / name).exists():
            shutil.copy2(src / name, out / name)
    pinned_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8")) if (out / "manifest.json").exists() else {}
    (out / "PINNED.txt").write_text(
        f"Pinned copy of {ruleset_id} Pikalytics data, saved {pinned_at}.\n"
        "This folder is committed to git. Refresh does not change it. Run `python3 -m pipeline pin --ruleset "
        f"{ruleset_id}` to replace it, or `python3 -m pipeline use-pinned --ruleset {ruleset_id}` to restore it.\n"
        f"Source data was fetched at: {manifest.get('generated_at', 'unknown')}\n",
        encoding="utf-8")
    return out


def has_pinned(ruleset_id: str) -> bool:
    return all((pinned_dir(ruleset_id) / f).exists() for f in PINNED_FILES[:3])


def restore_pinned(ruleset_id: str, force: bool = False) -> bool:
    """Copy the pinned datasets into data/<ruleset>/. Returns True if anything was copied.

    Without `force`, files that already exist are left alone.
    """
    if not has_pinned(ruleset_id):
        return False
    dst = data_dir(ruleset_id)
    dst.mkdir(parents=True, exist_ok=True)
    copied = False
    for name in PINNED_FILES:
        src_file = pinned_dir(ruleset_id) / name
        if src_file.exists() and (force or not (dst / name).exists()):
            shutil.copy2(src_file, dst / name)
            copied = True
    return copied
