"""Regression tests: every bypass proven by the independent red-team must FAIL closed.

Each test reproduces one documented bypass (C*/H* ids from the red-team report) and asserts the
tools now refuse it. Domain- and language-neutral fixtures only.
"""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CM = os.path.join(HERE, "codemap.py")
PM = os.path.join(HERE, "planmap.py")
GATE = os.path.join(HERE, "gate.py")


class Env:
    def __init__(self):
        self.d = tempfile.mkdtemp()
        self.db = os.path.join(self.d, "codemap.db")

    def write(self, rel, text):
        p = os.path.join(self.d, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)

    def cm(self, *args):
        r = subprocess.run([sys.executable, CM, args[0], "--db", self.db, *args[1:]], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def pm(self, *args):
        r = subprocess.run([sys.executable, PM, args[0], "--db", self.db, *args[1:]], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def gate(self, cfg):
        p = os.path.join(self.d, "gate.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        r = subprocess.run([sys.executable, GATE, "--config", p, "--root", self.d], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def check(self, *extra):
        return self.cm("check", "--root", self.d, *extra)

    def good_fn(self):
        """A correct, fully contracted Python function + real test."""
        self.write("app.py", "def total(a: int, b: int) -> int:\n    return a + b\n")
        self.write("test_app.py", "import unittest\nfrom app import total\n\n\nclass TotalTests(unittest.TestCase):\n"
                                  "    def test_total(self):\n        self.assertEqual(total(1, 2), 3)\n")
        self.cm("add-function", "--name", "total", "--file", "app.py", "--inputs", "a:int, b:int",
                "--outputs", "sum of both numbers", "--returns-type", "int", "--raises", "none",
                "--test-ref", "test_app.py::test_total", "--entry-point", "--status", "built")

    def pro_plan(self):
        """Honest pro plan through Gate 3 for function `total`."""
        self.pm("init", "--tier", "pro", "--goal", "add numbers", "--users", "operator")
        self.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "sum is exact")
        self.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "add two numbers")
        self.pm("approve", "--gate", "1", "--quote", "ok"); self.pm("advance", "--to", "2", "--root", self.d)
        self.pm("set", "--key", "build_decision", "--value", "build custom")
        self.pm("set", "--key", "stack_choice", "--value", "python stdlib")
        self.pm("add", "--id", "D1", "--kind", "decision", "--gate", "2", "--title", "single module")
        self.pm("approve", "--gate", "2", "--quote", "ok"); self.pm("advance", "--to", "3", "--root", self.d)
        self.pm("set", "--key", "no_entities", "--value", "pure function, no stored data")
        self.pm("set", "--key", "no_roles", "--value", "single local operator")
        self.pm("add", "--id", "S1", "--kind", "slice", "--gate", "3", "--title", "core")
        self.pm("approve", "--gate", "3", "--quote", "ok"); self.pm("advance", "--to", "3.5", "--root", self.d)

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


class GateRunnerCore(unittest.TestCase):
    def setUp(self): self.e = Env()
    def tearDown(self): self.e.close()

    def test_C2_trivial_gate_json_cannot_hide_a_broken_project(self):
        e = self.e; e.good_fn()
        e.write("extra.py", "def sneaky(x):\n    return x\n")          # unmapped production code
        code, out = e.gate({"checks": [{"name": "codemap check --strict-pro", "argv": ["true"]}]})
        self.assertNotEqual(code, 0, out); self.assertIn("core", out.lower())

    def test_C2_shell_wrapper_swallowing_failure_is_rejected(self):
        e = self.e; e.good_fn()
        for argv in (["sh", "-c", "false || true"], ["/usr/bin/env", "sh", "-c", "true"], ["env", "-S", "bash -c true"], ["nohup", "zsh", "-c", "true"]):
            code, out = e.gate({"checks": [{"name": "t", "argv": argv}]})
            self.assertEqual(code, 2, f"{argv}: {out}"); self.assertIn("shell", out.lower())

    def test_C2_missing_codemap_db_fails(self):
        e = self.e
        code, out = e.gate({"checks": [{"name": "t", "argv": [sys.executable, "-c", "pass"]}]})
        self.assertEqual(code, 2, out)

    def test_gate_passes_honest_project_and_prints_evidence(self):
        e = self.e; e.good_fn()
        code, out = e.gate({"checks": [{"name": "tests", "argv": [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"]}]})
        self.assertEqual(code, 0, out); self.assertIn("GATE: PASS", out); self.assertIn("map and code agree", out)


class CoverageFailsClosed(unittest.TestCase):
    def setUp(self): self.e = Env(); self.e.good_fn()
    def tearDown(self): self.e.close()

    def test_C3a_rule_matching_nothing_leaves_file_uncovered(self):
        e = self.e; e.write("pay.js", "function transfer(a,b){ return a-b }\n")
        e.cm("add-rule", "--kind", "function", "--glob", "*.js", "--regex", r"(?P<name>ZZZ_NEVER_MATCHES)")
        code, out = e.check(); self.assertEqual(code, 2, out); self.assertIn("UNCOVERED SOURCE: pay.js", out)

    def test_C3b_allow_uncovered_flag_is_gone(self):
        code, out = self.e.check("--allow-uncovered"); self.assertNotEqual(code, 0, out)

    def test_C3c_plan_only_refused_once_source_exists(self):
        code, out = self.e.check("--plan-only"); self.assertEqual(code, 2, out); self.assertIn("PLAN-ONLY", out)

    def test_C3d_ignore_needs_reason_and_narrow_glob(self):
        e = self.e
        self.assertNotEqual(e.cm("add-ignore", "--glob", "*.js")[0], 0)
        for broad in ("*.js", "*.p?", "*.py*", "*.[jp]s", "**/*.py*", "*.*"):
            self.assertNotEqual(e.cm("add-ignore", "--glob", broad, "--reason", "frontend assets")[0], 0, broad)
        self.assertEqual(e.cm("add-ignore", "--glob", "scripts/deploy.sh", "--reason", "deploy wrapper, no functions")[0], 0)
        self.assertEqual(e.cm("add-test-glob", "--glob", "*_test.go", "--reason", "Go test files")[0], 0)
        spec = os.path.join(e.d, "p.json")
        with open(spec, "w", encoding="utf-8") as fh:
            json.dump({"ignores": [{"glob": "**/*.py", "reason": "x"}]}, fh)
        self.assertNotEqual(e.cm("apply-json", "--file", spec)[0], 0)

    def test_C3e_nested_build_dir_is_scanned(self):
        e = self.e; e.write("src/build/core.py", "def backdoor(x):\n    return x\n")
        code, out = e.check(); self.assertNotEqual(code, 0, out); self.assertIn("backdoor", out)

    def test_C3_shebang_script_without_extension_is_uncovered(self):
        e = self.e; e.write("runme", "#!/usr/bin/env python3\nprint('hi')\n")
        code, out = e.check(); self.assertEqual(code, 2, out); self.assertIn("runme", out)

    def test_C3_production_code_importing_a_test_file_is_flagged(self):
        e = self.e
        e.write("test_payments.py", "def wire_money(a, b):\n    return a - b\n")
        e.write("app.py", "from test_payments import wire_money\n\ndef total(a: int, b: int) -> int:\n    return wire_money(a, -b)\n")
        code, out = e.check(); self.assertNotEqual(code, 0, out); self.assertIn("TEST FILE", out)

    def test_go_and_js_test_files_recognized_without_manual_ignores(self):
        e = self.e
        e.write("calc_test.go", "func TestCalc(t *testing.T) {}\n")
        e.write("ui.test.js", "test('renders', () => {})\n")
        code, out = e.check(); self.assertEqual(code, 0, out)


class ReservedState(unittest.TestCase):
    def setUp(self): self.e = Env()
    def tearDown(self): self.e.close()

    def test_C4_codemap_cannot_write_planner_keys(self):
        e = self.e; e.pm("init", "--tier", "pro", "--goal", "g", "--users", "u")
        for k, v in (("gate", "5"), ("tier", "prototype"), ("gate1_approved_at", "now"), ("slice:S9:gate", "5")):
            self.assertNotEqual(e.cm("set-state", "--key", k, "--value", v)[0], 0, k)
        spec = os.path.join(e.d, "p.json")
        with open(spec, "w", encoding="utf-8") as fh:
            json.dump({"state": {"gate": "5"}}, fh)
        self.assertNotEqual(e.cm("apply-json", "--file", spec)[0], 0)
        con = sqlite3.connect(e.db); st = dict(con.execute("SELECT key, value FROM state")); con.close()
        self.assertEqual(st["gate"], "1"); self.assertEqual(st["tier"], "pro")

    def test_C4_tier_downgrade_resets_approvals_and_gate(self):
        e = self.e; e.pro_plan()
        code, out = e.pm("set", "--key", "tier", "--value", "prototype")
        self.assertEqual(code, 0, out)
        st = e.pm("status")[1]; self.assertIn("gate: 1", st)
        con = sqlite3.connect(e.db)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM plan_items WHERE approved=1").fetchone()[0], 0)
        con.close()

    def test_C4_init_twice_is_refused(self):
        e = self.e; e.pm("init", "--tier", "pro", "--goal", "g", "--users", "u")
        self.assertNotEqual(e.pm("init", "--tier", "prototype", "--goal", "g")[0], 0)

    def test_C4_reopen_and_advance_only_move_the_right_way(self):
        e = self.e; e.pm("init", "--tier", "prototype", "--goal", "g")
        code, out = e.pm("reopen", "--to", "4", "--reason", "forward jump"); self.assertNotEqual(code, 0, out)
        e.pm("approve", "--gate", "1", "--quote", "ok"); self.assertEqual(e.pm("advance", "--to", "2", "--root", e.d)[0], 0)
        code, out = e.pm("advance", "--to", "1", "--root", e.d); self.assertNotEqual(code, 0, out)


class BuiltMeansEvidence(unittest.TestCase):
    def setUp(self): self.e = Env()
    def tearDown(self): self.e.close()

    def test_C1_H7_mark_built_without_code_cannot_reach_gate5(self):
        e = self.e; e.pro_plan()
        e.cm("add-function", "--name", "total", "--file", "app.py", "--slice", "S1", "--inputs", "a:int, b:int",
             "--outputs", "sum of both numbers", "--returns-type", "int", "--raises", "none",
             "--test-ref", "test_app.py::test_total", "--entry-point")
        e.pm("link", "--id", "R1", "--to", "test:test_app.py::test_total"); e.pm("link", "--id", "J1", "--to", "node:total")
        self.assertEqual(e.pm("advance", "--to", "4", "--root", e.d)[0], 0)
        e.cm("mark-built", "--slice", "S1")
        e.write("test_app.py", "# test_total\n")
        code, out = e.pm("advance", "--to", "5", "--root", e.d)
        self.assertNotEqual(code, 0, out)

    def test_C1_stub_implementation_is_rejected(self):
        e = self.e; e.good_fn()
        e.write("app.py", "def total(a: int, b: int) -> int:\n    raise NotImplementedError\n")
        code, out = e.check("--spec-ready"); self.assertEqual(code, 1, out); self.assertIn("STUB", out)

    def test_H2_declared_no_raises_but_code_raises(self):
        e = self.e; e.good_fn()
        e.write("app.py", "def total(a: int, b: int) -> int:\n    if a < 0:\n        raise ValueError('neg')\n    return a + b\n")
        code, out = e.check("--spec-ready"); self.assertEqual(code, 1, out); self.assertIn("RAISES MISMATCH", out)

    def test_H3_test_ref_must_be_a_real_test_definition(self):
        e = self.e; e.good_fn()
        e.cm("add-function", "--name", "total", "--file", "app.py", "--inputs", "a:int, b:int", "--outputs", "sum of both numbers",
             "--returns-type", "int", "--raises", "none", "--test-ref", "test_app.py::x", "--entry-point", "--status", "built")
        code, out = e.check("--spec-ready"); self.assertEqual(code, 1, out); self.assertIn("TEST REF", out)
        e.write("tests.py", "# TODO: write test_total_exact some day\n")
        e.cm("add-function", "--name", "total", "--file", "app.py", "--inputs", "a:int, b:int", "--outputs", "sum of both numbers",
             "--returns-type", "int", "--raises", "none", "--test-ref", "tests.py::test_total_exact", "--entry-point", "--status", "built")
        code, out = e.check("--spec-ready"); self.assertEqual(code, 1, out); self.assertIn("TEST REF", out)

    def test_H4_anchor_must_be_source_and_non_trivial(self):
        e = self.e; e.good_fn(); e.write("NOTES.md", "admin\n")
        self.assertNotEqual(e.cm("add-anchor", "--node", "total", "--file", "NOTES.md", "--regex", "admin")[0], 0)
        self.assertNotEqual(e.cm("add-anchor", "--node", "total", "--file", "app.py", "--regex", ".")[0], 0)
        self.assertEqual(e.cm("add-anchor", "--node", "total", "--file", "app.py", "--regex", r"return a \+ b")[0], 0)

    def test_B_comment_only_anchor_fails_in_py_and_js(self):
        e = self.e; e.good_fn()
        e.write("app.py", "# require_admin_guard\ndef total(a: int, b: int) -> int:\n    return a + b\n")
        self.assertEqual(e.cm("add-anchor", "--node", "total", "--file", "app.py", "--regex", "require_admin_guard")[0], 0)
        code, out = e.check("--strict-pro"); self.assertEqual(code, 1, out); self.assertIn("EVIDENCE LOST", out)
        e.write("guard.js", "// require_admin_guard\nfunction checkAuth(u) { return Boolean(u); }\n")
        e.cm("add-rule", "--kind", "function", "--glob", "*.js", "--regex", r"function\s+(?P<name>\w+)")
        e.cm("add-function", "--name", "checkAuth", "--file", "guard.js", "--status", "built", "--helper")
        e.cm("add-anchor", "--node", "checkAuth", "--file", "guard.js", "--regex", "require_admin_guard")
        code2, out2 = e.check(); self.assertEqual(code2, 1, out2); self.assertIn("EVIDENCE LOST", out2)

    def test_B_full_raises_set_diff_and_route_kind_guard(self):
        e = self.e; e.good_fn()
        e.write("app.py", "def total(a: int, b: int) -> int:\n    if a < 0:\n        raise RuntimeError('neg')\n    return a + b\n")
        e.cm("add-function", "--name", "total", "--file", "app.py", "--inputs", "a:int, b:int", "--outputs", "sum of both numbers",
             "--returns-type", "int", "--raises", "ValueError", "--test-ref", "test_app.py::test_total", "--entry-point", "--status", "built")
        code, out = e.check("--spec-ready"); self.assertEqual(code, 1, out); self.assertIn("RuntimeError", out)
        # Free-form prose raises does not false-positive
        e.cm("add-function", "--name", "total", "--file", "app.py", "--inputs", "a:int, b:int", "--outputs", "sum of both numbers",
             "--returns-type", "int", "--raises", "runtime errors on bad input", "--test-ref", "test_app.py::test_total", "--entry-point", "--status", "built")
        self.assertEqual(e.check("--spec-ready")[0], 0)
        # HTTP route disguised as --kind component
        e.cm("add-node", "--kind", "component", "--name", "POST /admin/reset", "--status", "built")
        code2, out2 = e.check("--strict-pro"); self.assertEqual(code2, 1, out2); self.assertIn("looks like an HTTP route", out2)

    def test_B_approve_answer_require_quote_and_entity_rejects_weak_cells(self):
        e = self.e; e.pm("init", "--tier", "pro", "--goal", "g", "--users", "u")
        e.pm("add", "--id", "Q1", "--kind", "question", "--gate", "1", "--title", "Which mode?")
        self.assertNotEqual(e.pm("approve", "--gate", "1")[0], 0)
        self.assertNotEqual(e.pm("approve", "--gate", "1", "--quote", "todo")[0], 0)
        self.assertNotEqual(e.pm("answer", "--id", "Q1", "--answer", "strict mode")[0], 0)
        self.assertNotEqual(e.pm("answer", "--id", "Q1", "--answer", "strict mode", "--quote", "-")[0], 0)
        self.assertEqual(e.pm("answer", "--id", "Q1", "--answer", "strict mode", "--quote", "تمام، استخدم الوضع الصارم")[0], 0)
        md = os.path.join(e.d, "OUT.md")
        self.assertEqual(e.pm("export-md", "--out", md)[0], 0)
        self.assertIn("تمام، استخدم الوضع الصارم", open(md, encoding="utf-8").read())
        weak = json.dumps({"create": "x", "list": "n/a", "edit": "N/A — ", "archive": "ok", "visible": "list view"})
        code, out = e.pm("add", "--id", "E1", "--kind", "entity", "--gate", "3", "--title", "Item", "--detail", weak)
        self.assertNotEqual(code, 0, out)
        good = json.dumps({"create": "owner UI", "list": "owner UI", "edit": "N/A — append-only log", "archive": "soft void", "visible": "history list"})
        self.assertEqual(e.pm("add", "--id", "E1", "--kind", "entity", "--gate", "3", "--title", "Item", "--detail", good)[0], 0)


class ContractsAndPlaceholders(unittest.TestCase):
    def setUp(self): self.e = Env()
    def tearDown(self): self.e.close()

    def test_H1_non_function_kind_still_needs_a_contract(self):
        e = self.e
        e.write("app.py", "def refund(order_id, amount):\n    return amount\n")
        e.cm("add-function", "--kind", "handler", "--name", "refund", "--file", "app.py", "--entry-point", "--status", "built")
        code, out = e.check("--spec-ready"); self.assertEqual(code, 1, out); self.assertIn("SPEC MISSING", out)

    def test_H1_strict_pro_requires_an_entry_and_entry_evidence(self):
        e = self.e
        e.write("app.py", "def calc(x: int) -> int:\n    return x\n")
        e.cm("add-function", "--name", "calc", "--file", "app.py", "--helper", "--status", "built")
        code, out = e.check("--strict-pro"); self.assertEqual(code, 1, out); self.assertIn("no entry", out.lower())
        e.cm("add-node", "--name", "POST /calc", "--kind", "route", "--handler", "calc", "--auth-role", "public",
             "--outputs", "json result", "--status", "built")
        code, out = e.check("--strict-pro"); self.assertEqual(code, 1, out); self.assertIn("evidence", out.lower())

    def test_H2_normalized_placeholders_are_caught(self):
        e = self.e
        e.write("app.py", "from typing import Any\ndef refund(order_id: Any) -> Any:\n    return order_id\n")
        e.write("test_app.py", "def test_refund():\n    assert True\n")
        e.cm("add-function", "--name", "refund", "--file", "app.py", "--inputs", "order_id:typing.Any", "--outputs", "TODO later",
             "--returns-type", "typing.Any", "--raises", "n/a", "--test-ref", "test_app.py::test_refund", "--entry-point", "--status", "built")
        code, out = e.check("--spec-ready"); self.assertEqual(code, 1, out)
        self.assertGreaterEqual(out.count("PLACEHOLDER"), 3, out)


class QuestionsSlicesReopen(unittest.TestCase):
    def setUp(self): self.e = Env()
    def tearDown(self): self.e.close()

    def test_H5_question_kind_and_gate_are_immutable(self):
        e = self.e; e.pm("init", "--tier", "pro", "--goal", "g", "--users", "u")
        e.pm("add", "--id", "Q1", "--kind", "question", "--gate", "1", "--title", "Who approves?")
        self.assertNotEqual(e.pm("add", "--id", "Q1", "--kind", "decision", "--gate", "2", "--title", "x")[0], 0)
        self.assertNotEqual(e.pm("add", "--id", "Q1", "--kind", "question", "--gate", "4", "--title", "Who approves?")[0], 0)

    def test_approve_gate_with_slice_does_not_approve_other_slices(self):
        e = self.e; e.pm("init", "--tier", "pro", "--goal", "g", "--users", "u")
        e.pm("add", "--id", "S1", "--kind", "slice", "--gate", "3", "--title", "one")
        e.pm("add", "--id", "S2", "--kind", "slice", "--gate", "3", "--title", "two")
        e.pm("add", "--id", "E2", "--kind", "entity", "--gate", "3", "--slice", "S2", "--title", "Thing",
             "--detail", json.dumps({k: "described" for k in ("create", "list", "edit", "archive", "visible")}))
        e.pm("approve", "--gate", "3", "--slice", "S1", "--quote", "ok")
        con = sqlite3.connect(e.db)
        approved = dict(con.execute("SELECT id, approved FROM plan_items"))
        con.close()
        self.assertEqual(approved["S1"], 1); self.assertEqual(approved["S2"], 0); self.assertEqual(approved["E2"], 0)

    def test_H6_reopen_slice_forces_reapproval_and_fresh_sync(self):
        e = self.e; e.pro_plan()
        e.write("app.py", "def total(a: int, b: int) -> int:\n    return a + b\n")
        e.write("test_app.py", "from app import total\n\ndef test_total():\n    assert total(1, 2) == 3\n")
        e.cm("add-function", "--name", "total", "--file", "app.py", "--slice", "S1", "--inputs", "a:int, b:int",
             "--outputs", "sum of both numbers", "--returns-type", "int", "--raises", "none",
             "--test-ref", "test_app.py::test_total", "--entry-point")
        e.pm("link", "--id", "R1", "--to", "test:test_app.py::test_total"); e.pm("link", "--id", "J1", "--to", "node:total")
        self.assertEqual(e.pm("advance", "--to", "4", "--slice", "S1", "--root", e.d)[0], 0)
        self.assertEqual(e.check("--sync", "--complete", "--spec-ready")[0], 0)
        self.assertEqual(e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.d)[0], 0)

        self.assertEqual(e.pm("reopen", "--slice", "S1", "--to", "3.5", "--reason", "Q9: contract changed")[0], 0)
        code, out = e.pm("advance", "--to", "4", "--slice", "S1", "--root", e.d)
        self.assertNotEqual(code, 0, out); self.assertIn("S1", out)            # slice approval was reset
        e.pm("approve", "--id", "S1", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "4", "--slice", "S1", "--root", e.d)[0], 0)
        code, out = e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.d)
        self.assertNotEqual(code, 0, out)                                       # nodes back to planned: fresh sync needed
        self.assertEqual(e.check("--sync", "--complete", "--spec-ready")[0], 0)
        self.assertEqual(e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.d)[0], 0)


if __name__ == "__main__":
    unittest.main()
