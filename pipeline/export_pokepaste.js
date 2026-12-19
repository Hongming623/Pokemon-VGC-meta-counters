#!/usr/bin/env node
'use strict';
// Exports teams with the simulator's own Teams.export (sim/teams.ts), which pokepaste accepts.
// Usage: node export_pokepaste.js <simulator-folder> < request.json > out.json
// Request: { "teams": [ [set, ...], ... ], "use_stat_points": true }
// Response: { "pastes": [ "text", ... ] }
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
const options = { useStatPoints: !!request.use_stat_points };
const pastes = request.teams.map(team => Teams.export(team, options).trim());
process.stdout.write(JSON.stringify({ pastes }));
