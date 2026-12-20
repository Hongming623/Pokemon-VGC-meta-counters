#!/usr/bin/env node
'use strict';
// Parses pokepaste / Showdown export text with the simulator's Teams.import (sim/teams.ts).
// Usage: node import_pokepaste.js <simulator-folder> < request.json > out.json
// Request: { "text": "..." }   Response: { "sets": [ {species, item, ability, moves, nature, evs, ivs, level}, ... ] } or { "error": "..." }
const fs = require('fs');
const path = require('path');

const simRoot = path.resolve(process.argv[2] || '');
const dist = path.join(simRoot, 'dist', 'sim', 'index.js');
if (!fs.existsSync(dist)) {
  process.stderr.write(`Simulator build not found at ${dist}. Run setup.sh first.\n`);
  process.exit(2);
}
const { Teams } = require(dist);
const request = JSON.parse(fs.readFileSync(0, 'utf8'));
const imported = Teams.import(String(request.text || '').trim());
if (!imported || imported.length === 0) {
  process.stdout.write(JSON.stringify({ error: 'No Pokémon found. Paste a pokepaste or Showdown team.' }));
} else {
  const sets = imported.map(s => ({
    species: s.species, item: s.item || '', ability: s.ability || '', moves: s.moves,
    nature: s.nature || '', evs: s.evs, ivs: s.ivs, level: s.level || 50,
  }));
  process.stdout.write(JSON.stringify({ sets }));
}
