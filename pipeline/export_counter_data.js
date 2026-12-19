#!/usr/bin/env node
'use strict';
// Exports the type chart, species types and move types/categories from the simulator,
// for the counter page. Usage: node export_counter_data.js <simulator-folder> > data.json
const fs = require('fs');
const path = require('path');

const simRoot = path.resolve(process.argv[2] || '');
const dist = path.join(simRoot, 'dist', 'sim', 'index.js');
if (!fs.existsSync(dist)) {
  process.stderr.write(`Simulator build not found at ${dist}. Run setup.sh first.\n`);
  process.exit(2);
}
const { Dex } = require(dist);

const types = Dex.types.all().map(t => t.name).filter(n => n !== 'Stellar');
const MULT = { 0: 1, 1: 2, 2: 0.5, 3: 0 };
const chart = {};
for (const attack of types) {
  chart[attack] = {};
  for (const defend of types) {
    const code = Dex.types.get(defend).damageTaken[attack];
    chart[attack][defend] = MULT[code] ?? 1;
  }
}
const species = {};
for (const s of Dex.species.all()) {
  if (!s.exists) continue;
  species[s.name] = s.types;
}
const moves = {};
for (const m of Dex.moves.all()) {
  if (!m.exists) continue;
  moves[m.name] = [m.type, m.category, m.basePower];
}
process.stdout.write(JSON.stringify({ types, chart, species, moves }));
