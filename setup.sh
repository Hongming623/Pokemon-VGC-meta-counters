#!/usr/bin/env bash
# Prepares the Pokemon Showdown simulator so battles can run.
# Usage: bash setup.sh [path-to-pokemon-showdown-folder]
#   With no path, uses $SHOWDOWN_DIR, or the folder "simulator" inside this project.
#   If that folder does not exist yet, it is downloaded there with git.
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")" && pwd)"
ROOT="${1:-${SHOWDOWN_DIR:-$PROJECT/simulator}}"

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

if [ ! -d "$ROOT" ]; then
  if ! command -v git >/dev/null 2>&1; then
    echo "The simulator folder $ROOT does not exist and git is not installed."
    echo "Download Pokemon Showdown from https://github.com/smogon/pokemon-showdown (Code > Download ZIP),"
    echo "unzip it, and run: bash setup.sh /path/to/that/folder"
    exit 1
  fi
  echo "Downloading Pokemon Showdown into $ROOT ..."
  git clone --depth 1 https://github.com/smogon/pokemon-showdown.git "$ROOT"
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
