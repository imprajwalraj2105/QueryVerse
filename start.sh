#!/bin/sh
# Starts QueryVerse on macOS or Linux. The first run sets everything up.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -c "import sys; sys.exit(sys.version_info < (3, 10))" || { echo "QueryVerse needs Python 3.10 or newer."; exit 1; }
  echo "Setting up QueryVerse..."
  python3 -m venv .venv
fi
if ! cmp -s requirements.txt .venv/installed.txt; then
  echo "Installing packages. This takes a minute or two the first time..."
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
  cp requirements.txt .venv/installed.txt
fi
exec .venv/bin/python -m app
