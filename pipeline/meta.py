"""Build the meta, then try to break it.

build_meta: one repeatable command running the three steps in order:
  1. make-teams   -> random teams from the top Pokemon, battled, top 15 kept
  2. gauntlet     -> round robin until `target` teams are kept
  3. variants     -> 3 set variants per team, round robin, best set kept per team
  Output: data/<ruleset>/meta/<name>/best_sets.json (the 12 meta teams) and manifest.

break_meta: generate challengers that each use at least one Pokemon ranked 26-50,
  battle each challenger against every meta team, keep challengers whose win rate
  meets the round's bar (start 50%, +step each round), change the sets of the best
  of them (variants), and repeat until `target` challengers or fewer qualify.
"""

import json
import random
from datetime import datetime, timezone
from pathlib import Path

from .gauntlet import run_gauntlet
from .teams import HELPER, _node, _weighted_pick, _weighted_sample, load_pool, run_battles, run_teams_pipeline
from .variants import make_variants, run_variants

IV_MAX = {"hp": 31, "atk": 31, "def": 31, "spa": 31, "spd": 31, "spe": 31}


def build_meta(ruleset, data_dir: Path, sim_dir: str, name: str, params: dict, log) -> dict:
    meta_dir = data_dir / "meta" / name
    meta_dir.mkdir(parents=True, exist_ok=True)
    gen_name = f"{name}-teams"
    base = {"pool_size": params["meta_pool_size"], "moves_pool": 8, "timeout_ms": 60000}
    s = params["seed"]

    log(f"[1/3] make-teams: {params['generation_teams']} teams, {params['generation_battles']} battles each")
    _, top = run_teams_pipeline(ruleset, data_dir, sim_dir, data_dir / "team-runs" / gen_name, {
        **base, "teams": params["generation_teams"], "team_size": 4,
        "battles_per_team": params["generation_battles"], "keep": 15, "seed": s,
    }, log)

    log(f"[2/3] gauntlet: {params['gauntlet_games_per_pair']} games per pair, keep {params['gauntlet_keep_per_cycle']} per round, target {params['gauntlet_target']}")
    _, final = run_gauntlet(ruleset, data_dir, sim_dir, data_dir / "gauntlet" / name, {
        **base, "source_run": gen_name, "cycle_teams": 15,
        "games_per_pair": params["gauntlet_games_per_pair"], "keep_per_cycle": params["gauntlet_keep_per_cycle"],
        "target": params["gauntlet_target"], "seed": s, "generation_teams": params["generation_teams"],
        "team_size": 4, "battles_per_team": params["generation_battles"],
    }, log)

    log(f"[3/3] variants: {params['variants_per_team']} per team, {params['variants_games_per_pair']} games per pair")
    _, best = run_variants(ruleset, data_dir, sim_dir, data_dir / "variants" / name, {
        "use_top_builds": True,
        **base, "teams_file": str(data_dir / "gauntlet" / name / "final_teams.json"),
        "variants_per_team": params["variants_per_team"], "games_per_pair": params["variants_games_per_pair"],
        "seed": s,
    }, log)

    manifest = {
        "ruleset": ruleset.id, "format": ruleset.showdown_format,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parameters": params,
        "steps": {"make_teams": f"team-runs/{gen_name}", "gauntlet": f"gauntlet/{name}",
                  "variants": f"variants/{name}"},
        "meta_teams": len(best),
    }
    (meta_dir / "best_sets.json").write_text(json.dumps(best, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (meta_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def _build_team(rng, picks, level):
    used_items, team = set(), []
    for p in picks:
        items = [i for i in p["items"] if i[0] not in used_items] or p["items"]
        item = _weighted_pick(rng, items)
        used_items.add(item)
        team.append({
            "species": p["species"], "item": item, "ability": _weighted_pick(rng, p["abilities"]),
            "moves": _weighted_sample(rng, p["moves"], 4), "nature": p["nature"],
            "evs": dict(p["stat_points"]), "ivs": dict(IV_MAX), "level": level,
        })
    return team


def generate_challengers(sim_dir, fmt, inside, outside, count, team_size, level, rng, max_attempts_factor=20):
    """Random legal teams where each has 1..team_size Pokemon ranked 26-50 (the rest from the top 25)."""
    teams, attempts = [], 0
    while len(teams) < count and attempts < count * max_attempts_factor:
        batch = []
        for _ in range(max(count - len(teams), 50)):
            k = rng.randint(1, team_size)
            picks = rng.sample(outside, k) + rng.sample(inside, team_size - k)
            batch.append(_build_team(rng, picks, level))
        attempts += len(batch)
        results = _node(HELPER, sim_dir, {"format": fmt, "teams": batch}, 600)["teams"]
        for team, problems in zip(batch, results):
            if problems is None and len(teams) < count:
                teams.append(team)
    if len(teams) < count:
        raise RuntimeError(f"Only {len(teams)} legal challengers after {attempts} attempts.")
    return teams, attempts


def battle_vs_meta(sim_dir, fmt, challengers, meta_sets, games, rng, timeout_ms):
    """Each challenger plays `games` games against each meta team, sides alternating."""
    teams = challengers + meta_sets
    base = len(challengers)
    battles = []
    for i in range(len(challengers)):
        for m in range(len(meta_sets)):
            for g in range(games):
                p1, p2 = (i, base + m) if g % 2 == 0 else (base + m, i)
                battles.append({"id": len(battles), "p1": p1, "p2": p2,
                                "seed": [rng.randrange(65536) for _ in range(4)],
                                "ai1": [rng.randrange(65536) for _ in range(4)],
                                "ai2": [rng.randrange(65536) for _ in range(4)]})
    results = run_battles(sim_dir, fmt, teams, battles, timeout_ms)
    by_id = {r["id"]: r for r in results}
    rec = [{"wins": 0, "losses": 0, "ties": 0, "errors": 0} for _ in challengers]
    for bt in battles:
        winner = by_id[bt["id"]]["winner"]
        for side, idx in (("p1", bt["p1"]), ("p2", bt["p2"])):
            if idx >= base:
                continue
            r = rec[idx]
            if winner == "error":
                r["errors"] += 1
            elif winner == "tie":
                r["ties"] += 1
            elif winner == side:
                r["wins"] += 1
            else:
                r["losses"] += 1
    for r in rec:
        r["games"] = r["wins"] + r["losses"] + r["ties"]
        r["winrate"] = round(r["wins"] / r["games"], 4) if r["games"] else None
    return rec, battles, results


GOOD_COUNTER = 0.55  # above this win rate: a good counter


def counter_label(winrate):
    if winrate is None:
        return "No games"
    return "Good counter" if winrate > GOOD_COUNTER else "Not a good counter"


def test_counters(data_dir: Path, sim_dir: str, showdown_format: str, meta_name: str, teams: list,
                  games: int, seed: int, timeout_ms: int = 60000) -> list:
    """Play each team `games` times against each meta team and return its record and label."""
    meta = json.loads((data_dir / "meta" / meta_name / "best_sets.json").read_text(encoding="utf-8"))
    meta_sets = [m["sets"] for m in meta]
    rng = random.Random(seed)
    rec, _, _ = battle_vs_meta(sim_dir, showdown_format, teams, meta_sets, games, rng, timeout_ms)
    out = []
    for n, r in enumerate(rec, start=1):
        out.append({"team": n, "wins": r["wins"], "losses": r["losses"], "ties": r["ties"],
                    "games": r["games"], "winrate": r["winrate"], "label": counter_label(r["winrate"])})
    return out


def break_meta(ruleset, data_dir: Path, sim_dir: str, meta_name: str, name: str, params: dict, log) -> dict:
    """Counter search: rounds of battles against the meta, with the win-rate bar rising each round.

    A round keeps the teams that beat the meta at its bar. The search stops once at most `stop_at` (default 15)
    teams qualify; the final list is the best `target` teams (default 5) by win rate.
    If the stopping round has fewer than `target` teams, the search falls back to the previous cutoff, whose teams
    already meet its (lower) win-rate bar. If the first round is already short, it repeats with new variants at the
    same cutoff, up to 3 extra cycles.
    """
    out = data_dir / "breaks" / name
    out.mkdir(parents=True, exist_ok=True)
    meta = json.loads((data_dir / "meta" / meta_name / "best_sets.json").read_text(encoding="utf-8"))
    meta_sets = [m["sets"] for m in meta]
    rng = random.Random(params["seed"])
    stop_at = params.get("stop_at", 15)
    target = params["target"]

    pool, _ = load_pool(data_dir, 50, params["moves_pool"])
    by_species = {p["species"]: p for p in pool}
    inside = [p for p in pool if p["rank"] <= params["meta_pool_size"]]
    outside = [p for p in pool if p["rank"] > params["meta_pool_size"]]
    if not outside:
        raise ValueError(f"Counters need Pokemon outside the meta. Use a meta of at most {max(p['rank'] for p in pool) - 1} Pokemon.")
    log(f"Pool: {len(inside)} ranked 1-{params['meta_pool_size']}, {len(outside)} ranked {params['meta_pool_size'] + 1}-50")

    population, attempts = generate_challengers(
        sim_dir, ruleset.showdown_format, inside, outside, params["challengers"], 4, ruleset.level, rng)
    log(f"Round 1: {len(population)} challengers from {attempts} candidates")

    manifest_rounds = []
    history = []            # (threshold, ranked pairs) for each round that had more than stop_at teams
    threshold_n = 0         # how many times the bar has risen
    repeats = 0             # extra cycles at the current cutoff (only used when the first round is short)
    carried = []            # winners pooled over repeat cycles at that cutoff
    rnd = 0
    final, stop_reason = [], None
    while True:
        rnd += 1
        threshold = min(1.0, params["threshold_start"] + params["threshold_step"] * threshold_n)
        rec, battles, results = battle_vs_meta(
            sim_dir, ruleset.showdown_format, population, meta_sets, params["games_per_opponent"], rng,
            params["timeout_ms"])
        winners = [i for i in range(len(population))
                   if rec[i]["winrate"] is not None and rec[i]["wins"] > rec[i]["losses"]
                   and rec[i]["winrate"] >= threshold]
        ranked = sorted(winners, key=lambda i: (rec[i]["winrate"], rec[i]["wins"]), reverse=True)
        ranked_pairs = [(population[i], rec[i]) for i in ranked]
        round_info = {
            "round": rnd, "threshold": round(threshold, 4), "challengers": len(population), "battles": len(battles),
            "winning_record": len(winners),
            "outcomes": {k: sum(1 for r in results if r["winner"] == k) for k in {r["winner"] for r in results}},
        }
        manifest_rounds.append(round_info)
        winning = set(winners)
        round_file = [{"index": i, "winrate": rec[i]["winrate"], "wins": rec[i]["wins"], "losses": rec[i]["losses"],
                       "ties": rec[i]["ties"], "games": rec[i]["games"], "winning": i in winning,
                       "pokemon": [s["species"] for s in population[i]], "sets": population[i]}
                      for i in range(len(population))]
        (out / f"round{rnd}.json").write_text(json.dumps({**round_info, "challengers_detail": round_file},
                                                         indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        log(f"Round {rnd} (win rate >= {threshold:.0%}): {len(winners)} of {len(population)} challengers qualify")

        if len(winners) > stop_at:
            if rnd == params["max_rounds"]:
                final, stop_reason = ranked_pairs, "max rounds reached"
                break
            history.append((threshold, ranked_pairs))
            threshold_n += 1
            repeats = 0
        elif len(winners) >= target:
            final, stop_reason = ranked_pairs, f"{len(winners)} teams at or above {threshold:.0%} (at most {stop_at})"
            break
        else:
            # Not enough teams after the cutoff.
            if history:
                prev_threshold, prev_pairs = history[-1]
                final = prev_pairs
                stop_reason = (f"only {len(winners)} teams at {threshold:.0%}; "
                               f"used the previous cutoff {prev_threshold:.0%} instead")
                break
            # Repeat the whole process with fresh challengers at the same cutoff; winners are pooled.
            carried.extend(ranked_pairs)
            if len(carried) >= target:
                final, stop_reason = carried, f"{len(carried)} teams at {threshold:.0%} after {repeats} repeat cycle(s)"
                break
            repeats += 1
            if repeats > 3:
                final, stop_reason = carried, f"not enough teams at {threshold:.0%} after 3 repeat cycles"
                break
            log(f"Only {len(carried)} teams at {threshold:.0%}; repeating with new challengers ({repeats} of 3)")
            population, attempts = generate_challengers(
                sim_dir, ruleset.showdown_format, inside, outside, params["challengers"], 4, ruleset.level, rng)
            continue

        # Every team that won changes its sets for the next round.
        next_population = []
        for i in ranked:
            next_population.extend(make_variants(population[i], by_species, rng, params["variants_per_team"],
                                                 sim_dir, ruleset.showdown_format))
        population = next_population
        log(f"Round {rnd + 1}: {len(population)} variant teams from {len(ranked)} winners")

    kept_detail = []
    final = sorted(final, key=lambda pr: (pr[1]["winrate"] or 0, pr[1]["wins"]), reverse=True)
    final = final[:target]  # only as many teams as needed, best first
    for n, (team, r) in enumerate(final, start=1):
        kept_detail.append({"rank": n, "pokemon": [s["species"] for s in team], "sets": team,
                            "winrate": r["winrate"], "wins": r["wins"], "losses": r["losses"],
                            "ties": r["ties"], "games": r["games"]})
    manifest = {
        "ruleset": ruleset.id, "format": ruleset.showdown_format, "meta": meta_name,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parameters": params, "rounds": manifest_rounds, "stop_reason": stop_reason,
        "teams_remaining": len(final),
    }
    (out / "final_teams.json").write_text(json.dumps(kept_detail, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def add_teams(target_dir: Path, source_dir: Path, source_name: str, kind: str) -> int:
    """Add a saved run's teams to an existing meta ("meta") or counter run ("breaks").

    Teams are added only if their sets are not already in the target (exact match), in
    the order they were saved. Win rates from different runs are not comparable, so
    added teams keep the win rate from their own run and are not re-ranked.
    Returns the number of teams added.
    """
    fname = "best_sets.json" if kind == "meta" else "final_teams.json"
    target_file, source_file = target_dir / fname, source_dir / fname
    target = json.loads(target_file.read_text(encoding="utf-8"))
    source = json.loads(source_file.read_text(encoding="utf-8"))
    seen = {json.dumps(e["sets"], sort_keys=True) for e in target}
    added = 0
    for entry in source:
        key = json.dumps(entry["sets"], sort_keys=True)
        if key in seen:
            continue
        seen.add(key)
        target.append({**entry, "source": source_name})
        added += 1
    if kind == "breaks":
        for n, entry in enumerate(target, start=1):
            entry["rank"] = n
    target_file.write_text(json.dumps(target, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest_file = target_dir / "manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest.setdefault("added_runs", []).append({"run": source_name, "teams_added": added,
                                                  "added_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return added
