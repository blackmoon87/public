"""Tests for Phase C multi-agent & large-repo support (export-json, layer rules, slice locks, deps)."""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CM = os.path.join(HERE, "codemap.py")
PM = os.path.join(HERE, "planmap.py")


class TeamEnv:
    def __init__(self):
        self.d = tempfile.mkdtemp()
        self.db = os.path.join(self.d, "codemap.db")

    def write(self, rel, text):
        p = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def cm(self, *args, db=None, env=None):
        r = subprocess.run([sys.executable, CM, args[0], "--db", db or self.db, *args[1:]], capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    def pm(self, *args, db=None, env=None):
        r = subprocess.run([sys.executable, PM, args[0], "--db", db or self.db, *args[1:]], capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


class TeamSupportTests(unittest.TestCase):
    def setUp(self):
        self.e = TeamEnv()

    def tearDown(self):
        self.e.close()

    def test_export_json_round_trip_is_deterministic_and_skips_reserved_keys(self):
        e = self.e
        e.write("app.py", "def run(x: int) -> int:\n    return x\n")
        e.pm("init", "--tier", "pro", "--goal", "round trip", "--users", "team")
        e.cm("set-state", "--key", "focus", "--value", "core")
        e.cm("add-function", "--name", "run", "--file", "app.py", "--layer", "service", "--module", "core", "--slice", "S1",
             "--inputs", "x:int", "--outputs", "same int", "--returns-type", "int", "--raises", "none",
             "--test-ref", "test_app.py::test_run", "--entry-point")
        e.cm("add-anchor", "--node", "run", "--file", "app.py", "--regex", "return x")
        e.cm("add-external", "--library", "stdlib", "--name", "json_loads", "--inputs", "raw", "--outputs", "parsed")
        e.cm("add-call", "--caller", "run", "--callee", "json_loads", "--context", "parse request payload")
        e.cm("add-layer-rule", "--from-layer", "ui", "--to-layer", "data", "--reason", "ui must call service layer")
        e.cm("add-test-glob", "--glob", "*_check.py", "--reason", "project tests")
        e.cm("add-ignore", "--glob", "scripts/build.sh", "--reason", "build script")

        j1 = os.path.join(e.d, "snap1.json")
        self.assertEqual(e.cm("export-json", "--out", j1)[0], 0)
        with open(j1, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["state"], {"focus": "core", "goal": "round trip", "users": "team"})  # reserved gate/tier excluded
        self.assertNotIn("gate", data["state"])
        self.assertNotIn("tier", data["state"])
        self.assertEqual(len(data["layer_rules"]), 1)
        self.assertEqual(len(data["test_globs"]), 1)

        db2 = os.path.join(e.d, "rebuilt.db")
        self.assertEqual(e.cm("init", db=db2)[0], 0)
        rc, out = e.cm("apply-json", "--file", j1, db=db2)
        self.assertEqual(rc, 0, out)
        j2 = os.path.join(e.d, "snap2.json")
        self.assertEqual(e.cm("export-json", "--out", j2, db=db2)[0], 0)
        with open(j1, encoding="utf-8") as f1, open(j2, encoding="utf-8") as f2:
            self.assertEqual(f1.read(), f2.read())

    def test_layer_rules_block_forbidden_edges_and_reject_bad_rules(self):
        e = self.e
        e.write("app.py", "def render() -> int:\n    return load_row()\n\ndef load_row() -> int:\n    return 1\n")
        e.cm("add-function", "--name", "render", "--file", "app.py", "--layer", "ui", "--entry-point", "--status", "built")
        e.cm("add-function", "--name", "load_row", "--file", "app.py", "--layer", "data", "--status", "built")
        e.cm("add-call", "--caller", "render", "--callee", "load_row", "--context", "fetch row directly")
        self.assertNotEqual(e.cm("add-layer-rule", "--from-layer", "ui", "--to-layer", "ui", "--reason", "same")[0], 0)
        self.assertNotEqual(e.cm("add-layer-rule", "--from-layer", "ui", "--to-layer", "data", "--reason", "todo")[0], 0)
        self.assertEqual(e.cm("add-layer-rule", "--from-layer", "ui", "--to-layer", "data", "--reason", "go through service")[0], 0)
        code, out = e.cm("check", "--root", e.d)
        self.assertEqual(code, 1, out)
        self.assertIn("LAYER VIOLATION", out)
        self.assertIn("go through service", out)
        self.assertIn("forbid ui -> data", e.cm("brief")[1])

    def test_slice_locks_and_actor_attribution(self):
        e = self.e
        e.cm("add-function", "--name", "fn1", "--file", "a.py", "--slice", "S1")
        e.cm("add-function", "--name", "fn2", "--file", "b.py", "--slice", "S2")
        # Unclaimed slice builds freely (solo workflow)
        self.assertEqual(e.cm("mark-built", "--slice", "S2")[0], 0)

        # Claim S1 as alice -> bob and unnamed actor are blocked
        self.assertNotEqual(e.cm("claim-slice", "--slice", "S1")[0], 0)
        self.assertEqual(e.cm("claim-slice", "--slice", "S1", "--actor", "alice", "--reason", "working on S1")[0], 0)
        self.assertNotEqual(e.cm("claim-slice", "--slice", "S1", "--actor", "bob")[0], 0)
        self.assertNotEqual(e.cm("mark-built", "--slice", "S1")[0], 0)
        self.assertNotEqual(e.cm("mark-built", "--slice", "S1", "--actor", "bob")[0], 0)
        self.assertNotEqual(e.cm("mark-built", "--name", "fn1", "--actor", "bob")[0], 0)
        self.assertIn("S1: alice", e.cm("brief")[1])

        # Owner succeeds; bob cannot release without --force
        self.assertEqual(e.cm("mark-built", "--slice", "S1", "--actor", "alice")[0], 0)
        self.assertNotEqual(e.cm("release-slice", "--slice", "S1", "--actor", "bob")[0], 0)
        self.assertNotEqual(e.cm("claim-slice", "--slice", "S1", "--actor", "bob", "--force")[0], 0)
        self.assertEqual(e.cm("claim-slice", "--slice", "S1", "--actor", "bob", "--force", "--reason", "alice handed off")[0], 0)
        self.assertEqual(e.cm("release-slice", "--slice", "S1", "--actor", "bob")[0], 0)
        con = sqlite3.connect(e.db)
        texts = [r[0] for r in con.execute("SELECT text FROM journal")]
        con.close()
        self.assertTrue(any("[alice]" in t for t in texts), texts)
        self.assertTrue(any("[bob]" in t and "handed off" in t for t in texts), texts)

    def test_slice_dependencies_and_cycle_detection(self):
        e = self.e
        e.pm("init", "--tier", "pro", "--goal", "multi slice", "--users", "ops")
        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "safe state")
        e.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "run step")
        e.pm("approve", "--gate", "1", "--quote", "ok", "--actor", "lead")
        e.pm("advance", "--to", "2", "--root", e.d)
        e.pm("set", "--key", "build_decision", "--value", "build")
        e.pm("set", "--key", "stack_choice", "--value", "python")
        e.pm("add", "--id", "D1", "--kind", "decision", "--gate", "2", "--title", "stdlib")
        e.pm("approve", "--gate", "2", "--quote", "ok")
        e.pm("set", "--key", "no_entities", "--value", "stateless")
        e.pm("set", "--key", "no_roles", "--value", "single op")
        for s in ("S1", "S2", "S3"):
            e.pm("add", "--id", s, "--kind", "slice", "--gate", "3", "--title", s)
        e.pm("approve", "--gate", "3", "--quote", "ok")
        e.pm("advance", "--to", "3", "--root", e.d)

        # Self-dep and cycle rejected
        self.assertNotEqual(e.pm("add-dep", "--slice", "S1", "--needs", "S1")[0], 0)
        self.assertEqual(e.pm("add-dep", "--slice", "S2", "--needs", "S1", "--reason", "uses S1 core")[0], 0)
        self.assertEqual(e.pm("add-dep", "--slice", "S3", "--needs", "S2")[0], 0)
        code_cyc, out_cyc = e.pm("add-dep", "--slice", "S1", "--needs", "S3")
        self.assertNotEqual(code_cyc, 0, out_cyc)
        self.assertIn("CIRCULAR", out_cyc)

        # S2 cannot advance to 4 while S1 is below gate 5
        e.write("svc.py", "def f1(x: int) -> int:\n    return x\n\ndef f2(x: int) -> int:\n    return f1(x)\n")
        e.write("test_svc.py", "def test_f1():\n    assert True\n\ndef test_f2():\n    assert True\n")
        e.cm("add-function", "--name", "f1", "--file", "svc.py", "--slice", "S1", "--inputs", "x:int", "--outputs", "int",
             "--returns-type", "int", "--raises", "none", "--test-ref", "test_svc.py::test_f1", "--entry-point")
        e.cm("add-function", "--name", "f2", "--file", "svc.py", "--slice", "S2", "--inputs", "x:int", "--outputs", "int",
             "--returns-type", "int", "--raises", "none", "--test-ref", "test_svc.py::test_f2", "--entry-point")
        e.cm("add-call", "--caller", "f2", "--callee", "f1", "--context", "delegate to S1 helper")
        e.pm("link", "--id", "R1", "--to", "test:test_svc.py::test_f1")
        e.pm("link", "--id", "J1", "--to", "node:f1")

        self.assertEqual(e.pm("advance", "--to", "3.5", "--slice", "S1", "--root", e.d)[0], 0)
        self.assertEqual(e.pm("advance", "--to", "3.5", "--slice", "S2", "--root", e.d)[0], 0)
        code_blk, out_blk = e.pm("advance", "--to", "4", "--slice", "S2", "--root", e.d)
        self.assertEqual(code_blk, 1, out_blk)
        self.assertIn("depends on S1", out_blk)

        # Complete S1 -> S2 unlocks!
        self.assertEqual(e.pm("advance", "--to", "4", "--slice", "S1", "--root", e.d)[0], 0)
        self.assertEqual(e.cm("check", "--root", e.d, "--sync", "--spec-ready")[0], 0)
        self.assertEqual(e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.d)[0], 0)
        self.assertEqual(e.pm("advance", "--to", "4", "--slice", "S2", "--root", e.d)[0], 0)
        self.assertIn("S2->S1", e.pm("status")[1])
        md = os.path.join(e.d, "BRIEF.md")
        self.assertEqual(e.pm("export-md", "--out", md)[0], 0)
        with open(md, encoding="utf-8") as fh:
            self.assertIn("Slice Dependencies", fh.read())


if __name__ == "__main__":
    unittest.main()
