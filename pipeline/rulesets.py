"""Rulesets: one JSON file per format in pipeline/rulesets/.

A ruleset says which Pikalytics format to read and which Pokemon Showdown format
to validate it against. Adding a ruleset means adding a JSON file, not changing code.
See README.md ("Adding a ruleset").
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import config

RULESETS_DIR = Path(__file__).resolve().parent / "rulesets"

REQUIRED_KEYS = (
    "id",
    "description",
    "regulation_code",
    "regulation_name",
    "game",
    "pikalytics_format_code",
    "pikalytics_format_name",
    "showdown_format",
    "level",
    "tournament_builds",
    "rating_cutoff_note",
)
RATING_NOTE_KEYS = ("ladder", "tournament", "ingame_ranked")


class RulesetError(ValueError):
    pass


@dataclass(frozen=True)
class Ruleset:
    id: str
    description: str
    regulation_code: str
    regulation_name: str
    game: str
    pikalytics_format_code: str
    pikalytics_format_name: str
    showdown_format: str
    level: int
    tournament_builds: bool
    rating_cutoff_note: dict

    @property
    def overview_path(self) -> str:
        return f"/ai/pokedex/{self.pikalytics_format_code}"

    @property
    def output_dir(self) -> Path:
        return config.ROOT / "data" / self.id


def _validate(data: dict, source: Path) -> None:
    missing = [k for k in REQUIRED_KEYS if k not in data]
    if missing:
        raise RulesetError(f"{source.name} is missing: {', '.join(missing)}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", data["id"]):
        raise RulesetError(f"{source.name}: id must be lowercase letters, digits, '-' or '_'")
    if data["id"] != source.stem:
        raise RulesetError(f"{source.name}: id '{data['id']}' must match the file name")
    if not re.fullmatch(r"gen\d+[a-z0-9]+", data["pikalytics_format_code"]):
        raise RulesetError(f"{source.name}: pikalytics_format_code looks wrong: {data['pikalytics_format_code']}")
    if not isinstance(data["tournament_builds"], bool):
        raise RulesetError(f"{source.name}: tournament_builds must be true or false")
    if not isinstance(data["level"], int) or not 1 <= data["level"] <= 100:
        raise RulesetError(f"{source.name}: level must be an integer from 1 to 100")
    notes = data["rating_cutoff_note"]
    if not isinstance(notes, dict) or any(k not in notes for k in RATING_NOTE_KEYS):
        raise RulesetError(f"{source.name}: rating_cutoff_note needs keys {RATING_NOTE_KEYS}")


def list_rulesets() -> list[str]:
    return sorted(p.stem for p in RULESETS_DIR.glob("*.json"))


def load_ruleset(ruleset_id: str) -> Ruleset:
    path = RULESETS_DIR / f"{ruleset_id}.json"
    if not path.exists():
        known = ", ".join(list_rulesets()) or "none"
        raise RulesetError(f"No ruleset '{ruleset_id}'. Known: {known}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as err:
        raise RulesetError(f"{path.name} is not valid JSON: {err}") from err
    _validate(data, path)
    fields = {k: data[k] for k in REQUIRED_KEYS}
    return Ruleset(**fields)


def save_ruleset(ruleset: dict) -> Path:
    """Write a new ruleset file after validating it."""
    path = RULESETS_DIR / f"{ruleset['id']}.json"
    if path.exists():
        raise RulesetError(f"{path.name} already exists")
    _validate(ruleset, path)
    path.write_text(json.dumps(ruleset, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
