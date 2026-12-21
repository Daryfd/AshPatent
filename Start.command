#!/bin/bash
set -e
cd "$(dirname "$0")"
if ! .venv/bin/python -c 'import openpyxl' 2>/dev/null; then
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python app.py
