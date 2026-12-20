"""Local server for the meta and counter page.

Serves counter/index.html on 127.0.0.1 and a JSON API. Long runs are background jobs
that the page polls. Only one job runs at a time, since each one uses every core.

  GET  /api/rulesets                        ruleset list
  POST /api/refresh?ruleset=ID              refresh from Pikalytics (cached, rate-limited)
  GET  /api/listing?ruleset=ID              saved metas and counter runs
  POST /api/build-meta?ruleset=ID           job: make-teams -> gauntlet -> variants
  POST /api/break-meta?ruleset=ID           job: challengers vs a saved meta, rising bar
  GET  /api/job?id=N                        job state and log
  GET  /api/meta?ruleset=ID&name=NAME       saved meta teams with pokepastes
  GET  /api/breaks?ruleset=ID&name=NAME     saved counter teams with pokepastes

POST requests need the header X-Counter-Client: 1. Only known ruleset ids and simple
folder names are accepted. The server binds to 127.0.0.1 only.
"""

import itertools
import json
import logging
import re
import threading
from argparse import Namespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config
from .meta import add_teams, break_meta, build_meta
from .rulesets import list_rulesets, load_ruleset, RulesetError
from .teams import ShowdownUnavailable, export_pokepaste, import_pokepaste, load_pool
from .meta import test_counters
from .validation import run_checks
import shutil
from datetime import datetime, timezone

log = logging.getLogger("pipeline.serve")
PAGE = Path(__file__).resolve().parent.parent / "counter" / "index.html"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
EXIT_MESSAGES = {
    0: "Refreshed from Pikalytics.",
    1: "Bad request for this ruleset.",
    2: "Some Pikalytics pages failed; the saved data was not replaced.",
    3: "Pikalytics returned a bot challenge. Nothing was fetched past it. Try again later.",
    4: "Pokemon Showdown is not built. Run setup.sh.",
}
REFRESH_LOCK = threading.Lock()
JOB_LOCK = threading.Lock()
JOBS = {}
_next_job = itertools.count(1)


def _start_job(label: str, fn):
    """Run fn(log) in a thread. Returns the job id, or None if another job is running."""
    if not JOB_LOCK.acquire(blocking=False):
        return None
    job_id = next(_next_job)
    JOBS[job_id] = {"label": label, "state": "running", "log": [], "result": None, "error": None}

    def run():
        job = JOBS[job_id]
        try:
            job["result"] = fn(lambda msg: job["log"].append(str(msg)))
            job["state"] = "done"
        except Exception as err:  # report to the page, keep the server alive
            log.exception("job %s failed", label)
            job["state"] = "error"
            job["error"] = str(err)
        finally:
            JOB_LOCK.release()

    threading.Thread(target=run, daemon=True).start()
    return job_id


# Meta size limit: counters come from the Pokemon ranked below it, and the data has the top 50.
MAX_META_POOL = 30

SPRITE_DIR = config.ROOT / "sprites" / "champions"   # Champions front sprites, named by species (see sprites/README.md)
SPRITE_NAME_RE = re.compile(r"^[a-z0-9_\-]+\.png$")


def _flatten(text: str) -> str:
    """sprites/README.md naming: a run of non-alphanumerics becomes '_' between words, else nothing."""
    out = []
    for i, ch in enumerate(text):
        if ch.isalnum():
            out.append(ch.lower())
        elif 0 < i < len(text) - 1 and text[i - 1].isalnum() and not text[i + 1].isalnum():
            continue
        elif 0 < i < len(text) - 1 and text[i - 1].isalnum():
            out.append("_")
    return "".join(out)


def sprite_file(species: str):
    """The sprite file name for a species (or None). Tries the whole name, then base-plus-forme."""
    candidates = [f"s{_flatten(species)}.png"]
    base, sep, forme = species.partition("-")
    if sep:
        candidates.append(f"s{_flatten(base)}-o{_flatten(forme)}.png")
    for name in candidates:
        if (SPRITE_DIR / name).exists():
            return name
    return None


def sprites_for(species_list):
    out = {}
    for sp in set(species_list):
        f = sprite_file(sp)
        if f:
            out[sp] = f"/sprite/{f}"
    return out


def _json(handler, status, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(data)


def _read_json_body(handler):
    length = int(handler.headers.get("Content-Length") or 0)
    if length == 0:
        return {}
    if length > 1_000_000:
        raise ValueError("Request body too large.")
    return json.loads(handler.rfile.read(length).decode("utf-8"))


def _int(body, key, default, lo, hi):
    try:
        value = int(body.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a whole number")
    if not lo <= value <= hi:
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return value


def _float(body, key, default, lo, hi):
    try:
        value = float(body.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not lo <= value <= hi:
        raise ValueError(f"{key} must be between {lo} and {hi}")
    return value


def _name(body, key):
    value = str(body.get(key, "")).strip().lower()
    if not NAME_RE.match(value):
        raise ValueError(f"{key} must be 1-40 characters: letters, digits and dashes")
    return value


def _optional_name(body, key):
    value = str(body.get(key, "") or "").strip().lower()
    if not value:
        return None
    if not NAME_RE.match(value):
        raise ValueError(f"{key} must be a saved run name")
    return value


def _must_exist(path: Path, what: str, name: str):
    if not path.exists():
        raise ValueError(f"No saved {what} named {name}.")


def _must_be_new(folder: Path, name: str):
    if folder.exists():
        raise ValueError(f"A run named {name} already exists. Choose another name.")


def _free_name(data_dir: Path, prefix: str, kind: str) -> str:
    """The first prefix-N name that no run folder uses, including partial or failed runs."""
    taken_dirs = {
        "meta": [data_dir / "meta", data_dir / "gauntlet", data_dir / "variants"],
        "breaks": [data_dir / "breaks"],
    }[kind]
    for n in itertools.count(1):
        name = f"{prefix}-{n}"
        if kind == "meta":
            taken = any((d / name).exists() for d in taken_dirs) or (data_dir / "team-runs" / f"{name}-teams").exists()
        else:
            taken = any((d / name).exists() for d in taken_dirs)
        if not taken:
            return name


def _run_label(folder: Path, kind: str):
    """Plain-English description of a saved run, read from its manifest."""
    manifest_file = folder / "manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else {}
    params = manifest.get("parameters", {})
    added = manifest.get("added_runs", [])
    if kind == "meta":
        entries = json.loads((folder / "best_sets.json").read_text(encoding="utf-8"))
        pool = params.get("meta_pool_size", params.get("pool_size", 25))
        label = f"{len(entries)} teams from the top {pool} Pokémon"
    else:
        entries = json.loads((folder / "final_teams.json").read_text(encoding="utf-8"))
        label = f"{len(entries)} teams that beat {manifest.get('meta', '?')}"
    if added:
        label += f" · {sum(a['teams_added'] for a in added)} added later"
    return {"name": folder.name, "label": label, "count": len(entries),
            "meta": manifest.get("meta"), "pool": params.get("meta_pool_size", params.get("pool_size", 25)),
            "added_runs": [a["run"] for a in added],
            "status": manifest.get("status", "saved"),
            "sort_key": manifest.get("saved_at") or manifest.get("generated_at") or ""}


def listing_for(ruleset):
    d = ruleset.output_dir
    runs = [_run_label(p, "meta") for p in (d / "meta").glob("*") if (p / "best_sets.json").exists()]
    metas = sorted((r for r in runs if r["status"] == "saved"), key=lambda r: r["sort_key"], reverse=True)
    candidates = sorted((r for r in runs if r["status"] == "candidate"), key=lambda r: r["sort_key"], reverse=True)
    breaks = [_run_label(p, "breaks") for p in (d / "breaks").glob("*") if (p / "final_teams.json").exists()]
    breaks.sort(key=lambda r: r["sort_key"], reverse=True)
    return {"metas": metas, "candidates": candidates, "breaks": breaks,
            "has_ladder": (d / "showdown_ladder.json").exists()}


def split_pokepastes(text: str):
    """Teams in a text file: separated by '### ...' header lines or '====' lines. One team if neither."""
    chunks, current = [], []
    for line in text.splitlines():
        if line.startswith("###") or re.fullmatch(r"\s*={3,}\s*", line):
            if "".join(current).strip():
                chunks.append("\n".join(current).strip())
            current = []
        else:
            current.append(line)
    if "".join(current).strip():
        chunks.append("\n".join(current).strip())
    return chunks


def _set_manifest(folder: Path, **fields):
    manifest_file = folder / "manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else {}
    manifest.update(fields)
    manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_handler(simulator: str):
    class Handler(BaseHTTPRequestHandler):
        server_version = "CounterServer/0.2"

        def log_message(self, fmt, *args):
            log.info("%s - %s", self.address_string(), fmt % args)

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _ruleset(self, query):
            rid = query.get("ruleset", [""])[0]
            if rid not in list_rulesets():
                return None
            return load_ruleset(rid)

        def _guard(self, method):
            if not self._host_ok():
                _json(self, 403, {"error": "Only local access is allowed."})
                return False
            if method == "POST" and self.headers.get("X-Counter-Client") != "1":
                _json(self, 403, {"error": "Missing X-Counter-Client header."})
                return False
            return True

        def do_GET(self):
            if not self._guard("GET"):
                return
            url = urlparse(self.path)
            query = parse_qs(url.query)
            try:
                if url.path in ("/", "/index.html"):
                    data = PAGE.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                elif url.path == "/api/rulesets":
                    items = []
                    for rid in list_rulesets():
                        r = load_ruleset(rid)
                        items.append({"id": r.id, "regulation_code": r.regulation_code, "description": r.description})
                    _json(self, 200, {"rulesets": items})
                elif url.path == "/api/listing":
                    ruleset = self._ruleset(query)
                    if ruleset is None:
                        return _json(self, 404, {"error": "Unknown ruleset."})
                    _json(self, 200, listing_for(ruleset))
                elif url.path.startswith("/sprite/"):
                    name = url.path[len("/sprite/"):]
                    path = SPRITE_DIR / name
                    if not SPRITE_NAME_RE.match(name) or not path.is_file():
                        return _json(self, 404, {"error": "No sprite."})
                    data = path.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.end_headers()
                    self.wfile.write(data)
                elif url.path == "/api/job":
                    job = JOBS.get(int(query.get("id", ["0"])[0]))
                    if job is None:
                        return _json(self, 404, {"error": "Unknown job."})
                    _json(self, 200, {k: job[k] for k in ("label", "state", "log", "error")} | {
                        "done": job["state"] != "running"})
                elif url.path in ("/api/meta", "/api/breaks"):
                    ruleset = self._ruleset(query)
                    if ruleset is None:
                        return _json(self, 404, {"error": "Unknown ruleset."})
                    name = query.get("name", [""])[0]
                    if not NAME_RE.match(name):
                        return _json(self, 400, {"error": "Bad name."})
                    if url.path == "/api/meta":
                        path = ruleset.output_dir / "meta" / name / "best_sets.json"
                        entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
                        teams = [e["sets"] for e in entries] if entries else None
                    else:
                        path = ruleset.output_dir / "breaks" / name / "final_teams.json"
                        entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
                        teams = [e["sets"] for e in entries] if entries else None
                    if teams is None:
                        return _json(self, 404, {"error": f"No saved run named {name}."})
                    pastes = export_pokepaste(simulator, teams)
                    out = []
                    for i, (entry, paste) in enumerate(zip(entries, pastes), start=1):
                        row = {"rank": i, "sets": entry["sets"], "paste": paste,
                               "pokemon": [s["species"] for s in entry["sets"]]}
                        for key in ("winrate", "wins", "losses", "ties", "games", "battles", "cycle", "team", "source"):
                            if key in entry:
                                row[key] = entry[key]
                        out.append(row)
                    all_species = [s["species"] for t in teams for s in t]
                    extra = {}
                    if url.path == "/api/breaks":
                        # Which Pokemon sit outside the meta (ladder rank above the meta's cutoff)
                        manifest = json.loads((ruleset.output_dir / "breaks" / name / "manifest.json").read_text(encoding="utf-8"))
                        params = manifest.get("parameters", {})
                        meta_manifest = ruleset.output_dir / "meta" / manifest.get("meta", "") / "manifest.json"
                        meta_params = json.loads(meta_manifest.read_text(encoding="utf-8")).get("parameters", {}) if meta_manifest.exists() else {}
                        cutoff = params.get("meta_pool_size") or meta_params.get("meta_pool_size") or 25
                        ranks = {p["species"]: p["rank"] for p in load_pool(ruleset.output_dir, 50, 8)[0]}
                        extra = {"meta_pool_size": cutoff, "pool_rank": {sp: ranks.get(sp) for sp in set(all_species)}}
                    _json(self, 200, {"name": name, "teams": out, "sprites": sprites_for(all_species), **extra})
                else:
                    _json(self, 404, {"error": "Not found."})
            except (ShowdownUnavailable, RulesetError, ValueError, OSError) as err:
                _json(self, 400, {"error": str(err)})

        def do_POST(self):
            if not self._guard("POST"):
                return
            url = urlparse(self.path)
            query = parse_qs(url.query)
            try:
                if url.path == "/api/refresh":
                    ruleset = self._ruleset(query)
                    if ruleset is None:
                        return _json(self, 404, {"error": "Unknown ruleset."})
                    if not REFRESH_LOCK.acquire(blocking=False):
                        return _json(self, 409, {"error": "A refresh is already running."})
                    try:
                        from .cli import refresh  # lazy import: cli imports this module
                        code = refresh(Namespace(ruleset=ruleset.id, max_age=config.DEFAULT_MAX_AGE_SECONDS,
                                                 offline=False, simulator=simulator, output=None,
                                                 allow_partial=False))
                    finally:
                        REFRESH_LOCK.release()
                    return _json(self, 200 if code == 0 else 502,
                                 {"ok": code == 0, "exit_code": code,
                                  "message": EXIT_MESSAGES.get(code, f"Refresh stopped with exit code {code}.")})

                if url.path == "/api/test-counter":
                    ruleset = self._ruleset(query)
                    if ruleset is None:
                        return _json(self, 404, {"error": "Unknown ruleset."})
                    body = _read_json_body(self)
                    listing = listing_for(ruleset)
                    if not listing["metas"]:
                        return _json(self, 400, {"error": "There is no current meta to test against. Build one first."})
                    meta_name = listing["metas"][0]["name"]
                    games = _int(body, "games", 10, 1, 50)
                    chunks = split_pokepastes(str(body.get("text", "")))
                    if not chunks:
                        return _json(self, 400, {"error": "No teams found in that text."})
                    teams, problems_by_team = [], {}
                    for n, chunk in enumerate(chunks, start=1):
                        try:
                            sets = import_pokepaste(simulator, chunk)
                        except ValueError as err:
                            problems_by_team[n] = [str(err)]
                            continue
                        if len(sets) != 4:
                            problems_by_team[n] = [f"A team needs 4 Pokémon; this one has {len(sets)}."]
                            continue
                        check = run_checks(simulator, ruleset.showdown_format,
                                           {"builds": sets, "teams": [sets], "level": ruleset.level})
                        problems = [f"{b['species']}: {'; '.join(b['problems'])}" for b in check["builds"] if not b["legal"]]
                        problems += check["teams"][0] or []
                        if problems:
                            problems_by_team[n] = problems
                            continue
                        teams.append((n, sets))
                    results = []
                    if teams:
                        scored = test_counters(ruleset.output_dir, simulator, ruleset.showdown_format, meta_name,
                                               [s for _, s in teams], games, seed=_int(body, "seed", 1, 0, 2**31))
                        for (n, sets), r in zip(teams, scored):
                            results.append({"team": n, "pokemon": [s["species"] for s in sets], **{k: r[k] for k in
                                            ("wins", "losses", "ties", "games", "winrate", "label")}})
                    for n in sorted(problems_by_team):
                        results.append({"team": n, "pokemon": [], "label": "Not legal", "problems": problems_by_team[n]})
                    results.sort(key=lambda r: r["team"])
                    all_species = [sp for r in results for sp in r.get("pokemon", [])]
                    return _json(self, 200, {"ok": True, "meta": meta_name, "meta_teams": listing["metas"][0]["count"],
                                      "games_per_meta_team": games, "results": results,
                                      "sprites": sprites_for(all_species)})

                if url.path == "/api/clear-meta":
                    ruleset = self._ruleset(query)
                    if ruleset is None:
                        return _json(self, 404, {"error": "Unknown ruleset."})
                    name = _name(_read_json_body(self), "name")
                    folder = ruleset.output_dir / "meta" / name
                    if not folder.exists():
                        return _json(self, 404, {"error": f"No meta named {name}."})
                    shutil.rmtree(folder)
                    return _json(self, 200, {"ok": True, "message": f"Cleared {name}."})

                if url.path == "/api/save-meta" or url.path == "/api/discard-meta":
                    ruleset = self._ruleset(query)
                    if ruleset is None:
                        return _json(self, 404, {"error": "Unknown ruleset."})
                    name = _name(_read_json_body(self), "name")
                    folder = ruleset.output_dir / "meta" / name
                    if not folder.exists():
                        return _json(self, 404, {"error": f"No meta named {name}."})
                    status = json.loads((folder / "manifest.json").read_text(encoding="utf-8")).get("status", "saved")
                    if status != "candidate":
                        return _json(self, 400, {"error": f"{name} is already saved."})
                    if url.path == "/api/save-meta":
                        _set_manifest(folder, status="saved", saved_at=_now())
                        return _json(self, 200, {"ok": True, "message": f"Saved {name} as the current meta."})
                    shutil.rmtree(folder)
                    return _json(self, 200, {"ok": True, "message": f"Discarded {name}."})

                if url.path in ("/api/add-team", "/api/add-teams"):
                    ruleset = self._ruleset(query)
                    if ruleset is None:
                        return _json(self, 404, {"error": "Unknown ruleset."})
                    body = _read_json_body(self)
                    listing = listing_for(ruleset)
                    if not listing["metas"]:
                        return _json(self, 400, {"error": "There is no current meta to add to. Build one first."})
                    current = listing["metas"][0]["name"]
                    chunks = split_pokepastes(str(body.get("text", "")))
                    if not chunks:
                        return _json(self, 400, {"error": "No teams found in that text."})
                    path = ruleset.output_dir / "meta" / current / "best_sets.json"
                    entries = json.loads(path.read_text(encoding="utf-8"))
                    seen = {json.dumps(e["sets"], sort_keys=True) for e in entries}
                    results, added = [], 0
                    for n, chunk in enumerate(chunks, start=1):
                        try:
                            sets = import_pokepaste(simulator, chunk)
                        except ValueError as err:
                            results.append({"team": n, "ok": False, "problems": [str(err)]})
                            continue
                        name = [s["species"] for s in sets]
                        if len(sets) != 4:
                            results.append({"team": n, "ok": False, "pokemon": name,
                                            "problems": [f"A team needs 4 Pokémon; this one has {len(sets)}."]})
                            continue
                        check = run_checks(simulator, ruleset.showdown_format,
                                           {"builds": sets, "teams": [sets], "level": ruleset.level})
                        problems = [f"{b['species']}: {'; '.join(b['problems'])}" for b in check["builds"] if not b["legal"]]
                        problems += check["teams"][0] or []
                        if problems:
                            results.append({"team": n, "ok": False, "pokemon": name, "problems": problems})
                            continue
                        key = json.dumps(sets, sort_keys=True)
                        if key in seen:
                            results.append({"team": n, "ok": False, "pokemon": name, "problems": ["Already in the meta."]})
                            continue
                        seen.add(key)
                        entries.append({"sets": sets, "pokemon": name, "source": "pasted"})
                        added += 1
                        results.append({"team": n, "ok": True, "pokemon": name, "problems": []})
                    if added:
                        path.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                        manifest = json.loads((path.parent / "manifest.json").read_text(encoding="utf-8"))
                        runs = manifest.get("added_runs", [])
                        runs.append({"run": "pasted by hand", "teams_added": added, "added_at": _now()})
                        _set_manifest(path.parent, added_runs=runs)
                    message = f"Added {added} of {len(chunks)} team{'s' if len(chunks) != 1 else ''} to the current meta."
                    return _json(self, 200, {"ok": added > 0, "message": message, "added": added, "results": results})

                if url.path in ("/api/build-meta", "/api/break-meta"):
                    ruleset = self._ruleset(query)
                    if ruleset is None:
                        return _json(self, 404, {"error": "Unknown ruleset."})
                    body = _read_json_body(self)
                    if url.path == "/api/build-meta":
                        name = _optional_name(body, "name") or _free_name(ruleset.output_dir, "meta", "meta")
                        pool = _int(body, "pool_size", 25, 5, MAX_META_POOL)
                        params = {
                            "seed": _int(body, "seed", 1, 0, 10**9), "meta_pool_size": pool,
                            "generation_teams": _int(body, "generation_teams", 100, 50, 5000),
                            "generation_battles": _int(body, "generation_battles", 10, 1, 50),
                            "gauntlet_games_per_pair": _int(body, "gauntlet_games_per_pair", 10, 1, 50),
                            "gauntlet_keep_per_cycle": _int(body, "gauntlet_keep_per_cycle", 3, 1, 15),
                            "gauntlet_target": _int(body, "gauntlet_target", 12, 1, 50),
                            "variants_per_team": _int(body, "variants_per_team", 3, 1, 10),
                            "variants_games_per_pair": _int(body, "variants_games_per_pair", 6, 1, 50),
                        }
                        add_to = _optional_name(body, "add_to")
                        if add_to:
                            _must_exist(ruleset.output_dir / "meta" / add_to / "best_sets.json", "meta", add_to)
                        _must_be_new(ruleset.output_dir / "meta" / name, name)

                        candidate = bool(body.get("candidate"))

                        def fn(log, name=name, add_to=add_to, candidate=candidate):
                            manifest = build_meta(ruleset, ruleset.output_dir, simulator, name, params, log)
                            if candidate:
                                # Regenerated metas wait for Save; the current meta is untouched.
                                _set_manifest(ruleset.output_dir / "meta" / name, status="candidate")
                                log("Ready. Save it to make it the current meta, or discard it.")
                            if add_to:
                                added = add_teams(ruleset.output_dir / "meta" / add_to,
                                                  ruleset.output_dir / "meta" / name, name, "meta")
                                log(f"Added {added} new teams to {add_to}")
                            return manifest
                        label = f"build meta {name}"
                    else:
                        meta = _name(body, "meta")
                        name = _optional_name(body, "name") or _free_name(ruleset.output_dir, "counters", "breaks")
                        if not (ruleset.output_dir / "meta" / meta / "best_sets.json").exists():
                            return _json(self, 400, {"error": f"No saved meta named {meta}. Build it first."})
                        params = {
                            "seed": _int(body, "seed", 1, 0, 10**9),
                            "meta_pool_size": _int(body, "meta_pool_size", 25, 5, MAX_META_POOL),
                            "challengers": _int(body, "challengers", 100, 50, 5000),
                            "games_per_opponent": _int(body, "games_per_opponent", 4, 1, 20),
                            "threshold_start": _float(body, "threshold_start", 0.55, 0.0, 1.0),
                            "threshold_step": _float(body, "threshold_step", 0.10, 0.0, 0.5),
                            "target": _int(body, "target", 5, 1, 100),
                            "max_rounds": _int(body, "max_rounds", 30, 1, 100),
                            "variants_per_team": _int(body, "variants_per_team", 3, 1, 10),
                            "moves_pool": 8, "timeout_ms": 60000,
                        }
                        add_to = _optional_name(body, "add_to")
                        if add_to:
                            _must_exist(ruleset.output_dir / "breaks" / add_to / "final_teams.json", "counter run", add_to)
                        _must_be_new(ruleset.output_dir / "breaks" / name, name)

                        def fn(log, meta=meta, name=name, add_to=add_to):
                            manifest = break_meta(ruleset, ruleset.output_dir, simulator, meta, name, params, log)
                            if add_to:
                                added = add_teams(ruleset.output_dir / "breaks" / add_to,
                                                  ruleset.output_dir / "breaks" / name, name, "breaks")
                                log(f"Added {added} new counter teams to {add_to}")
                            return manifest
                        label = f"counters to {meta} as {name}"
                    job_id = _start_job(label, fn)
                    if job_id is None:
                        return _json(self, 409, {"error": "Another run is in progress. Wait for it to finish."})
                    return _json(self, 202, {"job": job_id})
                return _json(self, 404, {"error": "Not found."})
            except (ShowdownUnavailable, RulesetError, ValueError, OSError) as err:
                _json(self, 400, {"error": str(err)})

    return Handler


def serve(port: int, simulator: str) -> None:
    # If a ruleset has no live data yet, use its committed pinned copy so the page still works.
    from .pinned import restore_pinned
    from .rulesets import list_rulesets as _ids
    for rid in _ids():
        if restore_pinned(rid):
            print(f"Using the pinned {rid} Pikalytics data (data/pinned/{rid}/).")
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(simulator))
    print(f"Meta and counter page: http://127.0.0.1:{port}/  (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
