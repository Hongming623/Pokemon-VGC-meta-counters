#!/usr/bin/env node
'use strict';
// Legality and name checks for the Reg M-D pipeline, using the local
// Pokemon Showdown simulator (its Champions mod and format validator).
//
// Reads one JSON request on stdin and writes one JSON response on stdout.
// Usage: node validate_sets.js <simulator-folder>
//
// Request:  { "format": "[Gen 9 Champions] VGC 2026 Reg M-D",
//             "species": ["Rillaboom", ...],                      // resolve names
//             "moves": [{"species": "Rillaboom", "move": "Fake Out"}],
//             "abilities": [{"species": "Rillaboom", "ability": "Grassy Surge"}],
//             "items": ["Assault Vest", ...],
//             "builds": [{"species": "Rillaboom", "item": "...", "ability": "...", "moves": [...]}],
//             "headings": [{"species": "Floette-Eternal", "text": "Floettite Flower Veil"}] }
// Response: { "species": {name: {...}}, "moves": [...], "abilities": [...],
//             "items": {name: {...}}, "builds": [...], "headings": [...] }
//
// Nothing here guesses: an unknown name is reported as not found.

const fs = require('fs');
const path = require('path');

const simRoot = path.resolve(process.argv[2] || '');
const dist = path.join(simRoot, 'dist', 'sim', 'index.js');
if (!fs.existsSync(dist)) {
  process.stderr.write(`Simulator build not found at ${dist}. Run setup.sh first.\n`);
  process.exit(2);
}
const { Dex, TeamValidator, toID } = require(dist);

const request = JSON.parse(fs.readFileSync(0, 'utf8'));
const formatObj = Dex.formats.get(request.format);
if (!formatObj.exists) {
  process.stderr.write(`Unknown Showdown format: ${request.format}\n`);
  process.exit(3);
}
// The format decides the mod (Champions formats use 'champions', Gen 9 uses 'gen9', ...).
const dex = Dex.forFormat(formatObj);
const validator = TeamValidator.get(request.format);
const LEVEL = request.level || 50;
const ALL31 = { hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31 };

function speciesInfo(name) {
  const s = dex.species.get(name);
  if (!s.exists) return { requested: name, found: false };
  const isMega = !!s.isMega;
  return {
    requested: name,
    found: true,
    showdown_name: s.name,
    national_dex: s.num,
    base_species: s.baseSpecies,
    form: s.forme || null,
    is_mega: isMega,
    mega_stone: isMega ? s.requiredItem || null : null,
    // A mega form is set on its base species in teams (e.g. Floette-Eternal + Floettite).
    team_species: isMega ? s.battleOnly || s.baseSpecies : s.name,
    // Pikalytics spells some names differently from Showdown; record the mapping.
    aliased: toID(s.name) !== toID(name),
    abilities: Object.values(s.abilities),
  };
}

function problemsFor(set) {
  try {
    return validator.validateSet(set, {}) || [];
  } catch (err) {
    return [`validator error: ${err.message}`];
  }
}

function fullSet(species, item, ability, moves) {
  return {
    name: '',
    species,
    item: item || '',
    ability,
    moves,
    nature: 'Serious',
    gender: '',
    level: LEVEL,
    evs: { hp: 0, atk: 0, def: 0, spa: 0, spd: 0, spe: 0 },
    ivs: ALL31,
  };
}

// Mega forms are held by their base species, so validate sets under that name.
function teamSpeciesFor(name) {
  const info = speciesInfo(name);
  return info.found ? info.team_species : name;
}

function itemInfo(name) {
  const it = dex.items.get(name);
  if (!it.exists) return { requested: name, found: false };
  return {
    requested: name,
    found: true,
    showdown_name: it.name,
    mega_species: it.megaStone ? Object.values(it.megaStone) : null,
  };
}

function checkMove({ species, move }) {
  const info = speciesInfo(species);
  const team = info.found ? info.team_species : species;
  const mv = dex.moves.get(move);
  if (!mv.exists) return { species, move, found: false, legal: false, reason: 'move not found' };
  const item = info.found && info.is_mega ? info.mega_stone : '';
  const ability = info.found && info.abilities.length ? info.abilities[0] : '';
  const msgs = problemsFor(fullSet(team, item, ability, [mv.name]));
  const bad = msgs.filter(m => /can't learn/i.test(m));
  return { requested: move, species, move: mv.name, found: true, legal: bad.length === 0, reason: bad[0] || null };
}

// Mega forms that a team species can become (e.g. Floette-Eternal -> Floette-Mega).
function megaFormsFor(teamName) {
  const out = [];
  for (const s of dex.species.all()) {
    if (s.isMega && (s.battleOnly === teamName || s.baseSpecies === teamName)) out.push(s);
  }
  return out;
}

// An ability is legal for a team species if the base form has it, or if a Mega form the
// species can become has it (Pikalytics lists Mega abilities under the base Pokemon).
function checkAbility({ species, ability }) {
  const info = speciesInfo(species);
  const team = info.found ? info.team_species : species;
  const ab = dex.abilities.get(ability);
  if (!ab.exists) return { requested: ability, species, ability, found: false, legal: false, reason: 'ability not found' };
  const item = info.found && info.is_mega ? info.mega_stone : '';
  const msgs = problemsFor(fullSet(team, item, ab.name, []));
  const bad = msgs.filter(m => /can't have/i.test(m));
  if (bad.length === 0) return { requested: ability, species, ability: ab.name, found: true, legal: true, via: 'team form', reason: null };
  const mega = megaFormsFor(team).find(m => Object.values(m.abilities).some(a => toID(a) === toID(ab.name)));
  if (mega) {
    return { requested: ability, species, ability: ab.name, found: true, legal: true, via: mega.name, reason: null };
  }
  return { requested: ability, species, ability: ab.name, found: true, legal: false, via: null, reason: bad[0] };
}

// Pikalytics does not publish Stat Point spreads for builds, so the
// "exactly 0 Stat Points" complaint is not a legality problem here and is skipped.
function checkBuild(b) {
  const team = teamSpeciesFor(b.species);
  const msgs = problemsFor(fullSet(team, b.item, b.ability, b.moves))
    .filter(m => !/Stat Points/i.test(m));
  return { species: b.species, item: b.item, ability: b.ability, moves: b.moves, legal: msgs.length === 0, problems: msgs };
}

// Split "Assault Vest Grassy Surge" into an item and an ability that the species can have.
function splitHeading({ species, text }) {
  const words = text.trim().split(/\s+/);
  const candidates = [];
  for (let k = 1; k < words.length; k++) {
    const itemName = words.slice(0, k).join(' ');
    const abilityName = words.slice(k).join(' ');
    const it = dex.items.get(itemName);
    if (!it.exists) continue;
    // Sets are checked under the team (base) species, even when the item is a mega stone.
    const info = speciesInfo(species);
    if (!info.found) continue;
    const ab = dex.abilities.get(abilityName);
    if (!ab.exists) continue;
    const legalAbilities = info.abilities.map(toID);
    // A Mega stone may come with the Mega form's ability, which is how Pikalytics lists it.
    const megaAbilities = it.megaStone
      ? megaFormsFor(info.team_species).flatMap(m => Object.values(m.abilities).map(toID))
      : [];
    if (!legalAbilities.includes(toID(ab.name)) && !megaAbilities.includes(toID(ab.name))) continue;
    candidates.push({ item: it.name, ability: ab.name });
  }
  return { species, text, candidates };
}

const out = {};
if (request.species) {
  out.species = {};
  for (const n of request.species) out.species[n] = speciesInfo(n);
}
if (request.items) {
  out.items = {};
  for (const n of request.items) out.items[n] = itemInfo(n);
}
if (request.natures) {
  out.natures = {};
  for (const n of request.natures) {
    const nat = dex.natures.get(n);
    out.natures[n] = nat.exists ? { requested: n, found: true, showdown_name: nat.name } : { requested: n, found: false };
  }
}
if (request.moves) out.moves = request.moves.map(checkMove);
if (request.abilities) out.abilities = request.abilities.map(checkAbility);
if (request.builds) out.builds = request.builds.map(checkBuild);
if (request.headings) out.headings = request.headings.map(splitHeading);
// Whole-team legality (Item Clause, Species Clause, team size, ...). Each entry is the
// list of problems, or null when the team is legal.
if (request.teams) {
  out.teams = request.teams.map(team => {
    try {
      // The format wants six Pokemon on the team sheet. Battles here bring four, which
      // the format allows (Picked Team Size 4), so that one message is not a problem.
      const problems = (validator.validateTeam(team) || []).filter(m => !/You must bring at least/.test(m));
      return problems.length ? problems : null;
    } catch (err) {
      return [`validator error: ${err.message}`];
    }
  });
}

process.stdout.write(JSON.stringify(out));
