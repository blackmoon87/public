"""Tests for codemap.py function-level contracts (--spec-ready), type normalization, edge_kind, and test_ref."""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest

CM = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "codemap.py")


class Env:
    def __init__(self):
        self.d = tempfile.mkdtemp()
        self.src = os.path.join(self.d, "src")
        os.makedirs(self.src)
        self.db = os.path.join(self.d, "m.db")
        self.run("init")

    def write(self, rel, text):
        p = os.path.join(self.src, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def run(self, *args):
        r = subprocess.run([sys.executable, CM, args[0], "--db", self.db, *args[1:]], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def check(self, *extra):
        return self.run("check", "--root", self.src, *extra)

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


class SpecReadyContracts(unittest.TestCase):
    def setUp(self):
        self.e = Env()

    def tearDown(self):
        self.e.close()

    def _add_valid_fn(self, name="compute", file="mod.py", inputs="amount:decimal.Decimal, note:Optional[str]",
                      outputs="normalized balance", returns_type="Decimal", raises="ValueError",
                      test_ref="test_mod.py::test_compute", status="planned", extra=()):
        return self.e.run(
            "add-function", "--name", name, "--file", file, "--inputs", inputs,
            "--outputs", outputs, "--returns-type", returns_type, "--raises", raises,
            "--pre", "amount >= 0", "--post", "result >= 0", "--test-ref", test_ref,
            "--entry-point", "--status", status, *extra,
        )

    def test_valid_spec_passes_before_code_exists(self):
        code, out = self._add_valid_fn()
        self.assertEqual(code, 0, out)
        self.e.write("mod.py", "from decimal import Decimal\nfrom typing import Optional\ndef compute(amount: Decimal, note: str | None) -> Decimal:\n    return amount\n")
        self.e.write("test_mod.py", "def test_compute():\n    assert True\n")
        code, out = self.e.check("--spec-ready", "--complete", "--sync")
        self.assertEqual(code, 0, out)

    def test_untyped_function_fails_spec_ready(self):
        self.e.write("mod.py", "def bare(x):\n    return x\n")
        self.e.run("add-function", "--name", "bare", "--file", "mod.py", "--entry-point", "--status", "built")
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 1, out)
        self.assertIn("SPEC MISSING", out)

    def test_bare_placeholder_rejected_but_parameterized_type_allowed(self):
        self.e.write("mod.py", "def f(items: dict[str, int]) -> dict[str, int]:\n    return items\n")
        self.e.write("test_mod.py", "def test_f(): pass\n")
        self.e.run(
            "add-function", "--name", "f", "--file", "mod.py", "--entry-point", "--status", "built",
            "--inputs", "items:dict[str, int]", "--outputs", "counts map", "--returns-type", "dict[str, int]",
            "--raises", "none", "--test-ref", "test_mod.py::test_f",
        )
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 0, out)

        self.e.run(
            "add-function", "--name", "f", "--file", "mod.py", "--entry-point", "--status", "built",
            "--inputs", "items:any", "--outputs", "result", "--returns-type", "object",
            "--raises", "none", "--test-ref", "test_mod.py::test_f",
        )
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 1, out)
        self.assertIn("PLACEHOLDER", out)

    def test_type_and_return_mismatches_caught_in_python_ast(self):
        self.e.write("mod.py", "def transfer(a: int, b: int, amount: float) -> tuple[int, int]:\n    return (a, b)\n")
        self.e.write("test_mod.py", "def test_transfer(): pass\n")
        self._add_valid_fn(
            name="transfer", inputs="a:str, b:int, amount:float", returns_type="bool",
            test_ref="test_mod.py::test_transfer", status="built",
        )
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 1, out)
        self.assertIn("TYPE MISMATCH", out)
        self.assertIn("RETURN TYPE MISMATCH", out)

    def test_empty_inputs_when_code_has_params_caught(self):
        self.e.write("mod.py", "def greet(name: str) -> str:\n    return name\n")
        self.e.write("test_mod.py", "def test_greet(): pass\n")
        self._add_valid_fn(
            name="greet", inputs="", returns_type="str",
            test_ref="test_mod.py::test_greet", status="built",
        )
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 1, out)
        self.assertIn("INPUTS", out)

    def test_kwonly_and_posonly_args_checked(self):
        self.e.write("mod.py", "def calc(a: int, /, b: str, *, flag: bool = False) -> int:\n    return a\n")
        self.e.write("test_mod.py", "def test_calc(): pass\n")
        self._add_valid_fn(
            name="calc", inputs="a:int, b:str, flag:int", returns_type="int",
            test_ref="test_mod.py::test_calc", status="built",
        )
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 1, out)
        self.assertIn("TYPE MISMATCH", out)
        self.assertIn("flag", out)

    def test_missing_test_ref_target_fails_when_built(self):
        self.e.write("mod.py", "def run() -> None:\n    pass\n")
        self._add_valid_fn(
            name="run", inputs="none", returns_type="None",
            test_ref="test_missing.py::test_run", status="built",
        )
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 1, out)
        self.assertIn("TEST REF", out)

    def test_test_ref_format_allows_missing_file_while_planned(self):
        self.e.write("mod.py", "def ok() -> None:\n    pass\n")
        self.e.run("add-function", "--name", "ok", "--file", "mod.py", "--entry-point", "--status", "built")
        self._add_valid_fn(
            name="later_fn", file="later.py", inputs="none", returns_type="None",
            test_ref="test_later.py::test_later_fn", status="planned",
        )
        code, out = self.e.check("--spec-ready")
        # ok is untyped so filter by checking later_fn specifically isn't flagged for missing test file while planned
        self.assertNotIn("TEST REF MISSING: later_fn", out)

    def test_helpers_exempt_from_heavy_spec(self):
        self.e.write("mod.py", "def _h(x):\n    return x\n")
        self.e.run("add-function", "--name", "_h", "--file", "mod.py", "--helper", "--status", "built")
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 0, out)

    def test_edge_kind_data_deps_and_boundary_rule_check(self):
        self.e.write("mod.py", "def save(x: int) -> None:\n    pass\n")
        self.e.write("test_mod.py", "def test_save(): pass\n")
        self.e.run("add-node", "--name", "records", "--kind", "table", "--layer", "data", "--status", "built")
        self._add_valid_fn(
            name="save", inputs="x:int", returns_type="None",
            test_ref="test_mod.py::test_save", status="built",
        )
        self.e.run("add-call", "--caller", "save", "--callee", "records", "--edge-kind", "writes", "--context", "code call")
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 1, out)
        self.assertIn("EDGE RULE", out)

        # replace via apply-json with a real rule and verify brief prints contract + writes edge
        spec = {
            "calls": [{"caller": "save", "callee": "records", "edge_kind": "writes", "context": "append validated row", "result_goes": "records table"}]
        }
        # test brief output includes new fields
        brief = self.e.run("brief", "save")[1]
        for needle in ("raises:", "pre:", "post:", "returns_type:", "test_ref:", "writes"):
            self.assertIn(needle, brief)
        p = os.path.join(self.e.d, "p.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(spec, fh)
        self.e.run("apply-json", "--file", p)
        self.assertIn("append validated row", self.e.run("brief", "save")[1])

    def test_v3_db_migration_adds_columns_without_data_loss(self):
        c = sqlite3.connect(self.e.db)
        c.executescript(
            "DROP TABLE calls; DROP TABLE nodes;"
            "CREATE TABLE nodes(id INTEGER PRIMARY KEY, name TEXT NOT NULL, qname TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,"
            "layer TEXT DEFAULT 'backend', file_id INTEGER, class_name TEXT DEFAULT '', library TEXT DEFAULT '',"
            "inputs TEXT DEFAULT '', outputs TEXT DEFAULT '', notes TEXT DEFAULT '', entry_point INTEGER DEFAULT 0,"
            "auth_role TEXT DEFAULT '', tx_boundary TEXT DEFAULT '', test_ref TEXT DEFAULT '',"
            "status TEXT NOT NULL DEFAULT 'built', slice TEXT DEFAULT '', helper INTEGER DEFAULT 0);"
            "CREATE TABLE calls(id INTEGER PRIMARY KEY, caller_id INTEGER NOT NULL, callee_id INTEGER NOT NULL,"
            "context TEXT DEFAULT '', result_goes TEXT DEFAULT '', UNIQUE(caller_id, callee_id, context));"
            "INSERT INTO nodes(name,qname,kind) VALUES('a','a','function'),('b','b','function');"
            "INSERT INTO calls(caller_id,callee_id,context) VALUES(1,2,'keeps');"
        )
        c.commit()
        c.close()
        out = self.e.run("brief", "a")[1]
        self.assertIn("a [function/backend]", out)
        self.assertIn("b", out)
        c = sqlite3.connect(self.e.db)
        self.assertEqual(c.execute("SELECT edge_kind FROM calls").fetchone()[0], "call")
        c.close()

    def test_non_python_function_still_works_with_spec_ready_via_rule(self):
        self.e.write("app.go", "func Run(x int) error { return nil }\n")
        self.e.write("app_test.go", "func TestRun(t *testing.T) {}\n")
        self.e.run("add-rule", "--kind", "function", "--glob", "*.go", "--regex", r"func\s+(?P<name>\w+)\s*\(")
        self.e.run("add-ignore", "--glob", "*_test.go", "--reason", "Go unit tests")
        self.e.run(
            "add-function", "--name", "Run", "--file", "app.go", "--entry-point", "--status", "built",
            "--inputs", "x:int", "--outputs", "error or nil", "--returns-type", "error",
            "--raises", "validation error", "--test-ref", "app_test.go::TestRun",
        )
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 0, out)

    def test_plan_only_verifies_spec_before_any_code_exists(self):
        self._add_valid_fn(
            name="first_step", file="svc.py", inputs="amount:Decimal", returns_type="Decimal",
            test_ref="test_svc.py::test_first_step", status="planned",
        )
        code, out = self.e.check("--spec-ready", "--plan-only")
        self.assertEqual(code, 0, out)
        # Normal check without --plan-only must still fail closed on empty tree
        code2, _ = self.e.check("--spec-ready")
        self.assertEqual(code2, 2)

    def test_untyped_python_code_fails_when_map_declares_types(self):
        self.e.write("mod.py", "def handle(x):\n    return x\n")
        self.e.write("test_mod.py", "def test_handle(): pass\n")
        self._add_valid_fn(
            name="handle", inputs="x:int", returns_type="int",
            test_ref="test_mod.py::test_handle", status="built",
        )
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 1, out)
        self.assertIn("TYPE UNTYPED IN CODE", out)
        self.assertIn("RETURN TYPE UNTYPED IN CODE", out)

    def test_bad_test_ref_format_caught_even_while_planned(self):
        self._add_valid_fn(
            name="badref", file="svc.py", inputs="none", returns_type="None",
            test_ref="test_svc.py", status="planned",
        )
        code, out = self.e.check("--spec-ready", "--plan-only")
        self.assertEqual(code, 1, out)
        self.assertIn("TEST REF:", out)

    def test_data_reads_edge_does_not_cause_missing_call_in_python(self):
        self.e.write("mod.py", "def load() -> int:\n    return 1\n")
        self.e.write("test_mod.py", "def test_load(): pass\n")
        self.e.run("add-node", "--name", "items_tbl", "--kind", "table", "--layer", "data", "--status", "built")
        self._add_valid_fn(
            name="load", inputs="none", returns_type="int",
            test_ref="test_mod.py::test_load", status="built",
        )
        self.e.run("add-call", "--caller", "load", "--callee", "items_tbl", "--edge-kind", "reads", "--context", "fetch active rows")
        code, out = self.e.check("--spec-ready")
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
