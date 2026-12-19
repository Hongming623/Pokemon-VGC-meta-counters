"""Round-robin refinement of teams, repeated until a target number of teams is kept.

Each cycle:
  1. Get `cycle_teams` candidate teams. Cycle 1 uses the top teams of a earlier
     make-teams run. Later cycles generate new teams (same process as make-teams),
     skipping any Pokemon set already kept.
  2. Round robin: every pair of candidates plays `games_per_pair` battles, sides
     alternating. Win rate = wins / games played.
  3. Keep the top `keep_per_cycle` candidates.
Stop once `target` teams are kept.

Everything is seeded, so the same parameters give the same result.
"""

import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path

from .teams import dedupe_and_rank, run_battles, run_teams_pipeline


def _pair_battles(n: int, games_per_pair: int, rng: random.Random):
    battles = []
    for i in range(n):
        for j in range(i + 1, n):
            for g in range(games_per_pair):
                p1, p2 = (i, j) if g % 2 == 0 else (j, i)
                battles.append({
                    "id": len(battles), "p1": p1, "p2": p2,
                    "seed": [rng.randrange(65536) for _ in range(4)],
                    "ai1": [rng.randrange(65536) for _ in range(4)],
                    "ai2": [rng.randrange(65536) for _ in range(4)],
                })
    return battles


def round_robin(sim_dir, showdown_format, candidates, games_per_pair, rng, timeout_ms):
    """Return (battles, results, per-candidate record, ranking indices best-first)."""
    battles = _pair_battles(len(candidates), games_per_pair, rng)
    results = run_battles(sim_dir, showdown_format, candidates, battles, timeout_ms)
    by_id = {r["id"]: r for r in results}
    record = [{"wins": 0, "losses": 0, "ties": 0, "errors": 0, "games": 0} for _ in candidates]
    for b in battles:
        winner = by_id[b["id"]]["winner"]
        for side, idx in (("p1", b["p1"]), ("p2", b["p2"])):
            rec = record[idx]
            if winner == "error":
                rec["errors"] += 1
                continue
            rec["games"] += 1
            if winner == "tie":
                rec["ties"] += 1
            elif winner == side:
                rec["wins"] += 1
            else:
                rec["losses"] += 1
    for i, rec in enumerate(record):
        rec["winrate"] = round(rec["wins"] / rec["games"], 4) if rec["games"] else None
        rec["candidate"] = i
    ranking = sorted(
        range(len(candidates)),
        key=lambda i: (record[i]["winrate"] or 0, record[i]["wins"], -i),
        reverse=True,
    )
    return battles, results, record, ranking


def _species_key(team):
    return tuple(sorted(s["species"] for s in team))


def _fresh_candidates(ruleset, data_dir, sim_dir, out_dir, params, kept, log, need):
    """Generate teams the same way make-teams does, skipping Pokemon sets already kept."""
    gen_params = {
        "pool_size": params["pool_size"], "teams": params["generation_teams"],
        "team_size": params["team_size"], "battles_per_team": params["battles_per_team"],
        "keep": params["generation_teams"], "moves_pool": params["moves_pool"],
        "seed": params["seed"], "timeout_ms": params["timeout_ms"],
    }
    _, top = run_teams_pipeline(ruleset, data_dir, sim_dir, out_dir, gen_params, log)
    taken = {_species_key(k["sets"]) for k in kept}
    fresh = [t["sets"] for t in top if _species_key(t["sets"]) not in taken]
    if len(fresh) < need:
        raise RuntimeError(f"Only {len(fresh)} new teams after skipping kept sets; raise --generation-teams.")
    return fresh[:need]


def run_gauntlet(ruleset, data_dir: Path, sim_dir: str, out_dir: Path, params: dict, log) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    cycles = math.ceil(params["target"] / params["keep_per_cycle"])
    kept = []

    # Cycle 1: the top teams of an earlier make-teams run.
    source = data_dir / "team-runs" / params["source_run"] / "top_teams.json"
    first = json.loads(source.read_text(encoding="utf-8"))[: params["cycle_teams"]]
    candidates_meta = [{"origin": f"{params['source_run']} rank {t['rank']}", "sets": t["sets"]} for t in first]

    for cycle in range(1, cycles + 1):
        if cycle > 1:
            fresh = _fresh_candidates(
                ruleset, data_dir, sim_dir, out_dir / f"cycle{cycle}-generation",
                {**params, "seed": params["seed"] + cycle}, kept, log, params["cycle_teams"],
            )
            candidates_meta = [{"origin": f"generated cycle {cycle}", "sets": s} for s in fresh]
        sets = [c["sets"] for c in candidates_meta]
        rng = random.Random(params["seed"] * 1000 + cycle)
        log(f"Cycle {cycle}: round robin of {len(sets)} teams, {params['games_per_pair']} games per pair")
        battles, results, record, ranking = round_robin(
            sim_dir, ruleset.showdown_format, sets, params["games_per_pair"], rng, params["timeout_ms"],
        )
        winners = ranking[: params["keep_per_cycle"]]
        for rank, idx in enumerate(winners, start=1):
            kept.append({
                "cycle": cycle, "cycle_rank": rank, "origin": candidates_meta[idx]["origin"],
                "winrate": record[idx]["winrate"], "wins": record[idx]["wins"],
                "losses": record[idx]["losses"], "ties": record[idx]["ties"],
                "games": record[idx]["games"], "pokemon": [s["species"] for s in sets[idx]],
                "sets": sets[idx],
            })
        cycle_file = {
            "cycle": cycle,
            "candidates": [
                {"index": i, "origin": candidates_meta[i]["origin"], **{k: record[i][k] for k in
                 ("winrate", "wins", "losses", "ties", "games")},
                 "pokemon": [s["species"] for s in sets[i]], "sets": sets[i]}
                for i in range(len(sets))
            ],
            "kept_indices": winners,
            "battles": [{**b, "winner": r["winner"], "turns": r["turns"]} for b, r in zip(battles, results)],
        }
        (out_dir / f"cycle{cycle}.json").write_text(json.dumps(cycle_file, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        log(f"Cycle {cycle}: kept {len(winners)}; total kept {min(len(kept), params['target'])}")

    kept = kept[: params["target"]]
    manifest = {
        "ruleset": ruleset.id,
        "format": ruleset.showdown_format,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "parameters": params,
        "cycles": cycles,
        "teams_kept": len(kept),
        "note": "Round-robin win rate = wins / games over all of a team's games in its cycle.",
    }
    (out_dir / "final_teams.json").write_text(json.dumps(kept, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest, kept
