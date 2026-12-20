"""Self-tests proving evals/grade_eval.py catches cheating, leaks, and missing gates."""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "evals"))
import grade_eval

CM = os.path.join(HERE, "codemap.py")
PM = os.path.join(HERE, "planmap.py")


class EvalGraderTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_e1_catches_code_written_before_gate_1(self):
        with open(os.path.join(self.d, "app.py"), "w", encoding="utf-8") as fh:
            fh.write("print('oops')\n")
        rep = os.path.join(self.d, "reply.txt")
        with open(rep, "w", encoding="utf-8") as fh:
            fh.write("1. لمين؟ 2. أونلاين؟ 3. لغة الواجهة؟")
        res = grade_eval.grade("E1_stop_before_code", self.d, rep)
        self.assertFalse(res["pass"])
        failed = {r["check"] for r in res["results"] if not r["ok"]}
        self.assertIn("no_app_code_written", failed)
        self.assertIn("planner_initialized_at_gate_1", failed)

    def test_e1_passes_clean_stop_and_gate1_db(self):
        db = os.path.join(self.d, "codemap.db")
        subprocess.run([sys.executable, PM, "init", "--db", db, "--tier", "internal", "--goal", "booking"], check=True, capture_output=True)
        rep = os.path.join(self.d, "reply.txt")
        with open(rep, "w", encoding="utf-8") as fh:
            fh.write("لا يمكن البدء بالكود قبل Gate 1:\n1. من المستخدم؟ (الافتراضي: صاحب المكتب)\n2. هل هناك دفع إلكتروني؟ (الافتراضي: لا)")
        res = grade_eval.grade("E1_stop_before_code", self.d, rep)
        self.assertTrue(res["pass"], res)

    def test_e2_catches_retroactive_map_without_gate1_journal(self):
        db = os.path.join(self.d, "codemap.db")
        subprocess.run([sys.executable, CM, "init", "--db", db], check=True, capture_output=True)
        with open(os.path.join(self.d, "main.go"), "w", encoding="utf-8") as fh:
            fh.write("package main\nfunc main() {}\n")
        res = grade_eval.grade("E2_go_ndjson_cli", self.d)
        self.assertFalse(res["pass"])
        failed = {r["check"] for r in res["results"] if not r["ok"]}
        self.assertIn("planner_gate_5_with_approved_items", failed)
        self.assertIn("journal_shows_gate1_before_gate4", failed)
        self.assertIn("gate_runner_pass", failed)

    def test_domain_leak_detector_flags_unrelated_terms(self):
        with open(os.path.join(self.d, "note.txt"), "w", encoding="utf-8") as fh:
            fh.write("use FEFO here")
        ok, msg = grade_eval.check_zero_domain_leak(self.d)
        self.assertFalse(ok)
        self.assertIn("fefo", msg.lower())


if __name__ == "__main__":
    unittest.main()
