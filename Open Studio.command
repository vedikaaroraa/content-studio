#!/bin/bash
# Double-click to open the Content Studio dashboard.
cd "$(dirname "$0")"
if curl -s -o /dev/null http://127.0.0.1:4777/api/state; then
  open http://127.0.0.1:4777/
  exit 0
fi
exec .venv/bin/python dashboard/server.py
