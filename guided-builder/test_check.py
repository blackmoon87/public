#!/usr/bin/env python3
"""Checker false-alarm tests (2026-12-20 mini-test findings).

Default check: test-file functions and entry points (main, do_GET)
are not problems; a real orphan and an unmapped production function
still flag, at any project size. --strict flags tests/entry too.
"""
import json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CODEMAP = os.path.join(HERE, "codemap.py")

def run(*args):
    r = subprocess.run([sys.executable, CODEMAP, *args],
                       capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr

def main():
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, "app.py"), "w").write(
            "def helper(x):\n    return x + 1\n\n"
            "def main():\n    return helper(1)\n\n"
            "class H:\n    def do_GET(self):\n        return helper(2)\n\n"
            "def dead_code(y):\n    return y\n")
        open(os.path.join(d, "test_app.py"), "w").write(
            "def run_tests():\n    assert helper(1) == 2\n")
        db = os.path.join(d, "map.db")
        batch = {"functions": [
            {"name": "helper", "file": "app.py", "inputs": "x", "outputs": "int"},
            {"name": "main", "file": "app.py", "inputs": "", "outputs": "int"},
            {"name": "do_GET", "file": "app.py", "inputs": "", "outputs": "int"},
            {"name": "dead_code", "file": "app.py", "inputs": "y", "outputs": "int"}],
            "calls": [{"caller": "main", "callee": "helper"},
                      {"caller": "do_GET", "callee": "helper"}]}
        jf = os.path.join(d, "map.json"); json.dump(batch, open(jf, "w"))
        rc, out = run("import", "--db", db, "--file", jf); assert rc == 0, out

        rc, out = run("check", "--db", db, "--root", d)
        assert rc == 1 and "ORPHAN: dead_code" in out, out          # real orphan flags
        assert "run_tests" not in out, out                          # test fn: no alarm
        assert "ORPHAN: main" not in out and "ORPHAN: do_GET" not in out, out

        rc, out = run("check", "--db", db, "--root", d, "--strict")
        assert "run_tests" in out and "ORPHAN: main" in out, out    # strict = raw list

        # unmapped production function still flags in default mode
        open(os.path.join(d, "app.py"), "a").write(
            "\ndef sneaky(z):\n    return z\n")
        rc, out = run("check", "--db", db, "--root", d)
        assert "IN CODE, NOT IN MAP: sneaky" in out, out
    print("ALL PASS")

if __name__ == "__main__":
    main()
