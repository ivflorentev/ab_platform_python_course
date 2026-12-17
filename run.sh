#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export AB_LAB_DB="$PWD/ab_lab.db"
exec .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000
