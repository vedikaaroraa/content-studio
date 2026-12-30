#!/bin/bash
# One-time setup: makes a private Python environment with everything the tools need.
set -e
cd "$(dirname "$0")"
chmod +x "Open Studio.command" setup.sh 2>/dev/null || true
python3 -m venv .venv
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt
mkdir -p footage/inbox edits carousels models
echo "Done. Open the dashboard: double-click 'Open Studio.command' (or run .venv/bin/python dashboard/server.py)."
echo "The Whisper captions model (~460 MB) downloads into models/ the first time you edit a reel."
