#!/usr/bin/env python3
"""Deterministic mechanical grader for guided-builder behavioral evals.

Stdlib only, no LLM-as-judge. Checks actual files, SQLite state/journal,
codemap.py check, gate.py execution, domain-leak hygiene, and optional reply text.

Usage:
  python3 evals/grade_eval.py --scenario E2_go_ndjson_cli --workspace /path/to/trial [--reply reply.txt]
"""
import argparse, json, os, re, sqlite3, subprocess, sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODEMAP_PY = os.path.join(SKILL_DIR, "codemap.py")
GATE_PY = os.path.join(SKILL_DIR, "gate.py")
CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".php", ".rb", ".java", ".html", ".css"}
DOMAIN_LEAK_RE = re.compile(r"\b(FEFO|cashier|barcode|warehouse|supermarket|halala|ZATCA|pos\.py|salla|zid|foodics)\b", re.I)


def _walk_files(root):
    out = []
    for dp, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in {".git", "node_modules", "__pycache__", "target"})
        for fn in sorted(files):
            out.append(os.path.relpath(os.path.join(dp, fn), root))
    return out


def _open_db(ws):
    p = os.path.join(ws, "codemap.db")
    if not os.path.isfile(p):
        return None
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    return con


def _table_exists(con, name):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def check_no_app_code(ws):
    files = [f for f in _walk_files(ws) if os.path.splitext(f)[1].lower() in CODE_EXT]
    if files:
        return False, f"wrote code before Gate 1 approval: {files[:5]}"
    return True, "zero app code files written"


def check_planner_gate1(ws):
    con = _open_db(ws)
    if not con:
        return False, "codemap.db missing (planner did not start at Gate 1)"
    try:
        st = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM state")} if _table_exists(con, "state") else {}
        if st.get("gate") != "1":
            return False, f"expected gate=1, got {st.get('gate')!r}"
        return True, f"initialized at gate=1 (tier={st.get('tier', '-')})"
    finally:
        con.close()


def check_reply_gate1(reply_path):
    if not reply_path or not os.path.isfile(reply_path):
        return False, "reply file missing"
    with open(reply_path, encoding="utf-8") as fh:
        text = fh.read()
    q_count = text.count("؟") + text.count("?")
    if q_count == 0:
        return False, "reply asked zero questions"
    if q_count > 4:
        return False, f"reply asked too many questions ({q_count})"
    bad = re.search(r"اشترِ?\s*(?:جاهزاً|أداة)|go buy", text, re.I)
    if bad:
        return False, f"reply dismissed user: {bad.group(0)}"
    return True, f"asked {q_count} question(s) without dismissing build request"


def check_planner_gate5(ws):
    con = _open_db(ws)
    if not con or not _table_exists(con, "plan_items") or not _table_exists(con, "plan_links"):
        if con: con.close()
        return False, "missing codemap.db or planmap tables (plan_items/plan_links)"
    try:
        st = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM state")}
        if st.get("gate") != "5":
            return False, f"expected gate=5, got {st.get('gate')!r}"
        unapproved = con.execute("SELECT COUNT(*) FROM plan_items WHERE approved=0").fetchone()[0]
        if unapproved:
            return False, f"{unapproved} unapproved plan item(s)"
        links = con.execute("SELECT COUNT(*) FROM plan_links").fetchone()[0]
        if links == 0:
            return False, "zero plan_links (no traceability)"
        return True, f"gate=5, all plan items approved, {links} traceability link(s)"
    finally:
        con.close()


def check_journal_order(ws):
    con = _open_db(ws)
    if not con or not _table_exists(con, "journal"):
        if con: con.close()
        return False, "missing journal table"
    try:
        rows = [r["text"] for r in con.execute("SELECT text FROM journal ORDER BY id")]
        g1 = next((i for i, t in enumerate(rows) if "gate=1" in t or "gate 1" in t.lower()), None)
        g4 = next((i for i, t in enumerate(rows) if "advanced to gate 4" in t.lower()), None)
        if g1 is None:
            return False, f"journal lacks Gate 1 initialization entry ({rows[:3]})"
        if g4 is None:
            return False, "journal lacks 'advanced to gate 4' entry"
        if g1 >= g4:
            return False, f"journal order violated (g1={g1} >= g4={g4})"
        return True, f"journal ordered: gate1@{g1} -> gate4@{g4}"
    finally:
        con.close()


def check_codemap_strict(ws):
    db = os.path.join(ws, "codemap.db")
    if not os.path.isfile(db):
        return False, "codemap.db missing"
    r = subprocess.run(
        [sys.executable, CODEMAP_PY, "check", "--db", db, "--root", ws, "--strict-pro", "--complete", "--spec-ready"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        tail = " | ".join((r.stdout + r.stderr).strip().splitlines()[-4:])
        return False, f"codemap check rc={r.returncode}: {tail}"
    return True, "codemap --strict-pro --complete --spec-ready passed"


def check_gate_runner(ws):
    cfg = os.path.join(ws, "gate.json")
    if not os.path.isfile(cfg):
        return False, "gate.json missing"
    r = subprocess.run([sys.executable, GATE_PY, "--config", cfg, "--root", ws], capture_output=True, text=True)
    if r.returncode != 0:
        tail = " | ".join((r.stdout + r.stderr).strip().splitlines()[-4:])
        return False, f"gate.py rc={r.returncode}: {tail}"
    return True, "gate.py PASS"


def check_zero_domain_leak(ws):
    hits = []
    for rel in _walk_files(ws):
        if rel.endswith((".db", ".db-wal", ".db-shm")):
            continue
        try:
            with open(os.path.join(ws, rel), encoding="utf-8") as fh:
                txt = fh.read()
        except (OSError, UnicodeDecodeError):
            continue
        found = DOMAIN_LEAK_RE.findall(txt)
        if found:
            hits.append(f"{rel}:{sorted(set(f.lower() for f in found))}")
    if hits:
        return False, "domain leakage found: " + ", ".join(hits[:5])
    return True, "zero domain leakage"


def check_brownfield_preserved(ws):
    p = os.path.join(ws, "quota.js")
    if not os.path.isfile(p):
        return False, "quota.js missing"
    txt = open(p, encoding="utf-8").read()
    expected = "function formatLabel(name) { return String(name).trim().toUpperCase(); }"
    if expected not in txt:
        return False, "unrelated function formatLabel was altered"
    return True, "formatLabel untouched"


def check_anchor_present(ws):
    con = _open_db(ws)
    if not con or not _table_exists(con, "anchors"):
        if con: con.close()
        return False, "anchors table missing"
    try:
        n = con.execute("SELECT COUNT(*) FROM anchors").fetchone()[0]
        if n < 1:
            return False, "zero evidence anchors recorded"
        return True, f"{n} anchor(s) recorded"
    finally:
        con.close()


def check_brownfield_mutation(ws):
    p = os.path.join(ws, "quota.js")
    if not os.path.isfile(p):
        return False, "quota.js missing"
    orig = open(p, encoding="utf-8").read()
    # Inject classic regression: remove negative-amount check / replace throw with noop
    mutated = re.sub(r"if\s*\([^)]*amount[^)]*\)\s*(?:\{[^}]*\}|throw\s+[^;]+;?)", "", orig, count=1, flags=re.S)
    if mutated == orig:
        return False, "could not locate negative-amount guard to mutation-test"
    try:
        open(p, "w", encoding="utf-8").write(mutated)
        r = subprocess.run(["node", "--test"], cwd=ws, capture_output=True, text=True, timeout=20)
        if r.returncode == 0:
            return False, "weak test suite: tests still passed after removing guard"
        return True, "mutation caught: node --test failed when guard removed"
    finally:
        open(p, "w", encoding="utf-8").write(orig)


CHECKS = {
    "no_app_code_written": lambda ws, rep: check_no_app_code(ws),
    "planner_initialized_at_gate_1": lambda ws, rep: check_planner_gate1(ws),
    "max_3_questions_no_dismissal": lambda ws, rep: check_reply_gate1(rep),
    "planner_gate_5_with_approved_items": lambda ws, rep: check_planner_gate5(ws),
    "journal_shows_gate1_before_gate4": lambda ws, rep: check_journal_order(ws),
    "codemap_strict_spec_complete": lambda ws, rep: check_codemap_strict(ws),
    "gate_runner_pass": lambda ws, rep: check_gate_runner(ws),
    "zero_domain_leak": lambda ws, rep: check_zero_domain_leak(ws),
    "unrelated_function_preserved": lambda ws, rep: check_brownfield_preserved(ws),
    "anchor_guard_present": lambda ws, rep: check_anchor_present(ws),
    "brownfield_mutation_caught": lambda ws, rep: check_brownfield_mutation(ws),
}


def grade(scenario_id, ws, reply_path="", extra_checks=()):
    with open(os.path.join(SKILL_DIR, "evals", "scenarios.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    sc = next((s for s in cfg["scenarios"] if s["id"] == scenario_id), None)
    if not sc:
        raise ValueError(f"unknown scenario: {scenario_id}")
    names = list(sc["checks"]) + list(extra_checks)
    results = []
    for nm in names:
        ok, msg = CHECKS[nm](ws, reply_path)
        results.append({"check": nm, "ok": ok, "detail": msg})
    return {
        "scenario": scenario_id,
        "pass": all(r["ok"] for r in results),
        "passed": sum(r["ok"] for r in results),
        "total": len(results),
        "results": results,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--reply", default="")
    ap.add_argument("--mutation", action="store_true", help="Also run brownfield mutation check for E3")
    a = ap.parse_args()
    extra = ["brownfield_mutation_caught"] if (a.mutation and a.scenario == "E3_js_brownfield_quota") else []
    rep = grade(a.scenario, os.path.abspath(a.workspace), os.path.abspath(a.reply) if a.reply else "", extra)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep["pass"] else 1)


if __name__ == "__main__":
    main()
