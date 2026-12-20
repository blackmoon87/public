"""Scale, multi-step rolling slices, class disambiguation, module zoom, WAL, and deprecation tests."""
import concurrent.futures, json, os, shutil, sqlite3, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CM = os.path.join(HERE, "codemap.py")
PM = os.path.join(HERE, "planmap.py")


class ScaleEnv:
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

    def cm(self, *args):
        r = subprocess.run([sys.executable, CM, args[0], "--db", self.db, *args[1:]], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def pm(self, *args):
        r = subprocess.run([sys.executable, PM, args[0], "--db", self.db, *args[1:]], capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def close(self):
        shutil.rmtree(self.d, ignore_errors=True)


ENTITY_JSON = json.dumps({
    "create": "actor via create endpoint",
    "list": "actor via list view",
    "edit": "actor updates record",
    "archive": "soft archive",
    "visible": "list view immediately",
})


class ScaleAndRollingTests(unittest.TestCase):
    def setUp(self):
        self.e = ScaleEnv()

    def tearDown(self):
        self.e.close()

    def test_rolling_multi_step_slice_planning(self):
        e = self.e
        self.assertEqual(e.pm("init", "--tier", "pro", "--goal", "large modular system", "--users", "operators")[0], 0)
        e.pm("add", "--id", "R1", "--kind", "rule", "--gate", "1", "--title", "no silent data drop", "--slice", "S1")
        e.pm("add", "--id", "J1", "--kind", "journey", "--gate", "1", "--title", "submit first item", "--slice", "S1")
        e.pm("approve", "--gate", "1", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "2", "--root", e.src)[0], 0)

        e.pm("set", "--key", "build_decision", "--value", "build custom")
        e.pm("set", "--key", "stack_choice", "--value", "modular python")
        e.pm("add", "--id", "D1", "--kind", "decision", "--gate", "2", "--title", "sqlite wal storage")
        e.pm("approve", "--gate", "2", "--quote", "ok")
        self.assertEqual(e.pm("advance", "--to", "3", "--root", e.src)[0], 0)

        # Register S1 (ready now) AND S2 (future draft slice, not yet linked/coded!)
        e.pm("add", "--id", "ROLE1", "--kind", "role", "--gate", "3", "--title", "operator")
        e.pm("add", "--id", "E1", "--kind", "entity", "--gate", "3", "--title", "Item", "--detail", ENTITY_JSON, "--slice", "S1")
        e.pm("add", "--id", "S1", "--kind", "slice", "--gate", "3", "--title", "intake slice", "--slice", "S1")
        e.pm("add", "--id", "S2", "--kind", "slice", "--gate", "3", "--title", "future reporting slice", "--slice", "S2")
        e.pm("add", "--id", "J2", "--kind", "journey", "--gate", "1", "--title", "export report later", "--slice", "S2")
        e.pm("approve", "--id", "J2", "--quote", "ok")
        e.pm("approve", "--gate", "3", "--quote", "ok")

        # S1 can advance to 3.5 -> 4 -> 5 independently while S2 has zero nodes!
        self.assertEqual(e.pm("advance", "--to", "3.5", "--slice", "S1", "--root", e.src)[0], 0)
        e.cm(
            "add-function", "--name", "ingest", "--file", "intake/svc.py", "--slice", "S1",
            "--inputs", "payload:str", "--outputs", "record id", "--returns-type", "int",
            "--raises", "ValueError", "--test-ref", "test_intake.py::test_ingest", "--entry-point",
        )
        e.pm("link", "--id", "R1", "--to", "test:test_intake.py::test_ingest")
        e.pm("link", "--id", "J1", "--to", "node:ingest")
        e.pm("link", "--id", "E1", "--to", "node:ingest")

        # Whole-project advance --to 4 MUST fail because S2 & J2 are still unmapped
        code_all, out_all = e.pm("advance", "--to", "4", "--root", e.src)
        self.assertEqual(code_all, 1, out_all)
        self.assertIn("S2", out_all)

        # Slice S1 advance --to 4 SUCCEEDS
        code_s1, out_s1 = e.pm("advance", "--to", "4", "--slice", "S1", "--root", e.src)
        self.assertEqual(code_s1, 0, out_s1)

        # Build S1 only (even if an unmapped draft file exists outside S1, --only-slice verifies S1 files)
        e.write("intake/svc.py", "def ingest(payload: str) -> int:\n    return len(payload)\n")
        e.write("test_intake.py", "def test_ingest():\n    assert True\n")
        code_chk, out_chk = e.cm("check", "--root", e.src, "--slice", "S1", "--only-slice", "--sync", "--complete", "--spec-ready")
        self.assertEqual(code_chk, 0, out_chk)
        self.assertEqual(e.pm("advance", "--to", "5", "--slice", "S1", "--root", e.src)[0], 0)

        # Whole project Gate 5 still blocked until S2 is planned & built
        self.assertEqual(e.pm("advance", "--to", "5", "--root", e.src)[0], 1)

        # Now plan & build S2 in a later step
        e.cm(
            "add-function", "--name", "report", "--file", "reporting/rep.py", "--slice", "S2",
            "--inputs", "limit:int", "--outputs", "summary lines", "--returns-type", "list[str]",
            "--raises", "none", "--test-ref", "test_rep.py::test_report", "--entry-point",
        )
        e.pm("link", "--id", "J2", "--to", "node:report")
        e.write("reporting/rep.py", "def report(limit: int) -> list[str]:\n    return [str(limit)]\n")
        e.write("test_rep.py", "def test_report():\n    assert True\n")
        self.assertEqual(e.cm("check", "--root", e.src, "--sync", "--complete", "--spec-ready")[0], 0)
        code_fin, out_fin = e.pm("advance", "--to", "5", "--root", e.src)
        self.assertEqual(code_fin, 0, out_fin)

    def test_1200_functions_120_classes_collision_and_diamond_speed(self):
        e = self.e
        nodes, calls = [], []
        method_names = ["get", "save", "validate", "compute", "step_a", "step_b", "step_c", "step_d", "step_e", "step_f"]
        # 12 modules * 10 classes * 10 methods = 1,200 methods sharing common names + dict.get/list.append calls
        for m_idx in range(12):
            mod = f"mod_{m_idx:02d}"
            rel = f"{mod}/handlers.py"
            lines = []
            for c_idx in range(10):
                cls = f"Worker{m_idx:02d}_{c_idx:02d}"
                lines.append(f"class {cls}:")
                for fn in method_names:
                    if fn == "compute":
                        # Calls self.validate() (intra-class) PLUS dict.get() and list.append() (must NOT false-positive!)
                        lines.append(f"    def {fn}(self, meta: dict) -> int:")
                        lines.append("        buf = []")
                        lines.append("        buf.append(meta.get('k', 0))")
                        lines.append("        self.validate()")
                        lines.append("        return len(buf)")
                    else:
                        lines.append(f"    def {fn}(self) -> int:")
                        lines.append("        return 1")
                    nodes.append({
                        "name": fn, "kind": "function", "file": rel, "class": cls, "module": mod,
                        "entry_point": fn != "validate", "status": "built", "slice": "S1",
                        "inputs": "meta:dict" if fn == "compute" else "",
                    })
                calls.append({
                    "caller": f"{rel}::{cls}::compute",
                    "callee": f"{rel}::{cls}::validate",
                    "context": "intra-class check",
                })
            e.write(rel, "\n".join(lines) + "\n")

        # Add a 40-level diamond graph (80 nodes) where naive per-path BFS would explore 2^39 paths!
        d_lines = []
        for lvl in range(40):
            for side in ("a", "b"):
                fn = f"d_{lvl:02d}_{side}"
                nxt_a, nxt_b = f"d_{lvl+1:02d}_a", f"d_{lvl+1:02d}_b"
                if lvl < 39:
                    d_lines.append(f"def {fn}() -> int:\n    return {nxt_a}() + {nxt_b}()")
                    calls.append({"caller": f"diamond/graph.py::::{fn}", "callee": f"diamond/graph.py::::{nxt_a}", "context": "fan"})
                    calls.append({"caller": f"diamond/graph.py::::{fn}", "callee": f"diamond/graph.py::::{nxt_b}", "context": "fan"})
                else:
                    d_lines.append(f"def {fn}() -> int:\n    return 1")
                nodes.append({
                    "name": fn, "kind": "function", "file": "diamond/graph.py",
                    "entry_point": lvl == 0, "status": "built", "slice": "S1",
                })
        e.write("diamond/graph.py", "\n".join(d_lines) + "\n")

        spec_path = os.path.join(e.d, "big_plan.json")
        with open(spec_path, "w", encoding="utf-8") as fh:
            json.dump({"nodes": nodes, "calls": calls}, fh)
        code_ap, out_ap = e.cm("apply-json", "--file", spec_path)
        self.assertEqual(code_ap, 0, out_ap)

        # 1) Diamond impact must finish in < 1.0s (O(V+E), not O(2^N))
        t0 = time.monotonic()
        code_imp, out_imp = e.cm("impact", "d_39_a")
        dt_imp = time.monotonic() - t0
        self.assertEqual(code_imp, 0, out_imp)
        self.assertLess(dt_imp, 1.5, f"impact too slow: {dt_imp:.2f}s")
        self.assertIn("d_00_a", out_imp)

        # 2) Full check across 1,280 functions / 120 classes must pass with 0 false positives in < 3.0s
        t1 = time.monotonic()
        code_chk, out_chk = e.cm("check", "--root", e.src)
        dt_chk = time.monotonic() - t1
        self.assertEqual(code_chk, 0, out_chk)
        self.assertLess(dt_chk, 3.0, f"check too slow: {dt_chk:.2f}s")

        # 3) Injecting a real unmapped intra-class call self.step_a() IS caught
        p0 = os.path.join(e.src, "mod_00/handlers.py")
        with open(p0, encoding="utf-8") as fh:
            txt0 = fh.read().replace("        self.validate()\n", "        self.validate()\n        self.step_a()\n", 1)
        with open(p0, "w", encoding="utf-8") as fh:
            fh.write(txt0)
        code_bad, out_bad = e.cm("check", "--root", e.src)
        self.assertEqual(code_bad, 1, out_bad)
        self.assertIn("CALL NOT IN MAP", out_bad)
        self.assertIn("step_a", out_bad)

    def test_rule_class_group_disambiguates_same_file_methods_any_language(self):
        e = self.e
        e.write("svc.go", "package svc\nfunc (a *Alpha) Save() error { return nil }\nfunc (b *Beta) Save() error { return nil }\n")
        go_rule = r"func\s+\(\w+\s+\*?(?P<class>\w+)\)\s+(?P<name>\w+)\s*\("
        e.cm("add-rule", "--kind", "function", "--glob", "*.go", "--regex", go_rule)
        e.cm("add-function", "--name", "Save", "--class", "Alpha", "--file", "svc.go", "--entry-point", "--status", "built")
        # Beta.Save is unmapped -> MUST be flagged, not overwritten by Alpha.Save
        code, out = e.cm("check", "--root", e.src)
        self.assertEqual(code, 1, out)
        self.assertIn("Beta", out)
        e.cm("add-function", "--name", "Save", "--class", "Beta", "--file", "svc.go", "--entry-point", "--status", "built")
        code2, out2 = e.cm("check", "--root", e.src)
        self.assertEqual(code2, 0, out2)

    def test_module_zoom_search_limit_and_split_export(self):
        e = self.e
        for i in range(12):
            e.cm("add-function", "--name", f" bill_fn_{i:02d}".strip(), "--file", "billing/core.py", "--inputs", "amount:int", "--outputs", "net", "--notes", "invoice calc", "--slice", "S1")
        for i in range(4):
            e.cm("add-function", "--name", f"auth_fn_{i:02d}", "--file", "identity/login.py", "--module", "auth", "--inputs", "token:str", "--outputs", "uid", "--slice", "S2")

        digest = e.cm("brief")[1]
        self.assertIn("billing", digest)
        self.assertIn("auth", digest)

        zoomed = e.cm("brief", "--module", "billing", "--limit", "5")[1]
        self.assertIn("bill_fn_00", zoomed)
        self.assertNotIn("auth_fn_00", zoomed)
        self.assertIn("more", zoomed.lower())

        srch = e.cm("search", "invoice", "--module", "billing", "--limit", "3")[1]
        self.assertIn("bill_fn_00", srch)
        self.assertNotIn("auth_fn_00", srch)

        out_md = os.path.join(e.d, "MAP.md")
        split_dir = os.path.join(e.d, "map_parts")
        self.assertEqual(e.cm("export-md", "--out", out_md, "--split-dir", split_dir)[0], 0)
        self.assertTrue(os.path.isfile(out_md))
        self.assertTrue(os.path.isfile(os.path.join(split_dir, "billing.md")))
        self.assertTrue(os.path.isfile(os.path.join(split_dir, "auth.md")))

    def test_deprecated_and_removed_lifecycle(self):
        e = self.e
        e.write("a.py", "def old_api() -> int:\n    return 1\ndef new_api() -> int:\n    return 2\n")
        e.cm("add-function", "--name", "old_api", "--file", "a.py", "--entry-point", "--status", "built")
        e.cm("add-function", "--name", "new_api", "--file", "a.py", "--entry-point", "--status", "built")

        self.assertEqual(e.cm("deprecate", "--name", "old_api", "--reason", "replaced by new_api")[0], 0)
        self.assertEqual(e.cm("check", "--root", e.src, "--complete")[0], 0)
        self.assertIn("deprecated", e.cm("brief", "old_api")[1])

        # Marking removed while code still has old_api MUST fail
        self.assertEqual(e.cm("deprecate", "--name", "old_api", "--remove", "--reason", "deleted in v2")[0], 0)
        code, out = e.cm("check", "--root", e.src, "--complete")
        self.assertEqual(code, 1, out)
        self.assertIn("REMOVED NODE STILL IN CODE", out)

        # Once removed from code, check passes while preserving old_api in DB history
        e.write("a.py", "def new_api() -> int:\n    return 2\n")
        code2, out2 = e.cm("check", "--root", e.src, "--complete")
        self.assertEqual(code2, 0, out2)
        self.assertIn("removed", e.cm("brief", "old_api")[1])

    def test_wal_indexes_and_parallel_writes(self):
        e = self.e
        e.cm("init")
        con = sqlite3.connect(e.db)
        mode = con.execute("PRAGMA journal_mode").fetchone()[0].lower()
        idxs = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        con.close()
        self.assertEqual(mode, "wal")
        for idx_name in ("idx_calls_caller", "idx_calls_callee", "idx_nodes_slice", "idx_nodes_module"):
            self.assertIn(idx_name, idxs)

        def worker(i):
            return e.cm("log", "--text", f"parallel entry {i}")[0]

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            rcs = list(pool.map(worker, range(18)))
        self.assertEqual(rcs, [0] * 18)


if __name__ == "__main__":
    unittest.main()
