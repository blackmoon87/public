"""Tests for planmap.py (Gate 1 -> 5 planner tracking & traceability inside shared codemap.db)."""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PM = os.path.join(HERE, "planmap.py")
CM = os.path.join(HERE, "codemap.py")


class Env:
    def __init__(self):
        self.d = tempfile.mkdtemp()
        self.src = os.path.join(self.d, "src")
        os.makedirs(self.src)
        self.db = os.path.join(self.d, "codemap.db")

    def write(self, rel, text):
        p = os.path.join(self.src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def pm(self, *args):
        r = subprocess.run([sys.executable, PM, args[0], "--db", self.db, *args[1:]], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def cm(self, *args):
        r = subprocess.run([sys.executable, CM, args[0], "--db", self.db, *args[1:]], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


VALID_ENTITY = json.dumps({
    "create": "owner via /records/new",
    "list": "owner via /records",
    "edit": "owner updates title",
    "archive": "soft archive with reason",
    "visible": "/records list immediately",
})


class PlanMapTests(unittest.TestCase):
    def setUp(self):
        self.e = Env()

    def tearDown(self):
        self.e.close()

    def _reach_gate_3_5(self, e):
        self.assertEqual(e.pm("init", "--tier", "pro", "--goal", "track generic items", "--users", "owner", "--lang-dir", "ar-rtl")[0], 0)
        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "never lose a record")
        e.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "create and read back an item")
        e.pm("approve", "--gate", "1", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "2", "--root", e.src)[0], 0)

        e.pm("set", "--key", "build_decision", "--value", "build custom")
        e.pm("set", "--key", "stack_choice", "--value", "stdlib python + sqlite")
        e.pm("add", "--id", "D1", "--kind", "decision", "--gate", "2", "--title", "use single SQLite file")
        e.pm("approve", "--gate", "2", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "3", "--root", e.src)[0], 0)

        e.pm("add", "--id", "E1", "--kind", "entity", "--gate", "3", "--title", "Record", "--detail", VALID_ENTITY)
        e.pm("add", "--id", "ROLE1", "--kind", "role", "--gate", "3", "--title", "owner")
        e.pm("add", "--id", "S1", "--kind", "slice", "--gate", "3", "--title", "core CRUD")
        e.pm("approve", "--gate", "3", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "3.5", "--root", e.src)[0], 0)

    def test_full_gate_1_to_5_traceability_and_export(self):
        e = self.e
        self._reach_gate_3_5(e)

        # Cannot enter Gate 4 before codemap nodes + traceability links exist
        code, out = e.pm("advance", "--to", "4", "--root", e.src)
        self.assertEqual(code, 1, out)
        self.assertIn("no planned nodes", out)

        # Plan node in shared codemap.db and link R1/J1/E1
        e.cm(
            "add-function", "--name", "save_item", "--file", "svc.py", "--slice", "S1",
            "--inputs", "title:str", "--outputs", "saved item id", "--returns-type", "int",
            "--raises", "ValueError", "--test-ref", "test_svc.py::test_save_item", "--entry-point",
        )
        # Missing links must still block Gate 4
        code, out = e.pm("advance", "--to", "4", "--root", e.src)
        self.assertEqual(code, 1, out)
        self.assertIn("rule R1", out)
        self.assertIn("journey J1", out)
        self.assertIn("entity E1", out)

        e.pm("link", "--id", "R1", "--to", "test:test_svc.py::test_save_item")
        e.pm("link", "--id", "J1", "--to", "node:save_item")
        e.pm("link", "--id", "E1", "--to", "node:save_item")
        code, out = e.pm("advance", "--to", "4", "--root", e.src)
        self.assertEqual(code, 0, out)

        # Cannot enter Gate 5 while node is still planned or test file missing
        code, out = e.pm("advance", "--to", "5", "--root", e.src)
        self.assertEqual(code, 1, out)
        self.assertIn("still planned", out)
        self.assertIn("test_svc.py", out)

        # Build code + test, sync, advance to Gate 5
        e.write("svc.py", "def save_item(title: str) -> int:\n    return 1\n")
        e.write("test_svc.py", "def test_save_item():\n    assert True\n")
        self.assertEqual(e.cm("check", "--root", e.src, "--sync", "--complete", "--spec-ready")[0], 0)
        code, out = e.pm("advance", "--to", "5", "--root", e.src)
        self.assertEqual(code, 0, out)

        # codemap brief surfaces planner section
        brief = e.cm("brief")[1]
        self.assertIn("== planner ==", brief)
        self.assertIn("items=6", brief)

        # export-md writes single-source-of-truth brief + lifecycle matrix
        md = os.path.join(e.d, "BRIEF_PLAN.md")
        self.assertEqual(e.pm("export-md", "--out", md)[0], 0)
        with open(md, encoding="utf-8") as fh:
            text = fh.read()
        for needle in ("R1", "J1", "E1", "Entity Lifecycle Matrix", "test_svc.py::test_save_item"):
            self.assertIn(needle, text)

    def test_gate_1_blocks_missing_rules_journeys_approval_and_direct_gate_set(self):
        e = self.e
        e.pm("init", "--tier", "internal", "--goal", "demo", "--users", "team")
        self.assertNotEqual(e.pm("set", "--key", "gate", "--value", "4")[0], 0)
        code, out = e.pm("advance", "--to", "2", "--root", e.src)
        self.assertEqual(code, 1, out)
        self.assertIn("rule", out)
        self.assertIn("journey", out)

        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "original")
        e.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "step one")
        e.pm("approve", "--gate", "1", "--quote", "ok")
        # Editing an approved item resets approval
        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "changed rule")
        code, out = e.pm("check-gate", "--to", "2", "--root", e.src)
        self.assertEqual(code, 1, out)
        self.assertIn("R1 not approved", out)

    def test_entity_rejects_blank_lifecycle_and_stateless_cli_allows_exemptions(self):
        e = self.e
        e.pm("init", "--tier", "pro", "--goal", "stateless tool", "--users", "dev")
        bad_entity = json.dumps({"create": "x", "list": "", "edit": "x", "archive": "x", "visible": "x"})
        code, out = e.pm("add", "--id", "E1", "--kind", "entity", "--gate", "3", "--title", "Bad", "--detail", bad_entity)
        self.assertNotEqual(code, 0, out)
        self.assertIn("list", out)

        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "deterministic output")
        e.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "run command")
        e.pm("approve", "--gate", "1", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "2", "--root", e.src)[0], 0)
        e.pm("set", "--key", "build_decision", "--value", "build custom")
        e.pm("set", "--key", "stack_choice", "--value", "go cli")
        e.pm("add", "--id", "D1", "--kind", "decision", "--gate", "2", "--title", "single binary")
        e.pm("approve", "--gate", "2", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "3", "--root", e.src)[0], 0)

        e.pm("set", "--key", "no_entities", "--value", "pure stateless filter")
        e.pm("set", "--key", "no_roles", "--value", "single local CLI user")
        e.pm("add", "--id", "S1", "--kind", "slice", "--gate", "3", "--title", "core")
        e.pm("approve", "--gate", "3", "--quote", "ok")
        code, out = e.pm("advance", "--to", "3.5", "--root", e.src)
        self.assertEqual(code, 0, out)

    def test_prototype_tier_stays_lightweight(self):
        e = self.e
        e.pm("init", "--tier", "prototype", "--goal", "quick spike")
        e.pm("approve", "--gate", "1", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "2", "--root", e.src)[0], 0)
        e.pm("set", "--key", "build_decision", "--value", "spike")
        e.pm("set", "--key", "stack_choice", "--value", "python script")
        self.assertEqual(e.pm("advance", "--to", "3", "--root", e.src)[0], 0)
        self.assertEqual(e.pm("advance", "--to", "3.5", "--root", e.src)[0], 0)
        self.assertEqual(e.pm("advance", "--to", "4", "--root", e.src)[0], 0)


if __name__ == "__main__":
    unittest.main()
