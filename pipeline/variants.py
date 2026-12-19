"""Set variants for kept teams: each team gets alternative sets, played against each other.

For every kept team and every Pokemon on it, a variant re-draws the moves and the item from
that Pokemon's published Pikalytics lists (weighted by usage). Ability, nature and Stat
Points stay as in the original set: Pikalytics publishes only the top nature and top
spread, so there is no published alternative to draw from.

Round robin: every variant plays every variant of every other team, `games_per_pair`
times, sides alternating. A variant's win rate is wins / games. Each team keeps its best
variant (highest win rate, then most wins).
"""

import json
import random
from datetime import datetime, timezone
from pathlib import Path

from .teams import _weighted_pick, _weighted_sample, load_pool, run_battles, _node, HELPER


def _signature(team):
    return tuple((s["species"], s["item"], tuple(sorted(s["moves"]))) for s in team)


def make_variants(team, pool_by_species, rng, count, sim_dir, showdown_format, attempts_limit=200):
    """`count` distinct, legal variants of one team (none identical to the original or each other)."""
    seen = {_signature(team)}
    out = []
    attempts = 0
    while len(out) < count and attempts < attempts_limit:
        batch = []
        for _ in range(20):
            attempts += 1
            used_items = set()
            variant = []
            for s in team:
                p = pool_by_species[s["species"]]
                items = [i for i in p["items"] if i[0] not in used_items] or p["items"]
                item = _weighted_pick(rng, items)
                used_items.add(item)
                variant.append({**s, "item": item, "moves": _weighted_sample(rng, p["moves"], 4)})
            if _signature(variant) not in seen:
                batch.append(variant)
                seen.add(_signature(variant))
        if not batch:
            continue
        results = _node(HELPER, sim_dir, {"format": showdown_format, "teams": batch}, 600)["teams"]
        for variant, problems in zip(batch, results):
            if problems is None and len(out) < count:
                out.append(variant)
    if len(out) < count:
        raise RuntimeError(f"Only {len(out)} legal variants found for a team; needed {count}.")
    return out


def run_variants(ruleset, data_dir: Path, sim_dir: str, out_dir: Path, params: dict, log) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(params["seed"])
    source = json.loads(Path(params["teams_file"]).read_text(encoding="utf-8"))
    pool, _ = load_pool(data_dir, params["pool_size"], params["moves_pool"])
    pool_by_species = {p["species"]: p for p in pool}
    missing = sorted({s["species"] for t in source for s in t["sets"]} - set(pool_by_species))
    if missing:
        raise RuntimeError(f"Pokemon not in the usable pool, so no alternatives can be drawn: {missing}")

    teams = [t["sets"] for t in source]
    variants, owner = [], []
    for ti, team in enumerate(teams):
        for v in make_variants(team, pool_by_species, rng, params["variants_per_team"], sim_dir, ruleset.showdown_format):
            variants.append(v)
            owner.append(ti)
    log(f"Variants: {len(variants)} ({params['variants_per_team']} per team) from {len(teams)} teams")

    battles = []
    for a in range(len(variants)):
        for b in range(a + 1, len(variants)):
            if owner[a] == owner[b]:
                continue
            for g in range(params["games_per_pair"]):
                p1, p2 = (a, b) if g % 2 == 0 else (b, a)
                battles.append({"id": len(battles), "p1": p1, "p2": p2,
                                "seed": [rng.randrange(65536) for _ in range(4)],
                                "ai1": [rng.randrange(65536) for _ in range(4)],
                                "ai2": [rng.randrange(65536) for _ in range(4)]})
    log(f"Battles: {len(battles)}; simulating...")
    results = run_battles(sim_dir, ruleset.showdown_format, variants, battles, params["timeout_ms"])
    log("Battles finished")

    by_id = {r["id"]: r for r in results}
    rec = [{"wins": 0, "losses": 0, "ties": 0, "errors": 0, "games": 0} for _ in variants]
    for bt in battles:
        winner = by_id[bt["id"]]["winner"]
        for side, idx in (("p1", bt["p1"]), ("p2", bt["p2"])):
            r = rec[idx]
            if winner == "error":
                r["errors"] += 1
                continue
            r["games"] += 1
            if winner == "tie":
                r["ties"] += 1
            elif winner == side:
                r["wins"] += 1
            else:
                r["losses"] += 1
    for r in rec:
        r["winrate"] = round(r["wins"] / r["games"], 4) if r["games"] else None

    def view(i):
        return {"variant": i, "team_index": owner[i], "origin": source[owner[i]]["origin"],
                "winrate": rec[i]["winrate"], "wins": rec[i]["wins"], "losses": rec[i]["losses"],
                "ties": rec[i]["ties"], "games": rec[i]["games"],
                "pokemon": [s["species"] for s in variants[i]], "sets": variants[i]}

    best = []
    for ti in range(len(teams)):
        cands = [i for i in range(len(variants)) if owner[i] == ti]
        win = max(cands, key=lambda i: (rec[i]["winrate"] or 0, rec[i]["wins"], -i))
        best.append({"team": ti + 1, "origin": source[ti]["origin"], **view(win)})

    manifest = {
        "ruleset": ruleset.id, "format": ruleset.showdown_format,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parameters": params, "teams": len(teams), "variants": len(variants),
        "battles": len(battles), "battle_outcomes": {k: sum(1 for r in results if r["winner"] == k)
                                                     for k in {r["winner"] for r in results}},
        "note": ("Nature and Stat Points are kept from the original set: Pikalytics publishes only the top "
                 "nature and top spread. Ability is kept too. Win rate = wins / games in the round robin."),
    }
    files = {
        "manifest.json": manifest,
        "variants.json": [view(i) for i in range(len(variants))],
        "best_sets.json": best,
        "battles.json": [{**bt, "winner": r["winner"], "turns": r["turns"]} for bt, r in zip(battles, results)],
    }
    for name, data in files.items():
        (out_dir / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest, best
