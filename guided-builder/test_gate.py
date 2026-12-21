"""Tests for gate.py: fixed mandatory core + fail-closed project checks."""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(HERE, "gate.py")
CM = os.path.join(HERE, "codemap.py")


class GateRunnerTests(unittest.TestCase):
    def setUp(self):
        """Every gate run needs an honest, verifiable project for the core check."""
        self.d = tempfile.mkdtemp()
        with open(os.path.join(self.d, "calc.py"), "w", encoding="utf-8") as fh:
            fh.write("def double(x: int) -> int:\n    return x * 2\n\n\ndef main():\n    return double(2)\n")
        with open(os.path.join(self.d, "test_calc.py"), "w", encoding="utf-8") as fh:
            fh.write("import unittest\nfrom calc import double\n\n\nclass T(unittest.TestCase):\n"
                     "    def test_double(self):\n        self.assertEqual(double(2), 4)\n")
        batch = {"functions": [
            {"name": "double", "file": "calc.py", "inputs": "x:int", "outputs": "twice the input"},
            {"name": "main", "file": "calc.py", "inputs": "", "outputs": "int"}],
            "calls": [{"caller": "main", "callee": "double"}]}
        jf = os.path.join(self.d, "map.json")
        with open(jf, "w", encoding="utf-8") as fh:
            json.dump(batch, fh)
        # local batch name must stay `import --file` (not branch rename)
        subprocess.run([sys.executable, CM, "import", "--db", os.path.join(self.d, "codemap.db"),
                        "--file", jf], check=True, capture_output=True)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def _run_cfg(self, cfg):
        p = os.path.join(self.d, "gate.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh)
        r = subprocess.run([sys.executable, GATE, "--config", p, "--root", self.d], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def test_all_required_pass(self):
        code, out = self._run_cfg({"checks": [{"name": "ok1", "argv": [sys.executable, "-c", "print('hi')"], "required": True}]})
        self.assertEqual(code, 0, out)
        self.assertIn("core:", out)
        self.assertIn("GATE: PASS", out)

    def test_required_failure_fails_gate_and_still_runs_later_checks(self):
        code, out = self._run_cfg({"checks": [
            {"name": "bad", "argv": [sys.executable, "-c", "import sys; sys.exit(3)"], "required": True},
            {"name": "after", "argv": [sys.executable, "-c", "print('ran')"], "required": True},
        ]})
        self.assertEqual(code, 1, out)
        self.assertIn("after", out)
        self.assertIn("GATE: FAIL (bad)", out)

    def test_optional_failure_warns_only(self):
        code, out = self._run_cfg({"checks": [
            {"name": "req", "argv": [sys.executable, "-c", "pass"], "required": True},
            {"name": "opt", "argv": [sys.executable, "-c", "import sys; sys.exit(2)"], "required": False},
        ]})
        self.assertEqual(code, 0, out)
        self.assertIn("WARN", out)
        self.assertIn("GATE: PASS", out)

    def test_missing_config_and_all_optional_fail_closed(self):
        r = subprocess.run([sys.executable, GATE, "--config", os.path.join(self.d, "nope.json")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        code, out = self._run_cfg({"checks": [{"name": "opt", "argv": [sys.executable, "-c", "pass"], "required": False}]})
        self.assertEqual(code, 2, out)

    def test_nonexistent_binary_and_no_shell_expansion(self):
        code, out = self._run_cfg({"checks": [{"name": "missing_bin", "argv": ["definitely_not_a_real_binary_xyz"], "required": True}]})
        self.assertEqual(code, 1, out)
        self.assertIn("exec-error", out)

    def test_timeout_fails_check_cleanly(self):
        code, out = self._run_cfg({"checks": [{"name": "slow", "argv": [sys.executable, "-c", "import time; time.sleep(5)"],
                                               "required": True, "timeout": 0.2}]})
        self.assertEqual(code, 1, out)
        self.assertIn("timeout", out)

    def test_core_failure_cannot_be_hidden_by_passing_checks(self):
        with open(os.path.join(self.d, "calc.py"), "a", encoding="utf-8") as fh:
            fh.write("\n\ndef unplanned(y):\n    return y\n")
        code, out = self._run_cfg({"checks": [{"name": "fine", "argv": [sys.executable, "-c", "pass"]}]})
        self.assertEqual(code, 1, out)
        self.assertIn("IN CODE, NOT IN MAP: unplanned", out)


if __name__ == "__main__":
    unittest.main()
