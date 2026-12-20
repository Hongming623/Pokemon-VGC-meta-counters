#!/usr/bin/env node
'use strict';
// Runs one random-vs-random battle using the compiled simulator.
// Requires `npm install` and `node build` to have been run in the project first.
// Usage: node run-battle.js [path-to-pokemon-showdown-folder]

const path = require('path');

const root = path.resolve(process.argv[2] || process.env.SHOWDOWN_DIR || path.join(__dirname, 'simulator'));
const dist = path.join(root, 'dist');

const { BattleStream, getPlayerStreams, Teams } = require(path.join(dist, 'sim/index.js'));
const { RandomPlayerAI } = require(path.join(dist, 'sim/tools/random-player-ai.js'));

const streams = getPlayerStreams(new BattleStream());

const spec = { formatid: 'gen9customgame' };
const p1spec = { name: 'Bot 1', team: Teams.pack(Teams.generate('gen9randombattle')) };
const p2spec = { name: 'Bot 2', team: Teams.pack(Teams.generate('gen9randombattle')) };

// Start both players. Each AI reads requests from its own stream and writes choices back.
const p1 = new RandomPlayerAI(streams.p1);
const p2 = new RandomPlayerAI(streams.p2);
void p1.start();
void p2.start();

// Print the battle log (spectator view) to the terminal.
(async () => {
  for await (const chunk of streams.spectator) {
    process.stdout.write(chunk + '\n');
  }
})();

// Kick off the battle.
void streams.omniscient.write(`>start ${JSON.stringify(spec)}
>player p1 ${JSON.stringify(p1spec)}
>player p2 ${JSON.stringify(p2spec)}`);
