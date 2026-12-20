# Pokemon-VGC-meta-counters

Finds strong VGC teams for Pokémon Champions formats (Reg M-D and Reg M-C). It uses Pikalytics usage data, builds teams, battles them in a local copy of Pokémon Showdown, and shows the results in a web page. Teams can be checked and added by hand. For a plain-language explanation, see [HOW_IT_WORKS.txt](HOW_IT_WORKS.txt).

## Quick start (step by step)

Works on macOS, Linux, and Windows (on Windows, use Git Bash or WSL for the `bash` commands).

**1. Install the tools you need**

- **Python 3.9 or newer.** Check with `python3 --version` (on Windows, `python --version`). Download from https://www.python.org/downloads/ if missing.
- **Node.js 22 or newer** (24 recommended). Check with `node -v`. Download from https://nodejs.org/ if missing.
- **Git.** Check with `git --version`. Download from https://git-scm.com/ if missing.

**2. Download this project**

```bash
git clone https://github.com/Hongming623/Pokemon-VGC-meta-counters.git
cd Pokemon-VGC-meta-counters
```

Or, without git, download the ZIP from the terminal and unzip it:

```bash
curl -L -o Pokemon-VGC-meta-counters.zip https://github.com/Hongming623/Pokemon-VGC-meta-counters/archive/refs/heads/main.zip
unzip Pokemon-VGC-meta-counters.zip
cd Pokemon-VGC-meta-counters-main
```

(Or, on the GitHub page, click **Code > Download ZIP**.)

**3. Set up the battle simulator (once, takes a few minutes)**

```bash
bash setup.sh
```

This downloads Pokémon Showdown into a folder called `simulator/` inside the project and builds it. If you already have a copy of Pokémon Showdown somewhere else, run `bash setup.sh /path/to/that/folder` instead. You can also set the environment variable `SHOWDOWN_DIR` to that folder.

**4. Start the server**

```bash
python3 -m pipeline serve
```

Leave this window open. It prints an address, which is **http://127.0.0.1:8765/**.

**5. Open the page**

Open http://127.0.0.1:8765/ in your browser. The page starts with the saved meta and usage data, so you can use it straight away. To stop the server, press Ctrl+C in its window.

**Optional: refresh the usage data** from Pikalytics (takes about 5 minutes, and needs the internet):

```bash
python3 -m pipeline refresh --ruleset regmd
```

Or press **Update usage data** on the page.

**If something goes wrong**

- `python3: command not found`: try `python` instead, or install Python from python.org.
- "Not connected" on the page: the server is not running. Go back to step 4.
- "Simulator build not found": run step 3 again.
- Anything else: the **Troubleshooting** section below and `HOW_IT_WORKS.txt` cover more cases.

## Using the web page

The page has three steps. Each one can be repeated.

1. **Step 1 · Meta teams.** The *meta* is about 12 strong teams built from the most-used Pokémon.
   - **Build meta** creates the first meta.
   - **Regenerate meta** builds a new meta as a *candidate*. Press **Save as current meta** to keep it, or **Discard** to throw it away. The current meta does not change until you save.
   - **Add teams** runs the same process again and adds new teams to the current meta. Teams already in it are skipped.
   - **Clear meta** deletes the current meta (after a confirmation).
   - **Add teams from pokepaste** adds teams that you upload as a `.txt` file or paste one at a time. Each team needs 4 Pokémon and must be legal. A file can hold several teams, separated by lines that start with `###`.
   - **Advanced settings** hold the less common options. The defaults are fine for most uses.
2. **Step 2 · Counter teams.** Finds teams that beat the current meta. The win-rate bar starts at 55% and rises 10 points each round.
   - **Find counters** creates a new counter run. **Add counters** adds to the run for the current meta. **Regenerate counters** repeats the search with a new random seed.
3. **Step 3 · Test a team.** Upload your team as a pokepaste (one team or a file of several). Each team plays 10 games against every meta team. A win rate above 55% is a *good counter*.

Results appear on three tabs: **Meta teams**, **Counter teams** and **Team test**. On **Meta teams**, the chips show the Pokémon that appear most often. On **Counter teams**, every team includes at least one Pokémon outside the meta (ranked below the meta's cutoff); those are highlighted with their rank. Sprites come from `sprites/`. If that folder is missing, the page still works, just without images.

**Update usage data** (under *Usage data*) fetches fresh Pikalytics data. It is rate-limited and cached for 24 hours.

## Command line

Everything the page does can also be run from the terminal. Run `python3 -m pipeline --help` for the full list.

```bash
python3 -m pipeline refresh --ruleset regmd          # fetch usage data from Pikalytics
python3 -m pipeline build-meta --ruleset regmd --name top30 --pool-size 30
python3 -m pipeline break-meta --ruleset regmd --meta top30 --meta-pool-size 30 --name counters-top30 --seed 1
python3 -m pipeline export-pokepaste --help          # convert saved teams to pokepaste text
python3 -m pipeline rulesets                         # list the formats
```

## Keeping data safe

- **Pinned copy (committed):** `python3 -m pipeline pin --ruleset regmd` saves the current usage data into `data/pinned/regmd/`. Refresh never changes this copy. When the server starts and a format has no live data, it restores that format from the pinned copy. `python3 -m pipeline use-pinned --ruleset regmd` restores it by hand.
- **Snapshot (local only):** `python3 -m pipeline snapshot` copies the raw Pikalytics pages and the usage data into `data/snapshots/`. The folder is git-ignored, because it holds Pikalytics content. The `SNAPSHOT.txt` inside says how to rebuild from it without network access.

## Tests

```bash
python3 -m unittest discover -s pipeline/tests -t .
```

## Folder guide

| Path | What it is |
| --- | --- |
| `pipeline/` | Python code: data refresh, team generation, battles, the meta and counter loops, the web server |
| `pipeline/rulesets/` | One JSON file per format. A new format needs only a new file here (see below). |
| `pipeline/*.js` | Node scripts that talk to the simulator (validate teams, run battles, read and write pokepastes) |
| `counter/index.html` | The web page. It is one file. |
| `data/<format>/` | Saved data: usage files, `meta/` and `breaks/` runs |
| `data/pinned/` | The committed pinned copy of the usage data |
| `sprites/` | Pokémon images. The server serves `sprites/champions/`. |
| `formats.ts`, `CUSTOM-RULES.md` | Format rules for the simulator (see below) |
| `setup.sh` | Builds the Pokémon Showdown simulator |

Temporary folders (`data/<format>/team-runs/`, `gauntlet/`, `variants/`) and `data/cache/` and `data/snapshots/` are git-ignored. They can be deleted safely; they are rebuilt when needed.

## Other scripts

- `node run-battle.js`: one random bot-vs-bot singles battle.
- `node run-vgc-battle.js`: one bot-vs-bot battle in `[Gen 9 Champions] VGC 2026 Reg M-D`. Prints the teams and log, and saves the log to `battles/`.

Format rules are in `formats.ts` (identical to the simulator's `config/formats.ts`); custom rules are described in `CUSTOM-RULES.md`.

## Pikalytics ruleset data pipeline

Pulls usage, moves, items, abilities, teammates, natures and Stat Point spreads from Pikalytics for one VGC ruleset, checks every name and move against the local Pokemon Showdown checkout, and writes JSON to `data/<ruleset>/`.

Everything format-specific lives in one file per ruleset: `pipeline/rulesets/<id>.json`. Adding a ruleset means adding that file. No code changes.

### Refresh a ruleset (one command)

```bash
python3 -m pipeline refresh --ruleset regmd
```

This reuses cached Pikalytics pages younger than 24 hours. For a full fresh pull, add `--max-age 0` (about 260 requests at one per second, roughly 5 minutes for Reg M-D). Use `--offline` to rebuild from the cache without network access.

Requirements: Python 3.9+, Node.js, and the Showdown checkout from `setup.sh`. If the checkout is elsewhere, set `SHOWDOWN_DIR=/path/to/pokemon-showdown-master`.

### Pinned copy (committed)

```bash
python3 -m pipeline pin --ruleset regmd     # save the current usage data to data/pinned/regmd/
python3 -m pipeline use-pinned --ruleset regmd
```

`data/pinned/<ruleset>/` holds the derived datasets (usage, tournament builds, ranked natures) as committed JSON. Refresh never writes there. When the server starts and a format has no live data, it restores that format from its pinned copy. Only the derived datasets are pinned; raw Pikalytics pages stay out of git.

### Keep a snapshot (when Pikalytics is down)

```bash
python3 -m pipeline snapshot
```

Copies the raw Pikalytics pages (`data/cache/`) and the usage datasets into `data/snapshots/pikalytics-<date>/`. To rebuild from a snapshot with no network access, run `refresh --offline --cache-dir <snapshot>/cache` (the exact command is in the snapshot's `SNAPSHOT.txt`). Snapshots are git-ignored.

### Add a new ruleset

1. **Find the two names.** The Pikalytics format code is in the URL, e.g. `.../ai/pokedex/gen9championsvgc2026regmc`. The Showdown format name is the exact string in the Showdown checkout, e.g. `[Gen 9 Champions] VGC 2026 Reg M-C`. To list the Showdown names:
   ```bash
   node -e "const {Dex}=require('/path/to/pokemon-showdown-master/dist/sim/index.js'); for (const f of Dex.formats.all()) if (/VGC 2026/.test(f.name)) console.log(f.name)"
   ```
2. **Create the file:**
   ```bash
   python3 -m pipeline new-ruleset regmc \
     --description "Pokemon Champions VGC 2026 Regulation Set M-C (doubles)" \
     --regulation-code M-C --regulation-name "Regulation Set M-C" \
     --pikalytics-format-code gen9championsvgc2026regmc \
     --pikalytics-format-name "Pokemon Champions VGC 2026 Regulation Set M-C" \
     --showdown-format "[Gen 9 Champions] VGC 2026 Reg M-C"
   ```
   Add `--tournament-builds` only if Pikalytics serves `/ai/builds/<name>` for this format (see below). Add `--note-ladder`, `--note-tournament`, `--note-ingame` to record any rating-cutoff wording Pikalytics gives for the format.
3. **Check it:** `python3 -m pipeline check-ruleset --ruleset regmc`. This confirms the Showdown format exists and that Pikalytics publishes the format. It fails with a clear message if either is wrong.
4. **Refresh it:** `python3 -m pipeline refresh --ruleset regmc`.

`python3 -m pipeline rulesets` lists every ruleset and whether its file is valid.

### What the ruleset file controls

| Field | Meaning |
|-------|---------|
| `id` | Short name; must match the file name. Also the output folder `data/<id>/`. |
| `regulation_code`, `regulation_name`, `game`, `description` | Metadata written to the output and manifest. |
| `pikalytics_format_code` | The format code in Pikalytics URLs. The overview must identify it or the run stops. |
| `pikalytics_format_name` | Display name written to the manifest. |
| `showdown_format` | The format in the local Showdown checkout. Sets the mod (Champions, Gen 9, ...) and the validation rules. |
| `level` | Level used for legality checks (50 for VGC). |
| `tournament_builds` | `true` only if Pikalytics serves `/ai/builds/<name>` for this format. Pikalytics serves that endpoint for its default format only (currently Reg M-D). When `false`, `tournament.json` is written empty with a note. |
| `rating_cutoff_note` | Text for the ladder, tournament and in-game ranked sources. Copy exactly what Pikalytics says for the format. |

### Rulesets in this repo

| id | Format | Tournament builds |
|----|--------|-------------------|
| `regmd` | Pokemon Champions VGC 2026 Reg M-D | yes (default format) |
| `regmc` | Pokemon Champions VGC 2026 Reg M-C | no (not served by Pikalytics) |

### Output (`data/<id>/`)

| File | Source | Contents |
|------|--------|----------|
| `showdown_ladder.json` | Pikalytics Pokemon Showdown battle usage | Ladder Pokemon from the overview: usage %, win rate, record, moves, items, abilities, teammates |
| `tournament.json` | Pikalytics tournament team sheets | Builds per Pokemon: item, ability, moves, share %, record, paired teammates |
| `ingame_ranked.json` | Pikalytics in-game ranked data | Top nature and top Stat Point spread |
| `manifest.json` | — | Ruleset, source, retrieval dates, rating-cutoff notes, validation counts, fetch errors |

The three sources are never merged. Each file names its own source and rating-cutoff note.

Each Pokemon entry includes:
- National Dex number, form, Mega details (`is_mega`, `mega_stone`, `team_species`) from the local Showdown Dex.
- `name_differs_from_showdown` where Pikalytics spells a name differently from Showdown.
- `legal` flags on moves, abilities and items. A failed check is flagged, not dropped.
- `abilities_data_warning` when most of a Pokemon's listed abilities are illegal. This is a provider problem, shown next to the data.

Principles:
- Usage percentages keep their published precision (`52.49`, `98.596`). Nothing is recalculated or filled in.
- A value Pikalytics does not publish is `null`. Nothing is guessed.
- If any page fails, nothing is written and the run exits with code 2. `--allow-partial` keeps a partial dataset and lists the failures in the manifest.

### Access policy

- Only Pikalytics' AI Markdown pages (`/ai/...`) and `/ai-sitemap.xml` are used. These are the endpoints Pikalytics publishes for AI and automated use. Its robots.txt allows crawling by all user agents.
- One request at a time, at least one second apart. Cached pages are reused for 24 hours, matching Pikalytics' `max-age`. Retry-After is honoured.
- The `/api/l/...` list endpoint used by the older `pokemon-champions-scraper` returns a Cloudflare managed challenge (HTTP 403) to automated clients. This pipeline does not call it. If a challenge appears, the run stops with exit code 3. It is never solved or bypassed.
- Pikalytics asks to be credited. `manifest.json` carries the attribution line.
- The raw page cache (`data/cache/`) is Pikalytics content and is git-ignored. Commit only the derived datasets.

### Known limits

- The ladder covers only the Pokemon Pikalytics lists in its overview (50 per format).
- Only the top nature and top Stat Point spread are published, so only those are stored.
- Stat Point totals are not published with builds, so the legality check skips the Stat Point rule.
- Lycanroc has no single Showdown species, and Pikalytics does not say which form its builds are for. Those builds keep their raw heading text, with item and ability left empty.
- Some Pikalytics moves are flagged illegal by the local Champions learnset (e.g. Indeedee's Follow Me, Excadrill's Play Rough, Raichu's Zing Zap). The data is kept as published. Check the simulator's learnset data before treating these as Pikalytics errors.
- Reg M-C's ladder ability lists look format-wide rather than per Pokemon (see `abilities_data_warning`). Report this to Pikalytics before relying on Reg M-C ability usage.

### Troubleshooting

| Message | Fix |
|---------|-----|
| `Unknown Showdown format` | Use the exact name from the Showdown checkout (see step 1). |
| `Pokemon Showdown is not built` | Run `bash setup.sh`, or set `SHOWDOWN_DIR`. |
| `Overview does not identify ...` | The `pikalytics_format_code` is wrong, or Pikalytics no longer publishes the format. |
| `Cloudflare challenge` (exit 3) | Pikalytics is blocking automated access. Wait, then retry later. Do not try to bypass it. |
| `page(s) failed or were missing` (exit 2) | Retry the run. Use `--allow-partial` only if you accept a partial dataset. |

### Tests

```bash
python3 -m unittest discover -s pipeline/tests -t .
```

The tests cover the parsers, the ruleset loader, and the Showdown checks (skipped if the checkout is not built).

## Random team runs (`make-teams`)

Builds random teams from the top Pokémon of a ruleset, battles them with random moves, and keeps the best distinct teams. Requires the ruleset's data (`refresh` first).

```bash
python3 -m pipeline make-teams --ruleset regmd --pool-size 25 --teams 500 --battles-per-team 10 --keep 15 --seed 1
```

| Parameter | Default | Meaning |
|-----------|---------|---------|
| `--ruleset` | required | Ruleset id (`regmd`, ...). |
| `--pool-size` | 25 | Top N Pokémon on the ladder (by usage) to draw from. |
| `--teams` | 500 | Random legal teams to generate. |
| `--team-size` | 4 | Pokémon per team (battle team size). |
| `--battles-per-team` | 10 | Battles each team plays, against random opponents from the same set of teams. |
| `--keep` | 15 | Distinct teams to keep. |
| `--moves-pool` | 8 | Most common legal moves per Pokémon to choose from (4 are picked). |
| `--seed` | 1 | Same seed and same data give the same run. |
| `--timeout-ms` | 60000 | Per-battle time limit. |
| `--run-name` | derived from parameters | Output folder name. |

How it works:
- **Pool:** each Pokémon's common moves, items and abilities come from `showdown_ladder.json`. Its nature and Stat Point spread come from `ingame_ranked.json`. A Pokémon without a usable nature or any legal moves, items or abilities is skipped and listed in the manifest. Nothing is invented.
- **Teams:** usage-weighted items (no duplicates, Item Clause), abilities and moves. The Showdown validator checks every team, and illegal ones are rejected and regenerated.
- **Battles:** both sides choose random moves (`RandomPlayerAI`). Every battle has its own seed.
- **Ranking:** teams with the same set of Pokémon count as one team. The higher win rate is kept. Win rate is wins divided by battles.

Outputs in `data/<ruleset>/team-runs/<run-name>/`:

| File | Contents |
|------|----------|
| `manifest.json` | Parameters, pool and skipped Pokémon, rejection reasons, battle outcomes, distinct-set count. |
| `teams.json` | Every generated team with its record. |
| `battles.json` | Every battle: teams, seeds, winner, turns. Enough to replay any result. |
| `top_teams.json` | The kept teams in rank order, with full sets. |

Notes:
- The format asks for six Pokémon on the team sheet, but a battle only brings four, so the team-size check is skipped. Placeholder Pokémon are not needed.
- With 10 battles per team, win rates are noisy. Several top teams show 10-0, which is a small sample. Raise `--battles-per-team` for a firmer ranking.

## Meta and counter page

The page builds a **meta** (a set of strong 4-Pokémon teams, found by battling random teams in the simulator), then finds **counter teams** that beat it. Each step can be repeated to add more teams.

```bash
python3 -m pipeline serve          # then open the address it prints (http://127.0.0.1:8765/)
```

The server runs on this computer only (127.0.0.1). Long runs are background jobs, and only one runs at a time.

- **Update data from Pikalytics** refreshes the ruleset's usage data through the cached, rate-limited pipeline.
- **Build meta** creates the first meta. **Add teams** runs the same process again and adds the new teams to the current meta, skipping any identical teams.
- **Regenerate meta** builds a new meta as a candidate. The current meta stays until you press **Save as current meta**; **Discard** removes the candidate.
- **Step 3 · Test a team** takes one or more uploaded pokepastes and plays each team 10 games against every team in the current meta. A win rate above 55% is a *good counter*; otherwise it is *not a good counter*. Results show in the Team test tab and are not saved.
- **Add teams from pokepaste** uploads a `.txt` file, or takes one pasted team. Each team must have 4 Pokémon and be legal in the format. A file can hold several teams separated by lines starting with `###`. Valid teams are added to the current meta; pasted teams have no win rate, since they haven't been battled here.
- **Step 2 · Find new counters** runs the counter search against the current meta. The win-rate bar starts at 55% and rises 10 points each round until 15 or fewer teams remain. The final list is the best 5 teams by win rate (the default "Number of teams"). If too few teams pass, the search falls back to the previous cutoff, or repeats with new challengers if the first round is short. Each step generates 100 random teams by default. **Add counters to this run** adds more counter teams to a saved counter run.
- **Advanced settings** on each step hold the less common options (seed, game counts, rounds, variants).

Saved runs are listed with a plain description (for example "12 teams from the top 25 Pokémon"). The results view highlights the Pokémon that appear in the most teams. Each run is saved in `data/<ruleset>/meta/<name>/` or `data/<ruleset>/breaks/<name>/`.

The same steps from the command line:

```bash
python3 -m pipeline build-meta --ruleset regmd --name top30 --pool-size 30
python3 -m pipeline break-meta --ruleset regmd --meta top30 --meta-pool-size 30 --name top30 --seed 1
```
