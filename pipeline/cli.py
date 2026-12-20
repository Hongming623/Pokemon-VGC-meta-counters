"""Command line for the Pikalytics ruleset pipeline.

    python3 -m pipeline rulesets                               # list rulesets
    python3 -m pipeline check-ruleset --ruleset NAME           # verify a ruleset before the first refresh
    python3 -m pipeline refresh --ruleset regmd                 # fetch, validate, write data/regmd/
    python3 -m pipeline refresh --ruleset regmd --max-age 0     # ignore the cache, fetch everything
    python3 -m pipeline refresh --ruleset regmd --offline       # rebuild from cache only
    python3 -m pipeline new-ruleset ID --help                   # create a new ruleset file

Exit codes: 0 success, 1 bad ruleset or usage, 2 incomplete (nothing written),
3 Pikalytics asked for a browser challenge (stopped), 4 Showdown not available.
"""

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .build_dataset import build_datasets
from .http_cache import CachedClient, ChallengeError, FetchError
from .parsers import ParseError, parse_builds_page, parse_ladder_detail, parse_overview, sitemap_slugs
from .rulesets import RATING_NOTE_KEYS, RulesetError, list_rulesets, load_ruleset, save_ruleset
from .validation import ShowdownUnavailable, run_checks, simulator_version
from .teams import run_teams_pipeline
from .gauntlet import run_gauntlet
from .variants import run_variants
from .meta import build_meta, break_meta
from .teams import export_pokepaste
from .serve import serve as serve_page
from urllib.parse import urlparse

logger = logging.getLogger("pipeline")

EXIT_OK, EXIT_USAGE, EXIT_INCOMPLETE, EXIT_CHALLENGE, EXIT_NO_SHOWDOWN = 0, 1, 2, 3, 4


def _fetch_pages(client, paths, parser, errors, label):
    pages = {}
    for slug, path in paths.items():
        try:
            body = client.get(path)
            if body is None:
                errors.append({"page": label, "slug": slug, "path": path, "error": "HTTP 404"})
                pages[slug] = None
                continue
            pages[slug] = parser(body)
        except FetchError as err:
            errors.append({"page": label, "slug": slug, "path": path, "error": str(err)})
            pages[slug] = None
        except ParseError as err:
            errors.append({"page": label, "slug": slug, "path": path, "error": f"parse: {err}"})
            pages[slug] = None
    return pages


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def slug_from_path(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[1]


def _load(args):
    try:
        return load_ruleset(args.ruleset)
    except RulesetError as err:
        logger.error("%s", err)
        return None


def _cache_dir(args):
    value = getattr(args, "cache_dir", None)
    return Path(value) if value else config.CACHE_DIR


def pin_cmd(args) -> int:
    from .pinned import pin
    if _load(args) is None:
        return EXIT_USAGE
    try:
        out = pin(args.ruleset)
    except FileNotFoundError as err:
        print(err)
        return EXIT_INCOMPLETE
    print(f"Pinned {args.ruleset} to {out}")
    return EXIT_OK


def use_pinned_cmd(args) -> int:
    from .pinned import restore_pinned, has_pinned
    if _load(args) is None:
        return EXIT_USAGE
    if not has_pinned(args.ruleset):
        print(f"No pinned copy for {args.ruleset}. Run: python3 -m pipeline pin --ruleset {args.ruleset}")
        return EXIT_INCOMPLETE
    restore_pinned(args.ruleset, force=True)
    print(f"Restored the pinned {args.ruleset} data into data/{args.ruleset}/")
    return EXIT_OK


def snapshot_cmd(args) -> int:
    """Copy the raw Pikalytics pages and the derived datasets into a dated folder, so the project
    still works if Pikalytics is down. Snapshots are git-ignored (they are Pikalytics content)."""
    import shutil
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = config.ROOT / "data" / "snapshots" / f"pikalytics-{stamp}"
    cache_out = target / "cache"
    cache_out.mkdir(parents=True)
    pages = 0
    for f in config.CACHE_DIR.glob("*.json"):
        shutil.copy2(f, cache_out / f.name)
        pages += 1
    datasets = []
    for rs in ["regmd", "regmc"]:
        src = config.ROOT / "data" / rs
        if not src.exists():
            continue
        out = target / "data" / rs
        out.mkdir(parents=True)
        for name in ["showdown_ladder.json", "tournament.json", "ingame_ranked.json", "manifest.json"]:
            if (src / name).exists():
                shutil.copy2(src / name, out / name)
                datasets.append(f"{rs}/{name}")
    (target / "SNAPSHOT.txt").write_text(
        f"Pikalytics snapshot taken {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n"
        f"Raw pages: {pages} (in cache/)\n"
        f"Datasets: {', '.join(datasets)}\n\n"
        "To rebuild from this snapshot without network access:\n"
        f"  python3 -m pipeline refresh --ruleset regmd --offline --cache-dir {cache_out}\n",
        encoding="utf-8")
    print(f"Saved {pages} pages and {len(datasets)} datasets to {target}")
    return EXIT_OK


def refresh(args) -> int:
    ruleset = _load(args)
    if ruleset is None:
        return EXIT_USAGE
    built_at = datetime.now(timezone.utc)
    client = CachedClient(max_age=args.max_age, offline=args.offline, cache_dir=_cache_dir(args))
    errors: list = []

    try:
        overview_md = client.get(ruleset.overview_path)
        if overview_md is None:
            raise FetchError(f"Overview page {ruleset.overview_path} not found")
        overview = parse_overview(overview_md, ruleset.pikalytics_format_code)
        logger.info("Overview: %d ladder Pokemon, data updated %s", len(overview["rows"]), overview["data_updated"])

        # Each ladder detail page is the URL the overview links to for that Pokemon.
        ladder_paths = {}
        for row in overview["rows"]:
            path = urlparse(row["ai_url"]).path
            ladder_paths[slug_from_path(path)] = path

        # Tournament builds exist only for the default format on Pikalytics' AI endpoints.
        builds_paths = {}
        if ruleset.tournament_builds:
            sitemap = client.get(config.SITEMAP_PATH)
            if sitemap is None:
                raise FetchError(f"Sitemap {config.SITEMAP_PATH} not found")
            build_slugs = sitemap_slugs(sitemap, "ai/builds")
            logger.info("Sitemap: %d tournament builds pages", len(build_slugs))
            builds_paths = {slug: f"/ai/builds/{slug}" for slug in build_slugs}

        ladder_pages = _fetch_pages(
            client, ladder_paths,
            lambda body: parse_ladder_detail(body, ruleset.pikalytics_format_code),
            errors, "ladder",
        )
        logger.info("Ladder detail pages done (%d network requests so far)", client.network_requests)
        builds_pages = _fetch_pages(client, builds_paths, parse_builds_page, errors, "builds")
        if ruleset.tournament_builds:
            logger.info("Builds pages done (%d network requests so far)", client.network_requests)
    except ChallengeError as err:
        logger.error("%s", err)
        return EXIT_CHALLENGE
    except (FetchError, ParseError) as err:
        logger.error("%s", err)
        return EXIT_INCOMPLETE

    # The data is as old as the pages it came from, not the time of this rebuild.
    fetched = sorted(client.fetched_at_values)
    retrieved_at = fetched[-1] if fetched else built_at.isoformat(timespec="seconds")
    earliest = fetched[0] if fetched else retrieved_at

    try:
        datasets = build_datasets(
            ruleset, overview, ladder_pages, builds_pages, args.simulator, retrieved_at,
        )
    except ShowdownUnavailable as err:
        logger.error("%s", err)
        return EXIT_NO_SHOWDOWN

    counts = datasets.pop("_counts")
    if errors and not args.allow_partial:
        logger.error(
            "%d page(s) failed or were missing. Nothing was written; use --allow-partial to keep a partial dataset.",
            len(errors),
        )
        for e in errors[:20]:
            logger.error("  %s %s: %s", e["page"], e["slug"], e["error"])
        return EXIT_INCOMPLETE

    out = Path(args.output) if args.output else ruleset.output_dir
    for filename, data in datasets.items():
        _write_json(out / filename, data)

    manifest = {
        "schema_version": "1.0.0",
        "pipeline_version": config.PIPELINE_VERSION,
        "ruleset": ruleset.id,
        "generated_at": built_at.isoformat(timespec="seconds"),
        "retrieval_date": retrieved_at[:10],
        "pages_fetched_between": {"earliest": earliest, "latest": retrieved_at},
        "regulation": {
            "code": ruleset.regulation_code,
            "name": ruleset.regulation_name,
            "format_code": ruleset.pikalytics_format_code,
            "format_name": ruleset.pikalytics_format_name,
            "game": ruleset.game,
        },
        "sources": [
            {
                "source_id": "showdown_ladder",
                "name": "Pikalytics - Pokemon Showdown battle usage",
                "output_file": "showdown_ladder.json",
                "data_updated": overview["data_updated"],
                "rating_cutoff": None,
                "rating_cutoff_note": ruleset.rating_cutoff_note["ladder"],
            },
            {
                "source_id": "tournament",
                "name": "Pikalytics - tournament team sheets",
                "output_file": "tournament.json",
                "data_updated": overview["data_updated"],
                "rating_cutoff": None,
                "rating_cutoff_note": ruleset.rating_cutoff_note["tournament"],
            },
            {
                "source_id": "ingame_ranked",
                "name": "Pikalytics - in-game ranked data",
                "output_file": "ingame_ranked.json",
                "data_updated": overview["data_updated"],
                "rating_cutoff": None,
                "rating_cutoff_note": ruleset.rating_cutoff_note["ingame_ranked"],
            },
        ],
        "attribution": "Data from Pikalytics (https://www.pikalytics.com). Credit Pikalytics when you publish these figures.",
        "access": {
            "endpoints": [ruleset.overview_path, "ladder detail pages (linked from the overview)"]
            + ([config.SITEMAP_PATH, "/ai/builds/{slug}"] if ruleset.tournament_builds else []),
            "requests_per_second": 1,
            "cache_max_age_seconds": args.max_age,
            "cloudflare_challenges": "Stop the run. Not solved or bypassed.",
        },
        "validation": {
            "engine": f"Pokemon Showdown {simulator_version(args.simulator)} (local checkout)",
            "format": ruleset.showdown_format,
            "level": ruleset.level,
            "checks": [
                "species name resolution (National Dex number, form, Mega form, aliases)",
                "item existence and Mega stone mapping",
                "nature existence",
                "move learnability by species",
                "ability legality by species (Mega abilities accepted through their Mega form)",
                "full-set legality of tournament builds (Stat Points excluded, since builds do not publish them)",
            ],
            "counts": counts,
        },
        "fetch": {
            "network_requests": client.network_requests,
            "cache_hits": client.cache_hits,
            "errors": errors,
        },
    }
    _write_json(out / "manifest.json", manifest)
    logger.info("Wrote %s (%s)", out, ", ".join(sorted(datasets) + ["manifest.json"]))
    logger.info("Counts: %s", json.dumps(counts))
    return EXIT_OK


def make_teams_cmd(args) -> int:
    ruleset = _load(args)
    if ruleset is None:
        return EXIT_USAGE
    data_dir = ruleset.output_dir
    if not (data_dir / "showdown_ladder.json").exists() or not (data_dir / "ingame_ranked.json").exists():
        logger.error("No data in %s. Run: python3 -m pipeline refresh --ruleset %s", data_dir, ruleset.id)
        return EXIT_USAGE
    run_name = args.run_name or (
        f"top{args.pool_size}-teams{args.teams}-battles{args.battles_per_team}-keep{args.keep}-seed{args.seed}"
    )
    params = {
        "pool_size": args.pool_size, "teams": args.teams, "team_size": args.team_size,
        "battles_per_team": args.battles_per_team, "keep": args.keep, "moves_pool": args.moves_pool,
        "seed": args.seed, "timeout_ms": args.timeout_ms,
    }
    out_dir = data_dir / "team-runs" / run_name
    try:
        manifest, top = run_teams_pipeline(ruleset, data_dir, args.simulator, out_dir, params,
                                           lambda msg: logger.info("%s", msg))
    except (ShowdownUnavailable, RuntimeError) as err:
        logger.error("%s", err)
        return EXIT_NO_SHOWDOWN if isinstance(err, ShowdownUnavailable) else EXIT_INCOMPLETE
    print(f"\nRun: {run_name}  ->  {out_dir}")
    print(f"Battles: {manifest['battles_total']}  outcomes: {manifest['battle_outcomes']}")
    print(f"Distinct Pokemon sets: {manifest['distinct_pokemon_sets']}  kept: {manifest['kept']}\n")
    print(f"{'rank':>4}  {'win%':>6}  {'W-L-T':>7}  pokemon")
    for rank, t in enumerate(top, start=1):
        record = f"{t['wins']}-{t['losses']}-{t['ties']}"
        print(f"{rank:>4}  {t['winrate'] * 100:6.1f}  {record:>7}  {', '.join(t['pokemon'])}")
    return EXIT_OK


def gauntlet_cmd(args) -> int:
    ruleset = _load(args)
    if ruleset is None:
        return EXIT_USAGE
    data_dir = ruleset.output_dir
    run_name = args.run_name or f"gauntlet-{args.source_run}-target{args.target}-seed{args.seed}"
    params = {
        "source_run": args.source_run, "cycle_teams": args.cycle_teams, "games_per_pair": args.games_per_pair,
        "keep_per_cycle": args.keep_per_cycle, "target": args.target, "seed": args.seed,
        "generation_teams": args.generation_teams, "pool_size": args.pool_size, "team_size": 4,
        "battles_per_team": args.generation_battles, "moves_pool": args.moves_pool, "timeout_ms": args.timeout_ms,
    }
    out_dir = data_dir / "gauntlet" / run_name
    try:
        manifest, kept = run_gauntlet(ruleset, data_dir, args.simulator, out_dir, params,
                                      lambda msg: logger.info("%s", msg))
    except (ShowdownUnavailable, RuntimeError, FileNotFoundError) as err:
        logger.error("%s", err)
        return EXIT_NO_SHOWDOWN if isinstance(err, ShowdownUnavailable) else EXIT_INCOMPLETE
    print(f"\nRun: {run_name}  ->  {out_dir}")
    print(f"Kept {len(kept)} teams in {manifest['cycles']} cycles\n")
    print(f"{'#':>3}  {'cycle':>5}  {'win%':>6}  {'W-L-T':>7}  pokemon")
    for n, t in enumerate(kept, start=1):
        record = f"{t['wins']}-{t['losses']}-{t['ties']}"
        print(f"{n:>3}  {t['cycle']:>5}  {t['winrate'] * 100:6.1f}  {record:>7}  {', '.join(t['pokemon'])}")
    return EXIT_OK


def variants_cmd(args) -> int:
    ruleset = _load(args)
    if ruleset is None:
        return EXIT_USAGE
    data_dir = ruleset.output_dir
    teams_file = Path(args.teams_file) if args.teams_file else data_dir / "gauntlet" / args.source_run / "final_teams.json"
    if not teams_file.exists():
        logger.error("No teams file at %s", teams_file)
        return EXIT_USAGE
    run_name = args.run_name or f"variants-{args.source_run}-x{args.variants_per_team}-g{args.games_per_pair}-seed{args.seed}"
    params = {
        "teams_file": str(teams_file), "variants_per_team": args.variants_per_team,
        "games_per_pair": args.games_per_pair, "seed": args.seed, "pool_size": args.pool_size,
        "moves_pool": args.moves_pool, "timeout_ms": args.timeout_ms,
    }
    out_dir = data_dir / "variants" / run_name
    try:
        manifest, best = run_variants(ruleset, data_dir, args.simulator, out_dir, params,
                                      lambda msg: logger.info("%s", msg))
    except (ShowdownUnavailable, RuntimeError) as err:
        logger.error("%s", err)
        return EXIT_NO_SHOWDOWN if isinstance(err, ShowdownUnavailable) else EXIT_INCOMPLETE
    print(f"\nRun: {run_name}  ->  {out_dir}")
    print(f"Battles: {manifest['battles']}  outcomes: {manifest['battle_outcomes']}\n")
    print(f"{'team':>4}  {'best win%':>9}  {'W-L':>7}  pokemon (best variant)")
    for b in best:
        print(f"{b['team']:>4}  {b['winrate'] * 100:9.1f}  {b['wins']}-{b['losses']:<5}  {', '.join(b['pokemon'])}")
    return EXIT_OK


def build_meta_cmd(args) -> int:
    if args.pool_size > 30:
        print("The meta can use at most the top 30 Pokemon (counters need the ones ranked below it).")
        return EXIT_USAGE
    ruleset = _load(args)
    if ruleset is None:
        return EXIT_USAGE
    params = {
        "seed": args.seed, "meta_pool_size": args.pool_size, "generation_teams": args.generation_teams,
        "generation_battles": args.generation_battles,
        "gauntlet_games_per_pair": args.gauntlet_games_per_pair, "gauntlet_keep_per_cycle": args.gauntlet_keep_per_cycle,
        "gauntlet_target": args.gauntlet_target, "variants_per_team": args.variants_per_team,
        "variants_games_per_pair": args.variants_games_per_pair,
    }
    try:
        manifest = build_meta(ruleset, ruleset.output_dir, args.simulator, args.name, params,
                              lambda msg: logger.info("%s", msg))
    except (ShowdownUnavailable, RuntimeError) as err:
        logger.error("%s", err)
        return EXIT_NO_SHOWDOWN if isinstance(err, ShowdownUnavailable) else EXIT_INCOMPLETE
    print(f"\nMeta '{args.name}': {manifest['meta_teams']} teams -> {ruleset.output_dir / 'meta' / args.name / 'best_sets.json'}")
    return EXIT_OK


def break_meta_cmd(args) -> int:
    if args.meta_pool_size > 30:
        print("The meta can use at most the top 30 Pokemon (counters need the ones ranked below it).")
        return EXIT_USAGE
    ruleset = _load(args)
    if ruleset is None:
        return EXIT_USAGE
    if not (ruleset.output_dir / "meta" / args.meta / "best_sets.json").exists():
        logger.error("No meta '%s'. Run build-meta first.", args.meta)
        return EXIT_USAGE
    name = args.name or f"{args.meta}-seed{args.seed}"
    params = {
        "seed": args.seed, "challengers": args.challengers, "games_per_opponent": args.games_per_opponent,
        "threshold_start": args.threshold_start, "threshold_step": args.threshold_step,
        "meta_pool_size": args.meta_pool_size, "target": args.target, "max_rounds": args.max_rounds,
        "variants_per_team": args.variants_per_team, "moves_pool": args.moves_pool, "timeout_ms": args.timeout_ms,
    }
    try:
        manifest = break_meta(ruleset, ruleset.output_dir, args.simulator, args.meta, name, params,
                              lambda msg: logger.info("%s", msg))
    except (ShowdownUnavailable, RuntimeError) as err:
        logger.error("%s", err)
        return EXIT_NO_SHOWDOWN if isinstance(err, ShowdownUnavailable) else EXIT_INCOMPLETE
    print(f"\nBreak '{name}': {manifest['stop_reason']}; {manifest['teams_remaining']} teams remain")
    for r in manifest["rounds"]:
        print(f"  round {r['round']}: bar {r['threshold'] * 100:.0f}%, {r['challengers']} challengers, {r['winning_record']} qualify")
    return EXIT_OK


def export_cmd(args) -> int:
    ruleset = _load(args)
    if ruleset is None:
        return EXIT_USAGE
    src = Path(args.input)
    entries = json.loads(src.read_text(encoding="utf-8"))
    teams = [e["sets"] if isinstance(e, dict) else e for e in entries]
    try:
        pastes = export_pokepaste(args.simulator, teams, use_stat_points=True)
    except ShowdownUnavailable as err:
        logger.error("%s", err)
        return EXIT_NO_SHOWDOWN
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n\n".join(f"### Team {n}\n{p}" for n, p in enumerate(pastes, start=1)) + "\n", encoding="utf-8")
    print(f"Wrote {len(pastes)} pokepaste teams to {out}")
    return EXIT_OK


def rulesets_cmd(args) -> int:
    for rid in list_rulesets():
        try:
            r = load_ruleset(rid)
            print(f"{rid:12} {r.regulation_code:6} {r.showdown_format}  ({r.description})")
        except RulesetError as err:
            print(f"{rid:12} INVALID: {err}")
    return EXIT_OK


def new_ruleset_cmd(args) -> int:
    notes = {"ladder": args.note_ladder, "tournament": args.note_tournament, "ingame_ranked": args.note_ingame}
    data = {
        "id": args.id,
        "description": args.description,
        "regulation_code": args.regulation_code,
        "regulation_name": args.regulation_name,
        "game": args.game,
        "pikalytics_format_code": args.pikalytics_format_code,
        "pikalytics_format_name": args.pikalytics_format_name,
        "showdown_format": args.showdown_format,
        "level": args.level,
        "tournament_builds": args.tournament_builds,
        "rating_cutoff_note": {k: notes[k] or "Not published by Pikalytics." for k in RATING_NOTE_KEYS},
    }
    try:
        path = save_ruleset(data)
    except RulesetError as err:
        logger.error("%s", err)
        return EXIT_USAGE
    print(f"Wrote {path}")
    print(f"Next: python3 -m pipeline check-ruleset --ruleset {args.id}")
    return EXIT_OK


def check_ruleset_cmd(args) -> int:
    ruleset = _load(args)
    if ruleset is None:
        return EXIT_USAGE
    ok = True
    try:
        run_checks(args.simulator, ruleset.showdown_format, {"species": ["Rillaboom"]})
        print(f"[ok] Showdown format '{ruleset.showdown_format}' is known to {args.simulator}")
    except ShowdownUnavailable as err:
        ok = False
        print(f"[FAIL] Showdown format check: {err}")
    client = CachedClient(max_age=args.max_age, offline=args.offline, cache_dir=_cache_dir(args))
    try:
        md = client.get(ruleset.overview_path)
        if md is None:
            ok = False
            print(f"[FAIL] Pikalytics has no page at {ruleset.overview_path}")
        else:
            overview = parse_overview(md, ruleset.pikalytics_format_code)
            print(f"[ok] Pikalytics overview identifies {ruleset.pikalytics_format_code} "
                  f"({len(overview['rows'])} ladder rows, data updated {overview['data_updated']})")
    except (FetchError, ParseError, ChallengeError) as err:
        ok = False
        print(f"[FAIL] Pikalytics overview: {err}")
    if ok:
        print(f"Ready. Run: python3 -m pipeline refresh --ruleset {ruleset.id}")
        return EXIT_OK
    print("Fix the failures above, then run check-ruleset again.")
    return EXIT_INCOMPLETE


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m pipeline", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p):
        p.add_argument("--ruleset", required=True, help="ruleset id, e.g. regmd (see: python3 -m pipeline rulesets)")
        p.add_argument("--simulator", default=config.DEFAULT_SHOWDOWN_DIR,
                       help="Pokemon Showdown checkout (default: $SHOWDOWN_DIR or the Downloads copy)")
        p.add_argument("--max-age", type=float, default=config.DEFAULT_MAX_AGE_SECONDS,
                       help="reuse cached pages younger than this many seconds (default 86400; 0 = fetch all)")
        p.add_argument("--offline", action="store_true", help="use cached pages only, no network")
        p.add_argument("--cache-dir", default=None,
                       help="read and write raw pages here (e.g. a snapshot's cache folder) instead of data/cache")

    ref = sub.add_parser("refresh", help="fetch Pikalytics, validate, and rewrite data/<ruleset>/")
    add_common(ref)
    ref.add_argument("--output", default=None, help="output folder (default data/<ruleset>)")
    ref.add_argument("--allow-partial", action="store_true",
                     help="write the dataset even if some pages failed (they are listed in the manifest)")
    ref.set_defaults(func=refresh)

    sub.add_parser("rulesets", help="list rulesets").set_defaults(func=rulesets_cmd)

    pin_p = sub.add_parser("pin", help="save the current derived Pikalytics data as the committed pinned copy")
    pin_p.add_argument("--ruleset", required=True)
    pin_p.set_defaults(func=pin_cmd)
    up = sub.add_parser("use-pinned", help="restore data/<ruleset>/ from the pinned copy")
    up.add_argument("--ruleset", required=True)
    up.set_defaults(func=use_pinned_cmd)

    snap = sub.add_parser("snapshot", help="save a copy of the Pikalytics pages and datasets (for when Pikalytics is down)")
    snap.set_defaults(func=snapshot_cmd)

    mk = sub.add_parser("make-teams", help="random teams from the top Pokemon, battled and ranked")
    mk.add_argument("--ruleset", required=True)
    mk.add_argument("--simulator", default=config.DEFAULT_SHOWDOWN_DIR)
    mk.add_argument("--pool-size", type=int, default=25, help="top N ladder Pokemon to draw from")
    mk.add_argument("--teams", type=int, default=500, help="number of random teams to generate")
    mk.add_argument("--team-size", type=int, default=4, help="Pokemon per team (battle team size)")
    mk.add_argument("--battles-per-team", type=int, default=10, help="battles each team plays")
    mk.add_argument("--keep", type=int, default=15, help="distinct teams to keep")
    mk.add_argument("--moves-pool", type=int, default=8, help="most common legal moves per Pokemon to choose from")
    mk.add_argument("--seed", type=int, default=1, help="same seed and data give the same run")
    mk.add_argument("--timeout-ms", type=int, default=60000, help="per-battle time limit")
    mk.add_argument("--run-name", default=None, help="output folder name under team-runs/")
    mk.set_defaults(func=make_teams_cmd)

    gt = sub.add_parser("gauntlet", help="round robin the teams, keep the top few, refill, repeat until a target")
    gt.add_argument("--ruleset", required=True)
    gt.add_argument("--simulator", default=config.DEFAULT_SHOWDOWN_DIR)
    gt.add_argument("--source-run", required=True, help="make-teams run whose top teams start cycle 1")
    gt.add_argument("--cycle-teams", type=int, default=15, help="teams per round robin")
    gt.add_argument("--games-per-pair", type=int, default=10, help="battles for each pair of teams")
    gt.add_argument("--keep-per-cycle", type=int, default=3, help="teams kept after each round robin")
    gt.add_argument("--target", type=int, default=12, help="total teams to keep")
    gt.add_argument("--generation-teams", type=int, default=500, help="random teams generated for each refill")
    gt.add_argument("--generation-battles", type=int, default=10, help="battles per team in each refill")
    gt.add_argument("--pool-size", type=int, default=25)
    gt.add_argument("--moves-pool", type=int, default=8)
    gt.add_argument("--seed", type=int, default=1)
    gt.add_argument("--timeout-ms", type=int, default=60000)
    gt.add_argument("--run-name", default=None)
    gt.set_defaults(func=gauntlet_cmd)

    vr = sub.add_parser("variants", help="alternative sets for kept teams, round robin, keep the best set per team")
    vr.add_argument("--ruleset", required=True)
    vr.add_argument("--simulator", default=config.DEFAULT_SHOWDOWN_DIR)
    vr.add_argument("--source-run", required=True, help="gauntlet run whose final_teams.json is used")
    vr.add_argument("--teams-file", default=None, help="override the teams file path")
    vr.add_argument("--variants-per-team", type=int, default=3)
    vr.add_argument("--games-per-pair", type=int, default=6, help="games between each pair of variants of different teams")
    vr.add_argument("--pool-size", type=int, default=25)
    vr.add_argument("--moves-pool", type=int, default=8)
    vr.add_argument("--seed", type=int, default=1)
    vr.add_argument("--timeout-ms", type=int, default=60000)
    vr.add_argument("--run-name", default=None)
    vr.set_defaults(func=variants_cmd)

    bm = sub.add_parser("build-meta", help="repeatable meta: make-teams -> gauntlet -> variants, in one command")
    bm.add_argument("--ruleset", required=True)
    bm.add_argument("--simulator", default=config.DEFAULT_SHOWDOWN_DIR)
    bm.add_argument("--name", required=True, help="meta name; outputs go under meta/<name>/")
    bm.add_argument("--seed", type=int, default=1)
    bm.add_argument("--pool-size", type=int, default=25, help="meta pool: top N ladder Pokemon (at most 30)")
    bm.add_argument("--generation-teams", type=int, default=500)
    bm.add_argument("--generation-battles", type=int, default=10)
    bm.add_argument("--gauntlet-games-per-pair", type=int, default=10)
    bm.add_argument("--gauntlet-keep-per-cycle", type=int, default=3)
    bm.add_argument("--gauntlet-target", type=int, default=12)
    bm.add_argument("--variants-per-team", type=int, default=3)
    bm.add_argument("--variants-games-per-pair", type=int, default=6)
    bm.set_defaults(func=build_meta_cmd)

    bk = sub.add_parser("break-meta", help="challengers with 1+ Pokemon ranked 26-50 battle the meta; repeat with set changes")
    bk.add_argument("--ruleset", required=True)
    bk.add_argument("--simulator", default=config.DEFAULT_SHOWDOWN_DIR)
    bk.add_argument("--meta", required=True, help="meta name from build-meta")
    bk.add_argument("--name", default=None, help="output name under breaks/")
    bk.add_argument("--seed", type=int, default=1)
    bk.add_argument("--meta-pool-size", type=int, default=25, help="must match the meta's pool size (at most 30); challengers use Pokemon ranked beyond it")
    bk.add_argument("--challengers", type=int, default=500)
    bk.add_argument("--games-per-opponent", type=int, default=4, help="games against each meta team")
    bk.add_argument("--threshold-start", type=float, default=0.5, help="round 1 win-rate bar (0.5 = winning record)")
    bk.add_argument("--threshold-step", type=float, default=0.05, help="bar rises by this much each round")
    bk.add_argument("--target", type=int, default=5, help="stop once this many teams or fewer qualify")
    bk.add_argument("--max-rounds", type=int, default=30)
    bk.add_argument("--variants-per-team", type=int, default=3)
    bk.add_argument("--moves-pool", type=int, default=8)
    bk.add_argument("--timeout-ms", type=int, default=60000)
    bk.set_defaults(func=break_meta_cmd)

    ex = sub.add_parser("export-pokepaste", help="export a teams file as pokepaste text (Showdown's own export)")
    ex.add_argument("--ruleset", required=True)
    ex.add_argument("--simulator", default=config.DEFAULT_SHOWDOWN_DIR)
    ex.add_argument("--input", required=True, help="a final_teams.json, best_sets.json or top_teams.json")
    ex.add_argument("--output", required=True, help="text file to write")
    ex.set_defaults(func=export_cmd)

    sv = sub.add_parser("serve", help="run the meta and counter page locally (Pikalytics fetch, build, counters)")
    sv.add_argument("--simulator", default=config.DEFAULT_SHOWDOWN_DIR)
    sv.add_argument("--port", type=int, default=8765)
    sv.set_defaults(func=lambda a: (serve_page(a.port, a.simulator), EXIT_OK)[1])

    chk = sub.add_parser("check-ruleset", help="verify a ruleset: Showdown format exists and Pikalytics publishes it")
    add_common(chk)
    chk.set_defaults(func=check_ruleset_cmd)

    new = sub.add_parser("new-ruleset", help="create pipeline/rulesets/<id>.json")
    new.add_argument("id", help="short lowercase id, also the output folder, e.g. gen9vgc2026regf")
    new.add_argument("--description", required=True)
    new.add_argument("--regulation-code", required=True, help="e.g. F, M-D")
    new.add_argument("--regulation-name", required=True, help="e.g. 'Regulation Set F'")
    new.add_argument("--game", default="Pokemon Champions")
    new.add_argument("--pikalytics-format-code", required=True, help="from the Pikalytics URL, e.g. gen9vgc2026regf")
    new.add_argument("--pikalytics-format-name", required=True)
    new.add_argument("--showdown-format", required=True,
                     help="exact name in the Showdown checkout, e.g. '[Gen 9] VGC 2026 Reg F'")
    new.add_argument("--level", type=int, default=50)
    new.add_argument("--tournament-builds", action=argparse.BooleanOptionalAction, default=False,
                     help="true only for the format Pikalytics serves at /ai/builds (currently Reg M-D)")
    new.add_argument("--note-ladder", default=None, help="rating-cutoff note for the ladder source")
    new.add_argument("--note-tournament", default=None)
    new.add_argument("--note-ingame", default=None)
    new.set_defaults(func=new_ruleset_cmd)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    args = parser.parse_args(argv)
    return args.func(args)
