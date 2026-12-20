"""Random teams from a ruleset's Pikalytics data, simulated and ranked.

Steps (all parameters on the command line; the same parameters and seed give the same run):
  1. Pool: the top N ladder Pokemon with usable data (common moves, items, abilities,
     and the published top nature and Stat Point spread).
  2. Teams: random teams of `team_size` Pokemon from the pool. Each Pokemon gets a
     usage-weighted item, ability and set of common moves. Illegal teams are rejected
     by the Showdown validator, never repaired by hand.
  3. Battles: each team plays `battles_per_team` battles against random opponents from
     the same set of teams. Both sides choose random moves, each battle has its own seed.
  4. Ranking: teams with the same Pokemon (identical set of species) are merged, keeping
     the one with the higher win rate. The top `keep` teams are kept.

Output goes to data/<ruleset>/team-runs/<run-name>/ and is never written to the
ladder or tournament datasets.
"""

import json
import os
import random
import subprocess
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .validation import ShowdownUnavailable

HELPER = Path(__file__).resolve().parent / "validate_sets.js"
BATTLER = Path(__file__).resolve().parent / "simulate_battles.js"
EXPORTER = Path(__file__).resolve().parent / "export_pokepaste.js"
IMPORTER = Path(__file__).resolve().parent / "import_pokepaste.js"
IV_MAX = {"hp": 31, "atk": 31, "def": 31, "spa": 31, "spd": 31, "spe": 31}


def _node(script: Path, sim_dir: str, payload: dict, timeout: int) -> object:
    if shutil.which("node") is None:
        raise ShowdownUnavailable("Node.js is not installed. Run setup.sh first.")
    proc = subprocess.run(
        ["node", str(script), str(sim_dir)],
        input=json.dumps(payload), capture_output=True, text=True, timeout=timeout,
    )
    if proc.returncode != 0:
        raise ShowdownUnavailable(f"{script.name} failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def load_pool(data_dir: Path, pool_size: int, moves_pool: int):
    """Usable Pokemon from the top `pool_size` ladder entries, plus a list of skipped ones."""
    ladder = json.loads((data_dir / "showdown_ladder.json").read_text(encoding="utf-8"))
    ranked = json.loads((data_dir / "ingame_ranked.json").read_text(encoding="utf-8"))
    ranked_by_name = {r["pokemon"]["name"]: r for r in ranked["pokemon"]}
    pool, skipped = [], []
    for rank, entry in enumerate(ladder["pokemon"][:pool_size], start=1):
        name = entry["pokemon"]["name"]
        if not entry["pokemon"]["resolved"]:
            skipped.append({"name": name, "reason": "not resolved by Showdown"})
            continue
        moves = [m for m in entry["moves"] or [] if m["legal"] and m["percent"] > 0][:moves_pool]
        items = [i for i in entry["items"] or [] if i["legal"] and i["percent"] > 0]
        abilities = [a for a in entry["abilities"] or [] if a["legal"] and a["percent"] > 0]
        ranked_entry = ranked_by_name.get(name)
        if not moves or not items or not abilities:
            skipped.append({"name": name, "reason": "no legal common moves, items or abilities"})
            continue
        if not ranked_entry or not ranked_entry["top_nature"]["legal"]:
            skipped.append({"name": name, "reason": "no published nature"})
            continue
        pool.append({
            "name": name,
            "rank": rank,
            "species": entry["pokemon"]["team_species"],
            "usage_percent": entry["usage_percent"],
            "moves": [(m["name"], m["percent"]) for m in moves],
            "items": [(i["name"], i["percent"]) for i in items],
            "abilities": [(a["name"], a["percent"]) for a in abilities],
            "nature": ranked_entry["top_nature"]["name"],
            "stat_points": ranked_entry["top_stat_points"]["stats"],
        })
    return pool, skipped


def _weighted_pick(rng: random.Random, options):
    names = [o[0] for o in options]
    weights = [o[1] for o in options]
    return rng.choices(names, weights=weights, k=1)[0]


def _weighted_sample(rng: random.Random, options, k):
    remaining = list(options)
    chosen = []
    while remaining and len(chosen) < k:
        name = _weighted_pick(rng, remaining)
        chosen.append(name)
        remaining = [o for o in remaining if o[0] != name]
    return chosen


def _candidate(rng: random.Random, pool, team_size: int, level: int):
    team, used_items = [], set()
    for p in rng.sample(pool, team_size):
        items = [i for i in p["items"] if i[0] not in used_items] or p["items"]
        item = _weighted_pick(rng, items)
        used_items.add(item)
        team.append({
            "species": p["species"],
            "item": item,
            "ability": _weighted_pick(rng, p["abilities"]),
            "moves": _weighted_sample(rng, p["moves"], 4),
            "nature": p["nature"],
            "evs": dict(p["stat_points"]),
            "ivs": dict(IV_MAX),
            "level": level,
        })
    return team


def generate_teams(sim_dir, showdown_format, pool, count, team_size, level, rng, max_attempts_factor=20):
    """Random legal teams, validated by Showdown. Returns (teams, rejection counts)."""
    teams, rejected = [], Counter()
    attempts = 0
    limit = count * max_attempts_factor
    while len(teams) < count and attempts < limit:
        batch = [_candidate(rng, pool, team_size, level) for _ in range(max(count - len(teams), 50))]
        attempts += len(batch)
        results = _node(HELPER, sim_dir, {"format": showdown_format, "teams": batch}, 600)["teams"]
        for team, problems in zip(batch, results):
            if problems is None and len(teams) < count:
                teams.append(team)
            elif problems:
                rejected[problems[0][:60]] += 1
    if len(teams) < count:
        raise RuntimeError(f"Only {len(teams)} legal teams after {attempts} attempts; widen the pool.")
    return teams, dict(rejected), attempts


def make_battles(count: int, battles_per_team: int, rng: random.Random):
    """Each team plays `battles_per_team` battles against distinct random opponents."""
    battles = []
    seed_bits = lambda: [rng.randrange(65536) for _ in range(4)]
    for i in range(count):
        opponents = rng.sample([j for j in range(count) if j != i], battles_per_team)
        for j in opponents:
            battles.append({"id": len(battles), "p1": i, "p2": j,
                            "seed": seed_bits(), "ai1": seed_bits(), "ai2": seed_bits()})
    return battles


WORKERS = min(8, os.cpu_count() or 1)


def run_battles(sim_dir, showdown_format, teams, battles, timeout_ms):
    """Battles are split across worker processes. Seeds are fixed per battle, so the
    result is the same whatever the number of workers."""
    if not battles:
        return []
    chunks = [battles[i::WORKERS] for i in range(WORKERS)]
    chunks = [c for c in chunks if c]
    if shutil.which("node") is None:
        raise ShowdownUnavailable("Node.js is not installed. Run setup.sh first.")
    from concurrent.futures import ThreadPoolExecutor
    limit = max(600, len(battles) * timeout_ms // 1000 + 60)

    def work(chunk):
        payload = {"format": showdown_format, "teams": teams, "battles": chunk, "timeout_ms": timeout_ms}
        proc = subprocess.run(["node", str(BATTLER), str(sim_dir)], input=json.dumps(payload),
                              capture_output=True, text=True, timeout=limit)
        if proc.returncode != 0:
            raise ShowdownUnavailable(f"simulate_battles.js failed: {proc.stderr.strip()}")
        return json.loads(proc.stdout)

    with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
        merged = [r for part in pool.map(work, chunks) for r in part]
    return sorted(merged, key=lambda r: r["id"])


def import_pokepaste(sim_dir, text):
    """Sets from pokepaste text, or raises ValueError with a message for the user."""
    result = _node(IMPORTER, sim_dir, {"text": text}, 60)
    if "error" in result:
        raise ValueError(result["error"])
    return result["sets"]


def export_pokepaste(sim_dir, teams, use_stat_points=True):
    """Pokepaste text for each team (Showdown's own export format)."""
    return _node(EXPORTER, sim_dir, {"teams": teams, "use_stat_points": use_stat_points}, 300)["pastes"]


def score_teams(teams, battles, results):
    """Per-team record from the battles where the team was side p1 (its own 10 battles)."""
    record = [{"wins": 0, "losses": 0, "ties": 0, "errors": 0} for _ in teams]
    by_id = {r["id"]: r for r in results}
    for b in battles:
        r = by_id[b["id"]]["winner"]
        rec = record[b["p1"]]
        if r == "p1":
            rec["wins"] += 1
        elif r == "p2":
            rec["losses"] += 1
        elif r == "tie":
            rec["ties"] += 1
        else:
            rec["errors"] += 1
    for i, rec in enumerate(record):
        played = rec["wins"] + rec["losses"] + rec["ties"]
        rec["battles"] = played
        rec["winrate"] = round(rec["wins"] / played, 4) if played else None
        rec["team_id"] = i
    return record


def dedupe_and_rank(teams, record, keep: int):
    """Keep one team per identical set of Pokemon (the higher win rate wins), then the top `keep`."""
    best = {}
    for i, team in enumerate(teams):
        key = tuple(sorted(s["species"] for s in team))
        rec = record[i]
        if rec["winrate"] is None:
            continue
        current = best.get(key)
        order = (rec["winrate"], rec["wins"], -i)
        if current is None or order > current[0]:
            best[key] = (order, i)
    ranked = sorted(best.values(), key=lambda x: x[0], reverse=True)
    return [i for _, i in ranked[:keep]], len(best)


def run_teams_pipeline(ruleset, data_dir: Path, sim_dir: str, out_dir: Path, params: dict, log) -> dict:
    """Full run. `params` holds the command-line parameters; they are saved with the output."""
    rng = random.Random(params["seed"])
    pool, skipped = load_pool(data_dir, params["pool_size"], params["moves_pool"])
    if len(pool) < params["team_size"]:
        raise RuntimeError(f"Only {len(pool)} usable Pokemon in the top {params['pool_size']}; need {params['team_size']}.")
    log(f"Pool: {len(pool)} usable Pokemon (skipped {len(skipped)})")

    teams, rejected, attempts = generate_teams(
        sim_dir, ruleset.showdown_format, pool, params["teams"], params["team_size"], ruleset.level, rng,
    )
    log(f"Teams: {len(teams)} legal from {attempts} candidates")

    battles = make_battles(len(teams), params["battles_per_team"], rng)
    log(f"Battles: {len(battles)} ({params['battles_per_team']} per team); simulating...")
    results = run_battles(sim_dir, ruleset.showdown_format, teams, battles, params.get("timeout_ms", 60000))
    log("Battles finished")

    record = score_teams(teams, battles, results)
    top, distinct = dedupe_and_rank(teams, record, params["keep"])
    outcomes = Counter(r["winner"] for r in results)

    def team_view(i):
        return {
            "team_id": i,
            "winrate": record[i]["winrate"],
            "wins": record[i]["wins"],
            "losses": record[i]["losses"],
            "ties": record[i]["ties"],
            "errors": record[i]["errors"],
            "battles": record[i]["battles"],
            "pokemon": [s["species"] for s in teams[i]],
            "sets": teams[i],
        }

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "ruleset": ruleset.id,
        "format": ruleset.showdown_format,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parameters": params,
        "pool": [{"name": p["name"], "species": p["species"], "usage_percent": p["usage_percent"]} for p in pool],
        "pool_skipped": skipped,
        "candidates_generated": attempts,
        "candidates_rejected_by_reason": rejected,
        "battles_total": len(battles),
        "battle_outcomes": dict(outcomes),
        "distinct_pokemon_sets": distinct,
        "kept": len(top),
        "note": "Win rate = wins / battles, from each team's own battles (ties and errors not counted as wins).",
    }
    files = {
        "manifest.json": manifest,
        "teams.json": [team_view(i) for i in range(len(teams))],
        "battles.json": [{**b, "winner": r["winner"], "turns": r["turns"]} for b, r in zip(battles, results)],
        "top_teams.json": [{"rank": n + 1, **team_view(i)} for n, i in enumerate(top)],
    }
    for name, data in files.items():
        (out_dir / name).write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest, [team_view(i) for i in top]
