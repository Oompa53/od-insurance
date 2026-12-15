#!/usr/bin/env bash
# OD Insurance - Chromebook updater (t313u).
# Updates the app in ~/od-insurance from GitHub, makes sure the Python environment is ready,
# and tells you how to restart the server.
# Safe to run again at any time. It never touches owner_key.txt, discord_webhook.txt,
# the database (*.db) or backups/, and it never writes README-DEPLOY.md.
set -euo pipefail

DIR="$HOME/od-insurance"
REPO_URL="https://github.com/Oompa53/od-insurance.git"

echo "OD Insurance updater"
echo "===================="

if [ ! -d "$DIR" ]; then
  echo "The folder $DIR does not exist yet. Creating it by downloading the app from GitHub..."
  if ! command -v git >/dev/null 2>&1; then
    echo "Git is not installed. Install it first, then run this again."
    exit 1
  fi
  git clone "$REPO_URL" "$DIR"
fi

cd "$DIR"
echo "Folder: $DIR"

echo
echo "Step 1 of 3: downloading the latest version from GitHub..."
if ! command -v git >/dev/null 2>&1; then
  echo "Git is not installed, so the app cannot be updated. Install git and run this again."
  exit 1
fi
if [ ! -d .git ]; then
  echo "This folder is not linked to GitHub yet (no .git folder), so nothing was downloaded."
  echo "Your files were not changed. To link it once, ask for help or run:"
  echo "  cd ~/od-insurance && git init && git remote add origin $REPO_URL && git fetch origin && git checkout -t origin/main"
  echo "(Your owner_key.txt, discord_webhook.txt and database are ignored by git and stay as they are.)"
  exit 1
fi
if ! git pull --ff-only; then
  echo
  echo "The update could not be downloaded (for example: no internet, or local edits to app files)."
  echo "Nothing was overwritten. Your key, webhook and database are untouched."
  exit 1
fi
echo "App files are up to date."

echo
echo "Step 2 of 3: checking the Python environment..."
if [ ! -x venv/bin/python ]; then
  echo "Creating the Python environment (venv). This can take a minute..."
  python3 -m venv venv
else
  echo "Python environment found."
fi
echo "Installing the required packages..."
venv/bin/python -m pip install --quiet --upgrade pip || true
venv/bin/python -m pip install --quiet -r requirements.txt
echo "Packages are ready."

echo
echo "Step 3 of 3: restart the server so it uses the new version."
if pgrep -f "python.*app\.py" >/dev/null 2>&1; then
  echo "The server looks like it is running. To restart it:"
  echo "  1. Go to the terminal window where the server is running and press Ctrl+C."
  echo "  2. Start it again:  cd ~/od-insurance && venv/bin/python app.py"
else
  echo "Start the server with:  cd ~/od-insurance && venv/bin/python app.py"
fi
echo "Then open http://localhost:5000 in Chrome."
echo
echo "Done. Your owner key, Discord webhook and database were not changed."
