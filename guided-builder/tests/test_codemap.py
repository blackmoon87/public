"""Language- and domain-neutral tests for codemap.py (stdlib unittest).

Nothing here is about a kind of application. Source files are tiny snippets in several unrelated
languages/formats to prove the plan, coverage and evidence mechanics do not depend on any of them.
Run: python3 -m unittest discover -s tests -v
"""
import os, shutil, subprocess, sys, tempfile, unittest

CM = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "codemap.py")

class Env:
    def __init__(self):
        self.d = tempfile.mkdtemp(); self.src = os.path.join(self.d, "src"); os.makedirs(self.src); self.db = os.path.join(self.d, "m.db")
        self.run("init")
    def write(self, rel, text):
        p = os.path.join(self.src, rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh: fh.write(text)
    def run(self, *args):
        r = subprocess.run([sys.executable, CM, args[0], "--db", self.db, *args[1:]], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr
    def check(self, *extra): return self.run("check", "--root", self.src, *extra)
    def close(self): shutil.rmtree(self.d, ignore_errors=True)

JS_RULE = r"\bfunction\s+(?P<name>[A-Za-z_$][\w$]*)\s*\((?P<args>[^)]*)\)"

class PlanFirst(unittest.TestCase):
    def setUp(self): self.e = Env()
    def tearDown(self): self.e.close()

    def test_planned_work_is_allowed_before_code_exists(self):
        e = self.e; e.write("a.py", "def existing():\n    return 1\n")
        e.run("add-function", "--name", "existing", "--file", "a.py", "--entry-point", "--status", "built")
        e.run("add-function", "--name", "later_thing", "--file", "a.py", "--inputs", "x:int", "--outputs", "int", "--slice", "s1")
        code, out = e.check()
        self.assertEqual(code, 0, out); self.assertIn("planned, not built yet", out); self.assertIn("later_thing", out)

    def test_complete_fails_until_the_slice_is_built(self):
        e = self.e; e.write("a.py", "def one():\n    return 1\n")
        e.run("add-function", "--name", "one", "--file", "a.py", "--entry-point", "--slice", "s1")
        e.run("add-function", "--name", "two", "--file", "a.py", "--entry-point", "--slice", "s2")
        self.assertEqual(e.check("--complete", "--slice", "s1", "--sync")[0], 0)      # s1 exists in code, sync marks it built
        code, out = e.check("--complete", "--slice", "s2"); self.assertEqual(code, 1); self.assertIn("NOT BUILT: two", out)
        e.write("a.py", "def one():\n    return 1\ndef two():\n    return 2\n")
        self.assertEqual(e.check("--complete", "--sync")[0], 0)

    def test_a_built_node_that_vanishes_from_code_is_an_error(self):
        e = self.e; e.write("a.py", "def keep():\n    return 1\n")
        e.run("add-function", "--name", "keep", "--file", "a.py", "--entry-point", "--status", "built")
        e.run("add-function", "--name", "gone", "--file", "a.py", "--entry-point", "--status", "built")
        code, out = e.check(); self.assertEqual(code, 1); self.assertIn("IN MAP, NOT IN CODE: gone", out)

    def test_planning_never_downgrades_built(self):
        e = self.e; e.write("a.py", "def f():\n    return 1\n")
        e.run("add-function", "--name", "f", "--file", "a.py", "--entry-point", "--status", "built")
        e.run("add-function", "--name", "f", "--file", "a.py", "--entry-point")          # re-plan: must stay built
        self.assertIn("built", e.run("who-calls", "f")[1].splitlines()[0])

class FailClosed(unittest.TestCase):
    def setUp(self): self.e = Env()
    def tearDown(self): self.e.close()

    def test_unknown_language_is_uncovered_not_green(self):
        e = self.e; e.write("x.js", "function a() {}\n")
        code, out = e.check(); self.assertEqual(code, 2); self.assertIn("UNCOVERED SOURCE: x.js", out)

    def test_wrong_root_is_not_green(self):
        code, out = self.e.run("check", "--root", os.path.join(self.e.d, "typo")); self.assertEqual(code, 2); self.assertIn("not a directory", out)

    def test_empty_tree_is_not_green(self):
        code, out = self.e.check(); self.assertEqual(code, 2); self.assertIn("NOTHING VERIFIED", out)

    def test_rule_covers_any_language_and_finds_unplanned_code(self):
        e = self.e; e.write("x.js", "function planned_one(a, b) {}\nfunction surprise() {}\n")
        e.run("add-rule", "--kind", "function", "--glob", "*.js", "--regex", JS_RULE)
        e.run("add-function", "--name", "planned_one", "--file", "x.js", "--entry-point", "--status", "built")
        code, out = e.check(); self.assertEqual(code, 1); self.assertIn("IN CODE, NOT IN MAP: surprise() in x.js", out)
        self.assertIn("call/argument checks skipped", out)           # honest about what is not verified

    def test_explicit_ignore_is_recorded_not_silent(self):
        e = self.e; e.write("run.sh", "echo hi\n"); e.write("a.py", "def f():\n    return 1\n")
        e.run("add-function", "--name", "f", "--file", "a.py", "--entry-point", "--status", "built")
        self.assertEqual(e.check()[0], 2)
        e.run("add-ignore", "--glob", "run.sh", "--reason", "wrapper script, no functions")
        code, out = e.check(); self.assertEqual(code, 0, out); self.assertIn("1 ignored", out)
        self.assertIn("wrapper script", e.run("brief")[1])

    def test_unparseable_source_is_not_green(self):
        e = self.e; e.write("bad.py", "def (:\n")
        code, out = e.check(); self.assertEqual(code, 2); self.assertIn("UNREADABLE SOURCE: bad.py", out)

class Evidence(unittest.TestCase):
    def setUp(self):
        self.e = Env(); e = self.e
        e.write("routes.php", "<?php\n$routes['/thing/make'] = 'make_thing';\n$routes['/thing/drop'] = 'drop_thing';\n")
        e.write("guard.go", "func dropThing(u User) {\n  if u.Role != \"admin\" { return }\n  remove()\n}\n")
        e.write("schema.sql", "CREATE TABLE IF NOT EXISTS things (id INT);\n")
        e.run("add-rule", "--kind", "function", "--glob", "*.go", "--regex", r"func\s+(?P<name>\w+)\s*\(")
        e.run("add-ignore", "--glob", "routes.php", "--reason", "route table only (no functions); bindings proven by evidence anchors")
        e.run("add-rule", "--kind", "table", "--glob", "*.sql", "--regex", r"CREATE TABLE (?:IF NOT EXISTS )?(?P<name>\w+)")
        e.run("add-function", "--name", "dropThing", "--file", "guard.go", "--status", "built")
        e.run("add-node", "--name", "things", "--kind", "table", "--file", "schema.sql", "--status", "built")
        e.run("add-node", "--name", "DROP /thing", "--kind", "route", "--file", "routes.php", "--handler", "dropThing", "--auth-role", "admin",
              "--outputs", "confirmation", "--status", "built")
        e.run("add-anchor", "--node", "DROP /thing", "--file", "routes.php", "--regex", r"\['/thing/drop'\]\s*=\s*'drop_thing'")
        e.run("add-anchor", "--node", "DROP /thing", "--file", "guard.go", "--regex", r'u\.Role != "admin"')
    def tearDown(self): self.e.close()

    def test_baseline_is_green_in_three_unrelated_formats(self):
        code, out = self.e.check("--strict-pro"); self.assertEqual(code, 0, out)

    def test_entry_is_linked_to_its_handler(self):
        out = self.e.run("who-calls", "DROP /thing")[1]; self.assertIn("evidence", out)
        self.assertIn("dropThing", self.e.run("chain", "DROP /thing")[1])

    def test_swapping_the_handler_is_caught(self):
        self.e.write("routes.php", "<?php\n$routes['/thing/drop'] = 'make_thing';\n")
        code, out = self.e.check(); self.assertEqual(code, 1); self.assertIn("EVIDENCE LOST: DROP /thing", out)

    def test_deleting_the_access_check_is_caught(self):
        self.e.write("guard.go", "func dropThing(u User) {\n  remove()\n}\n")
        code, out = self.e.check(); self.assertEqual(code, 1); self.assertIn("EVIDENCE LOST", out)

    def test_an_unplanned_table_is_caught(self):
        self.e.write("schema.sql", "CREATE TABLE IF NOT EXISTS things (id INT);\nCREATE TABLE extra (id INT);\n")
        code, out = self.e.check(); self.assertEqual(code, 1); self.assertIn("IN CODE, NOT IN MAP: table extra", out)

    def test_contract_claim_without_evidence_fails_strict_pro(self):
        self.e.run("add-node", "--name", "other", "--kind", "route", "--auth-role", "admin", "--outputs", "x", "--status", "built", "--handler", "dropThing")
        code, out = self.e.check("--strict-pro"); self.assertEqual(code, 1); self.assertIn("no evidence anchor", out)

    def test_entry_without_handler_fails_strict_pro(self):
        self.e.run("add-node", "--name", "lonely", "--kind", "entry", "--auth-role", "public", "--outputs", "x", "--status", "built")
        code, out = self.e.check("--strict-pro"); self.assertEqual(code, 1); self.assertIn("has no handler", out)

class Continuity(unittest.TestCase):
    def setUp(self): self.e = Env()
    def tearDown(self): self.e.close()

    def test_brief_and_export_carry_the_plan_across_sessions(self):
        e = self.e
        e.run("add-function", "--name", "step_a", "--file", "a.py", "--slice", "s1", "--outputs", "result")
        e.run("set-state", "--key", "focus", "--value", "slice s1"); e.run("set-state", "--key", "next", "--value", "build step_a")
        e.run("log", "--text", "chose a single-file layout")
        out = e.run("brief")[1]
        for needle in ("focus: slice s1", "next: build step_a", "step_a", "slice s1: 0/1 built", "chose a single-file layout"): self.assertIn(needle, out)
        md = os.path.join(e.d, "MAP.md"); e.run("export-md", "--out", md); text = open(md, encoding="utf-8").read()
        self.assertIn("generated", text); self.assertIn("step_a", text); self.assertIn("build step_a", text)

    def test_helpers_are_hidden_from_chains_by_default(self):
        e = self.e
        for n, h in (("top", False), ("middle", False), ("plumbing", True)):
            e.run("add-function", "--name", n, "--file", "a.py", *(["--helper"] if h else []))
        e.run("add-call", "--caller", "top", "--callee", "middle", "--context", "uses it", "--result-goes", "out")
        e.run("add-call", "--caller", "middle", "--callee", "plumbing", "--context", "uses it", "--result-goes", "out")
        self.assertNotIn("plumbing", e.run("chain", "top")[1]); self.assertIn("plumbing", e.run("chain", "top", "--all")[1])

    def test_old_v2_maps_open_unchanged(self):
        import sqlite3
        c = sqlite3.connect(self.e.db); c.executescript("DROP TABLE nodes; CREATE TABLE nodes(id INTEGER PRIMARY KEY, name TEXT NOT NULL, qname TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,"
            "layer TEXT DEFAULT 'backend', file_id INTEGER, class_name TEXT DEFAULT '', library TEXT DEFAULT '', inputs TEXT DEFAULT '', outputs TEXT DEFAULT '', notes TEXT DEFAULT '',"
            "entry_point INTEGER DEFAULT 0, auth_role TEXT DEFAULT '', tx_boundary TEXT DEFAULT '', test_ref TEXT DEFAULT '');"
            "INSERT INTO nodes(name,qname,kind) VALUES('old','old','function');"); c.commit(); c.close()
        self.assertIn("built", self.e.run("who-calls", "old")[1].splitlines()[0])

if __name__ == "__main__":
    unittest.main()
