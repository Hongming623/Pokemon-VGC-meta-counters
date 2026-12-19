#!/usr/bin/env node
'use strict';
// Runs many bot-vs-bot battles in one Showdown format. Both sides choose random
// moves (RandomPlayerAI), and every battle has its own seed, so runs repeat exactly.
//
// Usage: node simulate_battles.js <simulator-folder> < request.json > results.json
//
// Request: {
//   "format": "[Gen 9 Champions] VGC 2026 Reg M-D",
//   "teams": [ [ {species, item, ability, moves, nature, evs, ivs, level}, ... ], ... ],
//   "battles": [ {"id": 0, "p1": 3, "p2": 17, "seed": [1,2,3,4], "ai1": [5,6,7,8], "ai2": [9,10,11,12]}, ... ],
//   "timeout_ms": 60000
// }
// Response: [ {"id": 0, "winner": "p1" | "p2" | "tie" | "error", "turns": 12, "reason": null}, ... ]

const fs = require('fs');
const path = require('path');

const simRoot = path.resolve(process.argv[2] || '');
const dist = path.join(simRoot, 'dist', 'sim', 'index.js');
if (!fs.existsSync(dist)) {
  process.stderr.write(`Simulator build not found at ${dist}. Run setup.sh first.\n`);
  process.exit(2);
}
const { BattleStream, getPlayerStreams, Teams, Dex } = require(dist);
const { RandomPlayerAI } = require(path.join(simRoot, 'dist', 'sim', 'tools', 'random-player-ai.js'));

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
if (!Dex.formats.get(request.format).exists) {
  process.stderr.write(`Unknown Showdown format: ${request.format}\n`);
  process.exit(3);
}
const timeoutMs = request.timeout_ms || 60000;
const packed = request.teams.map(team => Teams.pack(team));

function runBattle(battle) {
  return new Promise(resolve => {
    const streams = getPlayerStreams(new BattleStream());
    const log = [];
    let done = false;
    const finish = result => {
      if (done) return;
      done = true;
      resolve(result);
    };
    const timer = setTimeout(() => finish({ id: battle.id, winner: 'error', turns: null, reason: 'timeout' }), timeoutMs);

    const ai1 = new RandomPlayerAI(streams.p1, { seed: battle.ai1 });
    const ai2 = new RandomPlayerAI(streams.p2, { seed: battle.ai2 });
    void ai1.start();
    void ai2.start();

    (async () => {
      for await (const chunk of streams.spectator) log.push(chunk);
      clearTimeout(timer);
      const text = log.join('\n');
      const win = text.match(/^\|win\|(.*)$/m);
      const turns = (text.match(/^\|turn\|/gm) || []).length;
      let winner = 'tie';
      if (win) winner = win[1] === 'Bot 1' ? 'p1' : 'p2';
      else if (!/^\|tie/m.test(text)) winner = 'error';
      finish({ id: battle.id, winner, turns, reason: winner === 'error' ? 'no result in log' : null });
    })().catch(err => {
      clearTimeout(timer);
      finish({ id: battle.id, winner: 'error', turns: null, reason: String(err && err.message) });
    });

    streams.omniscient.write(`>start ${JSON.stringify({ formatid: request.format, seed: battle.seed })}
>player p1 ${JSON.stringify({ name: 'Bot 1', team: packed[battle.p1] })}
>player p2 ${JSON.stringify({ name: 'Bot 2', team: packed[battle.p2] })}`);
  });
}

(async () => {
  const results = [];
  for (const battle of request.battles) {
    results.push(await runBattle(battle));
  }
  process.stdout.write(JSON.stringify(results));
})();
