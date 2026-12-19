"""Turn parsed Pikalytics pages into the three per-source datasets.

Sources stay separate:
  showdown_ladder.json  Pikalytics' Pokemon Showdown battle usage
                        (overview table + ladder detail sections)
  tournament.json       Pikalytics' tournament team sheet builds (builds pages)
  ingame_ranked.json    Pikalytics' in-game ranked top nature and Stat Points
                        (ladder detail pages)

Nothing is guessed. A section the page does not publish is null, and every
name is checked against the local Pokemon Showdown simulator.
"""

from .validation import run_checks


def _identity(name: str, species: dict) -> dict:
    """Human-readable identity for a Pokemon, including form and Mega details."""
    info = species.get(name)
    if not info or not info.get("found"):
        return {"name": name, "resolved": False}
    return {
        "name": name,
        "resolved": True,
        "showdown_name": info["showdown_name"],
        "national_dex": info["national_dex"],
        "base_species": info["base_species"],
        "form": info["form"],
        "is_mega": info["is_mega"],
        "mega_stone": info["mega_stone"],
        "team_species": info["team_species"],
        "name_differs_from_showdown": info["aliased"],
    }


def _slug(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[1]


def _unique(items, key):
    seen, out = set(), []
    for item in items:
        k = key(item)
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out


def _collect_names(overview, ladder_pages, builds_pages):
    species, items, abilities, moves, natures = set(), set(), set(), set(), set()
    for row in overview["rows"]:
        species.add(row["name"])
    for page in ladder_pages.values():
        if page is None:
            continue
        species.add(page["page_name"])
        ladder = page["showdown_ladder"]
        species.update(t["name"] for t in ladder["teammates"])
        moves.update(m["name"] for m in ladder["moves"])
        items.update(i["name"] for i in ladder["items"])
        abilities.update(a["name"] for a in ladder["abilities"])
        for paired in page["paired_teammates"].values():
            species.update(p["name"] for p in paired)
        if page["ingame_ranked"]:
            natures.add(page["ingame_ranked"]["top_nature"]["name"])
    for page in builds_pages.values():
        if page is None:
            continue
        species.add(page["page_name"])
        for build in page["builds"]:
            moves.update(build["moves"])
    return {
        "species": sorted(species),
        "items": sorted(items),
        "abilities": sorted(abilities),
        "moves": sorted(moves),
        "natures": sorted(natures),
    }


def build_datasets(ruleset, overview, ladder_pages, builds_pages, simulator_dir, retrieved_at):
    """Return {filename: data} for the three datasets, plus '_counts' for the manifest."""
    check = lambda request: run_checks(simulator_dir, ruleset.showdown_format, dict(request, level=ruleset.level))
    names = _collect_names(overview, ladder_pages, builds_pages)

    # Pass 1: resolve species, items and natures; split build headings into item + ability.
    built_pages = {slug: page for slug, page in builds_pages.items() if page is not None}
    heading_requests = [
        {"species": page["page_name"], "text": build["heading_text"]}
        for page in built_pages.values()
        for build in page["builds"]
    ]
    pass1 = check(
        {
            "species": names["species"],
            "items": names["items"],
            "natures": names["natures"],
            "headings": heading_requests,
        },
    )
    items = pass1["items"]
    natures = pass1["natures"]
    headings = iter(pass1["headings"])

    tournament_builds = {}
    for slug, page in built_pages.items():
        resolved = []
        for build in page["builds"]:
            candidates = next(headings)["candidates"]
            if len(candidates) == 1:
                split = {"status": "resolved", **candidates[0]}
            else:
                split = {
                    "status": "ambiguous" if candidates else "unresolved",
                    "item": None,
                    "ability": None,
                }
            resolved.append({**build, "split": split})
        tournament_builds[slug] = {**page, "builds": resolved}

    # Mega species named by a build's item are checked too.
    mega_names = {m for info in items.values() for m in (info.get("mega_species") or [])}

    # Pass 2: move legality, ability legality, and full-set legality of resolved builds.
    move_requests = [
        {"species": page["page_name"], "move": mv}
        for page in tournament_builds.values()
        for build in page["builds"]
        for mv in build["moves"]
    ]
    ability_requests = []
    for page in ladder_pages.values():
        if page is None:
            continue
        team = page["page_name"]
        move_requests += [{"species": team, "move": m["name"]} for m in page["showdown_ladder"]["moves"]]
        ability_requests += [{"species": team, "ability": a["name"]} for a in page["showdown_ladder"]["abilities"]]
    build_requests = [
        {
            "species": page["page_name"],
            "item": build["split"]["item"],
            "ability": build["split"]["ability"],
            "moves": build["moves"],
        }
        for page in tournament_builds.values()
        for build in page["builds"]
        if build["split"]["status"] == "resolved"
    ]
    pass2 = check(
        {
            "species": sorted(set(names["species"]) | mega_names),
            "moves": _unique(move_requests, lambda r: (r["species"], r["move"])),
            "abilities": _unique(ability_requests, lambda r: (r["species"], r["ability"])),
            "builds": build_requests,
        },
    )
    species = pass2["species"]
    move_result = {(r["species"], r["requested"]): r for r in pass2["moves"]}
    ability_result = {(r["species"], r["requested"]): r for r in pass2["abilities"]}
    build_result = {
        (r["species"], r["item"], r["ability"], tuple(r["moves"])): r for r in pass2["builds"]
    }

    def move_entry(team, name):
        r = move_result.get((team, name))
        legal = r["legal"] if r and r.get("found") else None
        return {"name": name, "legal": legal}

    # ----------------------------------------------------- showdown ladder
    ladder_entries = []
    for row in overview["rows"]:
        page = ladder_pages.get(_slug(row["ai_url"]))
        team = page["page_name"] if page else row["name"]
        entry = {
            "rank": row["rank"],
            "pokemon": _identity(row["name"], species),
            "usage_percent": row["usage_percent"],
            "win_rate_percent": row["win_rate_percent"],
            "record": row["record"],
            "detail_page": row["ai_url"],
            "detail_page_fetched": page is not None,
            "moves": None,
            "items": None,
            "abilities": None,
            "teammates": None,
        }
        if page is not None:
            ladder = page["showdown_ladder"]
            entry["moves"] = [
                {**move_entry(team, m["name"]), "percent": m["percent"]} for m in ladder["moves"]
            ]
            entry["items"] = [
                {"name": i["name"], "percent": i["percent"], "legal": bool(items.get(i["name"], {}).get("found"))}
                for i in ladder["items"]
            ]
            entry["abilities"] = [
                {
                    "name": a["name"],
                    "percent": a["percent"],
                    "legal": (ability_result.get((team, a["name"])) or {}).get("legal"),
                }
                for a in ladder["abilities"]
            ]
            entry["teammates"] = [
                {"pokemon": _identity(t["name"], species), "percent": t["percent"]}
                for t in ladder["teammates"]
            ]
            # A list where most abilities are illegal for this Pokemon is a provider problem,
            # not a one-off. Keep the data, but say so next to it.
            flagged = [a for a in entry["abilities"] if a["legal"] is False]
            if len(entry["abilities"]) >= 10 and len(flagged) * 2 > len(entry["abilities"]):
                entry["abilities_data_warning"] = (
                    f"{len(flagged)} of {len(entry['abilities'])} listed abilities are not "
                    "legal for this Pokemon in the local Showdown format. The published "
                    "distribution looks format-wide rather than per Pokemon."
                )
        ladder_entries.append(entry)

    ladder_file = {
        "source_id": "showdown_ladder",
        "source_name": "Pikalytics - Pokemon Showdown battle usage",
        "format_code": ruleset.pikalytics_format_code,
        "regulation": ruleset.regulation_code,
        "data_updated": overview["data_updated"],
        "retrieved_at": retrieved_at,
        "rating_cutoff": None,
        "rating_cutoff_note": ruleset.rating_cutoff_note["ladder"],
        "pokemon": ladder_entries,
    }

    # ----------------------------------------------------------- tournament
    tournament_entries = []
    for slug in sorted(tournament_builds):
        page = tournament_builds[slug]
        team = page["page_name"]
        ladder_page = ladder_pages.get(slug)
        paired_map = ladder_page["paired_teammates"] if ladder_page else {}
        builds_out = []
        for build in page["builds"]:
            item = build["split"]["item"]
            ability = build["split"]["ability"]
            mega = items.get(item, {}).get("mega_species") if item else None
            battle_species = mega[0] if mega else team
            full = build_result.get((team, item, ability, tuple(build["moves"])))
            paired = paired_map.get(build["share_percent"])
            builds_out.append(
                {
                    "category": build["category"],
                    "number": build["number"],
                    "share_percent": build["share_percent"],
                    "team_species": _identity(team, species),
                    "battle_form": _identity(battle_species, species),
                    "item": item,
                    "item_legal": bool(items.get(item, {}).get("found")) if item else None,
                    "ability": ability,
                    "heading_text": build["heading_text"],
                    "split_status": build["split"]["status"],
                    "moves": [move_entry(team, m) for m in build["moves"]],
                    "record": build["record"],
                    "win_rate_percent": build["win_rate_percent"],
                    "top_finish": build["top_finish"],
                    "paired_teammates": (
                        [{"pokemon": _identity(p["name"], species), "percent": p["percent"]} for p in paired]
                        if paired is not None
                        else None
                    ),
                    "full_set_legal": full["legal"] if full else None,
                    "full_set_problems": full["problems"] if full else None,
                }
            )
        tournament_entries.append(
            {
                "pokemon": _identity(team, species),
                "tournament_teams_sampled": page["tournament_teams"],
                "builds": builds_out,
            }
        )
    tournament_file = {
        "source_id": "tournament",
        "source_name": "Pikalytics - tournament team sheets",
        "format_code": ruleset.pikalytics_format_code,
        "regulation": ruleset.regulation_code,
        "retrieved_at": retrieved_at,
        "rating_cutoff": None,
        "rating_cutoff_note": ruleset.rating_cutoff_note["tournament"],
        "available": ruleset.tournament_builds,
        "note": None if ruleset.tournament_builds else (
            "Pikalytics serves tournament builds only for its default format. "
            "This ruleset has none on the AI endpoints, so none are recorded."
        ),
        "pokemon": tournament_entries,
    }

    # ------------------------------------------------------- in-game ranked
    ranked_entries = []
    for row in overview["rows"]:
        page = ladder_pages.get(_slug(row["ai_url"]))
        ranked = page["ingame_ranked"] if page else None
        if not ranked:
            continue
        nature = ranked["top_nature"]
        ranked_entries.append(
            {
                "pokemon": _identity(row["name"], species),
                "captured": ranked["captured"],
                "top_nature": {
                    "name": nature["name"],
                    "percent": nature["percent"],
                    "legal": bool(natures.get(nature["name"], {}).get("found")),
                },
                "top_stat_points": ranked["top_stat_points"],
            }
        )
    ranked_file = {
        "source_id": "ingame_ranked",
        "source_name": "Pikalytics - in-game ranked data",
        "format_code": ruleset.pikalytics_format_code,
        "regulation": ruleset.regulation_code,
        "retrieved_at": retrieved_at,
        "rating_cutoff": None,
        "rating_cutoff_note": ruleset.rating_cutoff_note["ingame_ranked"],
        "note": "Only the top nature and top Stat Point spread are published for each Pokemon.",
        "pokemon": ranked_entries,
    }

    all_builds = [b for e in tournament_entries for b in e["builds"]]
    ladder_moves = [m for e in ladder_entries for m in (e["moves"] or [])]
    ladder_abilities = [a for e in ladder_entries for a in (e["abilities"] or [])]
    counts = {
        "showdown_ladder_pokemon": len(ladder_entries),
        "showdown_ladder_detail_pages": sum(1 for p in ladder_pages.values() if p is not None),
        "showdown_ladder_moves_flagged_illegal": sum(1 for m in ladder_moves if m["legal"] is False),
        "showdown_ladder_abilities_flagged_illegal": sum(1 for a in ladder_abilities if a["legal"] is False),
        "tournament_pokemon": len(tournament_entries),
        "tournament_builds": len(all_builds),
        "tournament_builds_heading_unresolved": sum(
            1 for b in all_builds if b["split_status"] != "resolved"
        ),
        "tournament_builds_full_set_flagged_illegal": sum(
            1 for b in all_builds if b["full_set_legal"] is False
        ),
        "tournament_moves_flagged_illegal": sum(
            1 for b in all_builds for m in b["moves"] if m["legal"] is False
        ),
        "ingame_ranked_pokemon": len(ranked_entries),
    }
    return {
        "showdown_ladder.json": ladder_file,
        "tournament.json": tournament_file,
        "ingame_ranked.json": ranked_file,
        "_counts": counts,
    }
