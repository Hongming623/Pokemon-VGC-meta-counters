# Pokemon-VGC-meta-counters
Test teams

## Usage
1. `bash setup.sh` — installs and builds the Pokemon Showdown simulator (needs Node 22+).
2. `node run-battle.js` — one random bot-vs-bot singles battle.
3. `node run-vgc-battle.js` — one bot-vs-bot battle in `[Gen 9 Champions] VGC 2026 Reg M-D`. Prints the teams and log, and saves the log to `battles/`.

Format rules are in `formats.ts` (identical to the simulator's `config/formats.ts`); custom rules are described in `CUSTOM-RULES.md`.
