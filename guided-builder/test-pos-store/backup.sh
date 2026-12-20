#!/bin/sh
# Consistent SQLite backup (safe while running). Usage: ./backup.sh [dir]
cd "$(dirname "$0")" || exit 1
DIR="${1:-backups}"; mkdir -p "$DIR"
python3 - "$DIR" <<'PY'
import sqlite3, sys, datetime, os
dst = os.path.join(sys.argv[1], "pos-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + ".db")
src = sqlite3.connect("pos.db"); out = sqlite3.connect(dst)
with out: src.backup(out)
print("backup:", dst)
PY
