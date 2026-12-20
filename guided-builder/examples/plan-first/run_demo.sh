#!/bin/bash
# Demonstrates a genuine plan-first sequence:
#   1. Load plan.json into codemap.db and pass --spec-ready --plan-only on an EMPTY dir
#   2. Sync built code and pass gate.py (codemap --strict-pro --complete --spec-ready + unittest)
set -e
cd "$(dirname "$0")"
EMPTY=$(mktemp -d)
trap 'rm -rf "$EMPTY" codemap.db codemap.db-wal codemap.db-shm' EXIT

echo "=== Gate 3.5: verify plan BEFORE code exists ==="
python3 ../../codemap.py init --db codemap.db
python3 ../../codemap.py apply-json --db codemap.db --file plan.json
python3 ../../codemap.py check --db codemap.db --root "$EMPTY" --spec-ready --plan-only

echo "=== Gate 4: sync built slice ==="
python3 ../../codemap.py mark-built --db codemap.db --name cli_summarize
python3 ../../codemap.py check --db codemap.db --root . --sync --complete --slice s1 --spec-ready

echo "=== Gate 5: single-command gate runner ==="
python3 ../../gate.py --config gate.json --root .
