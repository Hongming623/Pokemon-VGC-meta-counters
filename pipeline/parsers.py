"""Parsers for Pikalytics AI Markdown pages.

Each parser returns plain data taken from the page. Anything it does not
recognise is left out, never guessed. A page that does not identify the
expected format raises ParseError.
"""

import re
from decimal import Decimal
from typing import Optional
from urllib.parse import unquote

class ParseError(ValueError):
    pass


def _percent(text: str) -> float:
    """Keep the published precision, e.g. '98.596' -> 98.596, '52.49' -> 52.49."""
    return float(Decimal(text))


def _section(markdown: str, title: str) -> str:
    """Text under '## title' up to the next level-2 heading ('' if absent)."""
    match = re.search(rf"^## {re.escape(title)}\s*$", markdown, re.M)
    if not match:
        return ""
    rest = markdown[match.end():]
    nxt = re.search(r"^## ", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


_NAME_PCT_LINE = re.compile(r"^- \*\*(.+?)\*\*: ([\d.]+)%\s*$", re.M)


def _name_percent_list(section_text: str) -> list[dict]:
    return [
        {"name": name.strip(), "percent": _percent(pct)}
        for name, pct in _NAME_PCT_LINE.findall(section_text)
    ]


# ---------------------------------------------------------------- overview

_OVERVIEW_ROW = re.compile(
    r"^\|\s*(\d+)\s*\|\s*\*\*(.+?)\*\*\s*\|\s*([\d.]+)%\s*\|\s*([\d.]+)%\s*\|\s*(\d+)-(\d+)(?:-(\d+))?\s*\|"
    r".*?\[AI\]\((https://www\.pikalytics\.com/ai/[^)\s]+)\)",
    re.M,
)


def _record(wins: str, losses: str, ties: Optional[str]) -> dict:
    record = {"wins": int(wins), "losses": int(losses)}
    if ties is not None:
        record["ties"] = int(ties)
    return record


def parse_overview(markdown: str, format_code: str) -> dict:
    """Showdown ladder roster and usage from a format's overview page."""
    code = re.search(r"\*\*Format Code\*\*:\s*`([\w-]+)`", markdown)
    if not code or code.group(1) != format_code:
        raise ParseError(f"Overview does not identify {format_code}")
    updated = re.search(r"\*\*Data Updated\*\*:\s*(\d{4}-\d{2}-\d{2})", markdown)
    table = _section(markdown, "Best 50 Pokemon by Usage")
    rows = []
    for m in _OVERVIEW_ROW.finditer(table):
        rows.append(
            {
                "rank": int(m.group(1)),
                "name": m.group(2).strip(),
                "usage_percent": _percent(m.group(3)),
                "win_rate_percent": _percent(m.group(4)),
                "record": _record(m.group(5), m.group(6), m.group(7)),
                "ai_url": m.group(8),
            }
        )
    if not rows:
        raise ParseError("Overview ladder table not found or empty")
    if [r["rank"] for r in rows] != list(range(1, len(rows) + 1)):
        raise ParseError("Overview ranks are not consecutive")
    return {
        "data_updated": updated.group(1) if updated else None,
        "rows": rows,
    }


# ------------------------------------------------------- ladder detail page

_TOP_LADDER = re.compile(
    r"\*\*Top on ladder\*\*:\s*([A-Za-z]+) nature \(([\d.]+)%\),\s*"
    r"([\d]+ [A-Za-z]+(?: / \d+ [A-Za-z]+)*) SP spread \(([\d.]+)%\),\s*"
    r"from in-game ranked data captured (\d{4}-\d{2}-\d{2})"
)
_STAT_POINT = re.compile(r"(\d+) (HP|Atk|Def|SpA|SpD|Spe)\b")
_STAT_KEYS = {"HP": "hp", "Atk": "atk", "Def": "def", "SpA": "spa", "SpD": "spd", "Spe": "spe"}
_PAIRED = re.compile(r"^- \*\*Paired With\*\*: (.+)$", re.M)
_BUILD_HEADING = re.compile(r"^### Build (\d+): (\d+) of (\d+) teams \(([\d.]+)%\)\s*$", re.M)


def parse_ladder_detail(markdown: str, format_code: str) -> dict:
    """One Pokemon's Showdown ladder sections, in-game ranked nature/SP, and paired teammates."""
    title = re.match(r"# (.+?) - Best Builds, Moves and Teams", markdown)
    code = re.search(r"\*\*Format\*\* \|[^\n]*\(`([\w-]+)`\)", markdown)
    if not title or not code or code.group(1) != format_code:
        raise ParseError(f"Ladder detail page does not identify {format_code}")

    result = {
        "page_name": title.group(1).strip(),
        "showdown_ladder": {
            "moves": [
                {"name": e["name"], "percent": e["percent"]}
                for e in _name_percent_list(_section(markdown, "Common Moves"))
            ],
            "items": [
                {"name": e["name"], "percent": e["percent"]}
                for e in _name_percent_list(_section(markdown, "Common Items"))
            ],
            "abilities": [
                {"name": e["name"], "percent": e["percent"]}
                for e in _name_percent_list(_section(markdown, "Common Abilities"))
            ],
            "teammates": [
                {"name": e["name"], "percent": e["percent"]}
                for e in _name_percent_list(_section(markdown, "Common Teammates"))
            ],
        },
        "ingame_ranked": None,
        "paired_teammates": {},
    }

    top = _TOP_LADDER.search(markdown)
    if top:
        stats = {_STAT_KEYS[k]: int(v) for v, k in _STAT_POINT.findall(top.group(3))}
        result["ingame_ranked"] = {
            "captured": top.group(5),
            "top_nature": {"name": top.group(1), "percent": _percent(top.group(2))},
            "top_stat_points": {
                "spread": top.group(3),
                "stats": stats,
                "percent": _percent(top.group(4)),
            },
        }

    # Paired-with teammates for the tournament builds shown on this page, keyed by share percent.
    tournament = _section(markdown, "Most Common " + result["page_name"] + " Build")
    for m in _BUILD_HEADING.finditer(tournament):
        block_end = tournament.find("\n### ", m.end())
        block = tournament[m.end(): block_end if block_end != -1 else len(tournament)]
        paired = _PAIRED.search(block)
        if paired:
            result["paired_teammates"][_percent(m.group(4))] = [
                {"name": name.strip(), "percent": _percent(pct)}
                for name, pct in re.findall(r"([^,]+?) ([\d.]+)%", paired.group(1))
            ]
    return result


# ------------------------------------------------------------- builds page

_BUILD_SECTION = re.compile(
    r"^## (Build|Outlier) (\d+): (.+?) \(([\d.]+)%\)\s*$", re.M
)
_RECORD = re.compile(r"^- \*\*Tournament Record\*\*: (\d+)-(\d+) \(([\d.]+)%", re.M)
_MOVES = re.compile(r"^- \*\*Moves\*\*: (.+)$", re.M)
_TOP_FINISH = re.compile(r"^- \*\*Top Finish\*\*: (.+)$", re.M)
_TEAMS_TOTAL = re.compile(r"across ([\d,]+) tournament teams")


def parse_builds_page(markdown: str) -> dict:
    """Tournament builds for one Pokemon (tournament team sheets)."""
    title = re.match(r"# (.+?) Builds\b", markdown)
    if not title:
        raise ParseError("Builds page has no title")
    total = _TEAMS_TOTAL.search(markdown)
    builds = []
    matches = list(_BUILD_SECTION.finditer(markdown))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(markdown)
        block = markdown[m.end(): end]
        rec = _RECORD.search(block)
        moves = _MOVES.search(block)
        finish = _TOP_FINISH.search(block)
        builds.append(
            {
                "category": "standard" if m.group(1) == "Build" else "niche_outlier",
                "number": int(m.group(2)),
                "share_percent": _percent(m.group(4)),
                "heading_text": m.group(3).strip(),
                "moves": [mv.strip() for mv in moves.group(1).split(" / ")] if moves else [],
                "record": (
                    {"wins": int(rec.group(1)), "losses": int(rec.group(2))} if rec else None
                ),
                "win_rate_percent": _percent(rec.group(3)) if rec else None,
                "top_finish": finish.group(1).strip() if finish else None,
            }
        )
    return {
        "page_name": title.group(1).strip(),
        "tournament_teams": int(total.group(1).replace(",", "")) if total else None,
        "builds": builds,
    }


# ----------------------------------------------------------------- sitemap

def sitemap_slugs(xml: str, prefix: str) -> list[str]:
    """Slugs for <loc> entries under a prefix such as 'ai/builds'."""
    slugs = []
    for loc in re.findall(r"<loc>([^<]+)</loc>", xml):
        if f"/{prefix}/" in loc:
            slugs.append(unquote(loc.rsplit("/", 1)[1]))
    return sorted(set(slugs))


def slug_from_url(url: str) -> Optional[str]:
    m = re.search(r"/ai/pokemon/([^/?#]+)$", url)
    return m.group(1) if m else None
