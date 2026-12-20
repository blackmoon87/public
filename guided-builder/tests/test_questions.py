"""Tests for simple-project zero-bloat fast-path, multi-round Q* queue, mid-dev gate-4 freeze, and slice reopen."""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PM = os.path.join(HERE, "planmap.py")
CM = os.path.join(HERE, "codemap.py")


class QEnv:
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


class QuestionLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.e = QEnv()

    def tearDown(self):
        self.e.close()

    def test_simple_project_zero_questions_fast_path(self):
        """Simple projects require 0 question items and zero extra rounds."""
        e = self.e
        e.pm("init", "--tier", "internal", "--goal", "convert CSV to summary line", "--users", "analyst")
        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "reject malformed numbers")
        e.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "run CLI on file")
        e.pm("approve", "--gate", "1", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "2", "--root", e.src)[0], 0)

        e.pm("set", "--key", "build_decision", "--value", "build custom")
        e.pm("set", "--key", "stack_choice", "--value", "python stdlib")
        e.pm("add", "--id", "D1", "--kind", "decision", "--gate", "2", "--title", "single file")
        e.pm("approve", "--gate", "2", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "3", "--root", e.src)[0], 0)

        e.pm("set", "--key", "no_entities", "--value", "stateless converter")
        e.pm("set", "--key", "no_roles", "--value", "single CLI user")
        e.pm("add", "--id", "S1", "--kind", "slice", "--gate", "3", "--title", "core")
        e.pm("approve", "--gate", "3", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "3.5", "--root", e.src)[0], 0)

        e.cm(
            "add-function", "--name", "convert", "--file", "tool.py", "--slice", "S1",
            "--inputs", "line:str", "--outputs", "sum text", "--returns-type", "str",
            "--raises", "ValueError", "--test-ref", "test_tool.py::test_convert", "--entry-point",
        )
        e.pm("link", "--id", "R1", "--to", "test:test_tool.py::test_convert")
        e.pm("link", "--id", "J1", "--to", "node:convert")
        self.assertEqual(e.pm("advance", "--to", "4", "--root", e.src)[0], 0)

        e.write("tool.py", "def convert(line: str) -> str:\n    return line.strip()\n")
        e.write("test_tool.py", "def test_convert():\n    assert True\n")
        self.assertEqual(e.cm("check", "--root", e.src, "--sync", "--complete", "--spec-ready")[0], 0)
        self.assertEqual(e.pm("advance", "--to", "5", "--root", e.src)[0], 0)

    def test_multi_round_planning_queue_and_anti_cheat_approve(self):
        e = self.e
        e.pm("init", "--tier", "pro", "--goal", "complex workflow system", "--users", "teams")
        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "audit all transitions")
        e.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "complete workflow")
        for i in range(1, 8):
            self.assertEqual(
                e.pm("add", "--id", f"Q{i:02d}", "--kind", "question", "--gate", "1", "--title", f"Question {i}?")[0],
                0,
            )
        for i in range(8, 11):
            self.assertEqual(
                e.pm("add", "--id", f"Q{i:02d}", "--kind", "question", "--gate", "3", "--slice", "S2", "--title", f"Slice 2 Q{i}?")[0],
                0,
            )

        # next-questions returns calm batches of 3 with accurate remaining count
        rc_nq, out_nq = e.pm("next-questions", "--gate", "1", "--batch", "3")
        self.assertEqual(rc_nq, 0, out_nq)
        self.assertIn("7", out_nq)
        self.assertIn("Q01", out_nq)
        self.assertIn("Q03", out_nq)
        self.assertNotIn("Q04", out_nq)

        # Anti-cheat: approve --gate 1 or approve --id Q01 CANNOT close unanswered questions!
        e.pm("approve", "--gate", "1", "--quote", "ok")
        self.assertNotEqual(e.pm("approve", "--id", "Q01", "--quote", "ok")[0], 0)
        rc_adv, out_adv = e.pm("advance", "--to", "2", "--root", e.src)
        self.assertEqual(rc_adv, 1, out_adv)
        self.assertIn("Q01", out_adv)

        # Placeholder/empty answers rejected
        self.assertNotEqual(e.pm("answer", "--id", "Q01", "--answer", "   ", "--quote", "ok")[0], 0)
        self.assertNotEqual(e.pm("answer", "--id", "Q01", "--answer", "todo", "--quote", "ok")[0], 0)

        # Answer all 7 Gate-1 questions -> Gate 1 -> 2 unlocks!
        for i in range(1, 8):
            self.assertEqual(e.pm("answer", "--id", f"Q{i:02d}", "--answer", f"Confirmed decision {i}", "--quote", f"use option {i}")[0], 0)
        self.assertEqual(e.pm("advance", "--to", "2", "--root", e.src)[0], 0)

        # Modifying an answered question re-opens it and blocks Gate 2 check again!
        e.pm("add", "--id", "Q02", "--kind", "question", "--gate", "1", "--title", "Changed question 2?")
        self.assertEqual(e.pm("check-gate", "--to", "2", "--root", e.src)[0], 1)
        self.assertEqual(e.pm("answer", "--id", "Q02", "--answer", "Updated decision 2", "--quote", "switch to 2")[0], 0)
        self.assertEqual(e.pm("check-gate", "--to", "2", "--root", e.src)[0], 0)

        # Slice-scoped questions Q08..Q10 on S2 do NOT block S1, but DO block S2
        e.pm("set", "--key", "build_decision", "--value", "build custom")
        e.pm("set", "--key", "stack_choice", "--value", "python")
        e.pm("add", "--id", "D1", "--kind", "decision", "--gate", "2", "--title", "modular")
        e.pm("approve", "--gate", "2", "--quote", "ok")
        e.pm("set", "--key", "no_entities", "--value", "stateless")
        e.pm("set", "--key", "no_roles", "--value", "single operator")
        e.pm("add", "--id", "S1", "--kind", "slice", "--gate", "3", "--title", "slice 1")
        e.pm("add", "--id", "S2", "--kind", "slice", "--gate", "3", "--title", "slice 2")
        e.pm("approve", "--gate", "3", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "3.5", "--slice", "S1", "--root", e.src)[0], 0)
        rc_s2, out_s2 = e.pm("advance", "--to", "3.5", "--slice", "S2", "--root", e.src)
        self.assertEqual(rc_s2, 1, out_s2)
        self.assertIn("Q08", out_s2)

    def test_mid_dev_gate4_question_freezes_slice_and_reopen_handles_retroactive_change(self):
        e = self.e
        # Fast-forward S1 to built in Gate 4
        e.pm("init", "--tier", "pro", "--goal", "scheduler", "--users", "ops")
        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "never corrupt state", "--slice", "S1")
        e.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "run job", "--slice", "S1")
        e.pm("approve", "--gate", "1", "--quote", "ok")
        e.pm("advance", "--to", "2", "--root", e.src)
        e.pm("set", "--key", "build_decision", "--value", "build")
        e.pm("set", "--key", "stack_choice", "--value", "python")
        e.pm("add", "--id", "D1", "--kind", "decision", "--gate", "2", "--title", "stdlib")
        e.pm("approve", "--gate", "2", "--quote", "ok")
        e.pm("advance", "--to", "3", "--root", e.src)
        e.pm("set", "--key", "no_entities", "--value", "in-memory")
        e.pm("set", "--key", "no_roles", "--value", "single op")
        e.pm("add", "--id", "S1", "--kind", "slice", "--gate", "3", "--title", "runner")
        e.pm("approve", "--gate", "3", "--quote", "ok")
        e.pm("advance", "--to", "3.5", "--slice", "S1", "--root", e.src)
        e.cm(
            "add-function", "--name", "run_job", "--file", "job.py", "--slice", "S1",
            "--inputs", "name:str", "--outputs", "exit code", "--returns-type", "int",
            "--raises", "RuntimeError", "--test-ref", "test_job.py::test_run_job", "--entry-point",
        )
        e.pm("link", "--id", "R1", "--to", "test:test_job.py::test_run_job")
        e.pm("link", "--id", "J1", "--to", "node:run_job")
        self.assertEqual(e.pm("advance", "--to", "4", "--slice", "S1", "--root", e.src)[0], 0)
        e.write("job.py", "def run_job(name: str) -> int:\n    return 0\n")
        e.write("test_job.py", "def test_run_job():\n    assert True\n")
        self.assertEqual(e.cm("check", "--root", e.src, "--sync", "--complete", "--spec-ready")[0], 0)

        # Mid-development Gate 4 ambiguity pops up!
        self.assertEqual(
            e.pm("add", "--id", "Q_MID", "--kind", "question", "--gate", "4", "--slice", "S1", "--title", "Drain or kill on cancel?")[0],
            0,
        )
        e.pm("link", "--id", "Q_MID", "--to", "node:run_job")

        # Both brief and status highlight open question, and Gate 5 is FROZEN
        self.assertIn("Q_MID", e.pm("status")[1])
        self.assertIn("open_questions=1", e.cm("brief")[1])
        rc_frz, out_frz = e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.src)
        self.assertEqual(rc_frz, 1, out_frz)
        self.assertIn("Q_MID", out_frz)

        # User answers -> slice S1 locks at Gate 5!
        self.assertEqual(e.pm("answer", "--id", "Q_MID", "--answer", "drain current step then stop", "--quote", "let it drain")[0], 0)
        self.assertEqual(e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.src)[0], 0)

        # Later during S2, a retroactive contradiction forces reopening S1!
        rc_ro, out_ro = e.pm("reopen", "--slice", "S1", "--to", "3.5", "--reason", "Q_RETRO: multi-workspace isolation needed")
        self.assertEqual(rc_ro, 0, out_ro)
        # Whole-project advance --to 5 MUST refuse while reopened slice S1 is at 3.5!
        rc_all, out_all = e.pm("advance", "--to", "5", "--root", e.src)
        self.assertEqual(rc_all, 1, out_all)
        self.assertIn("S1", out_all)

        # Reopen is real: slice approval reset + nodes back to planned -> re-approve, re-sync, re-advance 4 -> 5
        self.assertNotEqual(e.pm("advance", "--to", "4", "--slice", "S1", "--root", e.src)[0], 0)
        e.pm("approve", "--id", "S1", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "4", "--slice", "S1", "--root", e.src)[0], 0)
        self.assertNotEqual(e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.src)[0], 0)
        self.assertEqual(e.cm("check", "--root", e.src, "--sync", "--complete", "--spec-ready")[0], 0)
        self.assertEqual(e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.src)[0], 0)
        self.assertEqual(e.pm("advance", "--to", "5", "--root", e.src)[0], 0)
        md = os.path.join(e.d, "BRIEF_PLAN.md")
        self.assertEqual(e.pm("export-md", "--out", md)[0], 0)
        with open(md, encoding="utf-8") as fh:
            txt = fh.read()
        self.assertIn("Q_MID", txt)
        self.assertIn("drain current step then stop", txt)


if __name__ == "__main__":
    unittest.main()
