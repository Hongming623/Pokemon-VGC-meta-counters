#!/usr/bin/env node
'use strict';
// Runs one bot-vs-bot battle in the VGC 2026 Reg M-D doubles format
// ([Gen 9 Champions] VGC 2026 Reg M-D), using the format's own rules.
//
// Each side gets a randomly generated team that passes the format's validator
// (the generator alone does not enforce Item Clause, so teams are regenerated
// until they are legal). Team Preview picks are made by the random AI.
//
// Requires `setup.sh` to have been run first.
// Usage: node run-vgc-battle.js [path-to-pokemon-showdown-folder]
//
// Prints the teams and the battle log, and saves the log to battles/.

const fs = require('fs');
const path = require('path');

const root = path.resolve(process.argv[2] || process.env.SHOWDOWN_DIR || path.join(__dirname, 'simulator'));
const dist = path.join(root, 'dist');
const formatName = '[Gen 9 Champions] VGC 2026 Reg M-D';

const { BattleStream, getPlayerStreams, Teams, TeamValidator } = require(path.join(dist, 'sim/index.js'));
const { RandomPlayerAI } = require(path.join(dist, 'sim/tools/random-player-ai.js'));

const validator = TeamValidator.get(formatName);

function generateLegalTeam() {
  for (let attempt = 0; attempt < 1000; attempt++) {
    const team = Teams.generate(formatName);
    if (!validator.validateTeam(team)) return team;
  }
  throw new Error('Could not generate a legal team for ' + formatName);
}

const team1 = generateLegalTeam();
const team2 = generateLegalTeam();

const header = [
  `Format: ${formatName}`,
  '',
  '=== Bot 1 team ===',
  Teams.export(team1),
  '=== Bot 2 team ===',
  Teams.export(team2),
  '',
].join('\n');
process.stdout.write(header);

const streams = getPlayerStreams(new BattleStream());
const p1 = new RandomPlayerAI(streams.p1);
const p2 = new RandomPlayerAI(streams.p2);
void p1.start();
void p2.start();

const logLines = [];
(async () => {
  for await (const chunk of streams.spectator) {
    logLines.push(chunk);
    process.stdout.write(chunk + '\n');
  }
  const log = logLines.join('\n');
  const winMatch = log.match(/^\|win\|(.*)$/m);
  const result = winMatch ? `Winner: ${winMatch[1]}` : (/^\|tie/m.test(log) ? 'Result: tie' : 'Result: unknown');
  const turns = (log.match(/^\|turn\|(\d+)/gm) || []).length;
  const summary = `\n${result} (${turns} turns)\n`;
  process.stdout.write(summary);

  const outDir = path.join(__dirname, 'battles');
  fs.mkdirSync(outDir, { recursive: true });
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const outFile = path.join(outDir, `vgc-reg-m-d-${stamp}.log`);
  fs.writeFileSync(outFile, header + log + summary);
  process.stdout.write(`Saved to ${outFile}\n`);
})();

const spec = { formatid: formatName };
void streams.omniscient.write(`>start ${JSON.stringify(spec)}
>player p1 ${JSON.stringify({ name: 'Bot 1', team: Teams.pack(team1) })}
>player p2 ${JSON.stringify({ name: 'Bot 2', team: Teams.pack(team2) })}`);
