#!/usr/bin/env bash
# Prepares the Pokemon Showdown simulator so battles can run.
# Usage: ./setup.sh [path-to-pokemon-showdown-folder]
set -euo pipefail

ROOT="${1:-/Users/hongmingweiming/Downloads/pokemon-showdown-master}"

if ! command -v node >/dev/null 2>&1; then
  echo "Node.js is not installed. Install Node 22+ (recommended 24) from https://nodejs.org or run: brew install node"
  exit 1
fi

MAJOR=$(node -p 'process.versions.node.split(".")[0]')
if [ "$MAJOR" -lt 22 ]; then
  echo "Found Node $(node -v). Node 22 or later is required."
  exit 1
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "npm not found. It normally ships with Node; reinstall Node."
  exit 1
fi

cd "$ROOT"
echo "Installing dependencies in $ROOT ..."
npm install

echo "Compiling TypeScript (node build) ..."
node build

echo
echo "Done. Test it with:"
echo "  node \"$ROOT/pokemon-showdown\" simulate-battle   (reads battle input on stdin)"
echo "  node run-battle.js \"$ROOT\"                      (runs a bot-vs-bot battle)"
