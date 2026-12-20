#!/usr/bin/env python3
"""Guided Builder Gate Runner — fixed mandatory core + project checks from gate.json, fail-closed.

The CORE always runs first and cannot be disabled, renamed or wrapped by gate.json:
  * planner initialized (planmap state has a tier) -> `planmap.py check-gate --to 5` (which runs the full codemap check)
  * no planner (brownfield)                        -> `codemap.py check --strict-pro --complete --spec-ready`
gate.json then adds the project's own toolchain (typecheck, lint, tests, audits). Shell wrappers (`sh -c`, ...)
are refused. Stdlib only, no shell=True. Every check's output tail is printed, PASS or FAIL.

Usage:
  python3 gate.py --config path/to/gate.json [--root path/to/project] [--db path/to/codemap.db]
gate.json schema:
  {"checks": [{"name": "tests", "argv": ["pytest", "-q"], "required": true, "timeout": 120}]}
"""
import argparse, json, os, shlex, sqlite3, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "cmd", "cmd.exe", "powershell", "pwsh", "powershell.exe", "pwsh.exe"}
SHELL_EXEC_FLAGS = {"-c", "/c", "/C", "-Command", "-command", "-EncodedCommand"}
LAUNCHERS = {"env", "nohup", "nice", "time", "command", "exec"}


def _is_shell_wrapper(argv):
    """True for `sh -c ...` directly or behind launchers like `/usr/bin/env sh -c` / `env -S 'sh -c ...'`."""
    i = 0
    while i < len(argv):
        cmd = os.path.basename(argv[i])
        if cmd in SHELLS:
            return any(a in SHELL_EXEC_FLAGS for a in argv[i + 1:])
        if cmd not in LAUNCHERS:
            return False
        i += 1
        while i < len(argv):
            tok = argv[i]
            if tok == "--":
                i += 1; break
            if cmd == "env" and "=" in tok and not tok.startswith("-"):
                i += 1; continue
            if tok in ("-u", "-n", "-C") and i + 1 < len(argv):
                i += 2; continue
            if cmd == "env" and tok == "-S" and i + 1 < len(argv):
                try:
                    parts = shlex.split(argv[i + 1])
                except ValueError:
                    return True
                return _is_shell_wrapper(parts + argv[i + 2:])
            if tok.startswith("-"):
                i += 1; continue
            break
    return False


def load_checks(config_path):
    if not os.path.isfile(config_path):
        raise ValueError(f"config not found: {config_path}")
    with open(config_path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("config root must be a JSON object")
    checks = data.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("'checks' must be a non-empty list")
    parsed, seen = [], set()
    for idx, item in enumerate(checks):
        if not isinstance(item, dict):
            raise ValueError(f"checks[{idx}] must be an object")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"checks[{idx}].name must be a non-empty string")
        name = name.strip()
        if name in seen:
            raise ValueError(f"duplicate check name: {name}")
        seen.add(name)
        argv = item.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv):
            raise ValueError(f"checks[{idx}].argv must be a non-empty list of non-empty strings")
        if _is_shell_wrapper(argv):
            raise ValueError(f"checks[{idx}] ({name}): shell wrappers like `{argv[0]} -c` are refused — list the command directly")
        required = item.get("required", True)
        if not isinstance(required, bool):
            raise ValueError(f"checks[{idx}].required must be a boolean")
        timeout = item.get("timeout", 120)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError(f"checks[{idx}].timeout must be a positive number")
        parsed.append({"name": name, "argv": argv, "required": required, "timeout": float(timeout)})
    if not any(c["required"] for c in parsed):
        raise ValueError("at least one check must have required=true")
    return parsed


def core_check(root, db):
    """The non-negotiable first check, chosen from the project's own planner state."""
    tier = ""
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        row = con.execute("SELECT value FROM state WHERE key='tier'").fetchone() if con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='state'").fetchone() else None
        con.close()
        tier = row[0] if row else ""
    except sqlite3.Error:
        tier = ""
    if tier:
        argv = [sys.executable, os.path.join(HERE, "planmap.py"), "check-gate", "--db", db, "--to", "5", "--root", root]
        return {"name": f"core: planmap check-gate --to 5 (tier={tier})", "argv": argv, "required": True, "timeout": 600.0}
    argv = [sys.executable, os.path.join(HERE, "codemap.py"), "check", "--db", db, "--root", root, "--strict-pro", "--complete", "--spec-ready"]
    return {"name": "core: codemap check --strict-pro --complete --spec-ready (no planner: brownfield mode)", "argv": argv,
            "required": True, "timeout": 600.0}


def _tail(text, limit=1200):
    text = (text or "").strip()
    return text if len(text) <= limit else "...(truncated)\n" + text[-limit:]


def run_check(check, root):
    cmd_str = " ".join(shlex.quote(x) for x in check["argv"])
    print(f"==> [{check['name']}] {'required' if check['required'] else 'optional'}: {cmd_str}")
    t0 = time.monotonic()
    try:
        res = subprocess.run(check["argv"], cwd=root, shell=False, capture_output=True, text=True, timeout=check["timeout"])
        ok, rc = res.returncode == 0, res.returncode
        output = (res.stdout or "") + (("\n" + res.stderr) if res.stderr else "")
    except subprocess.TimeoutExpired as exc:
        ok, rc = False, "timeout"
        out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        output = f"timed out after {check['timeout']}s\n{out}\n{err}"
    except (FileNotFoundError, PermissionError, OSError) as exc:
        ok, rc, output = False, "exec-error", f"{type(exc).__name__}: {exc}"
    dt = time.monotonic() - t0
    print(f"    {'PASS' if ok else ('FAIL' if check['required'] else 'WARN')} (rc={rc}, {dt:.2f}s)")
    lines = _tail(output).splitlines()
    for line in (lines if not ok else lines[-4:]):
        print(f"      {line}")
    return {"name": check["name"], "required": check["required"], "ok": ok, "rc": rc}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True, help="Path to gate.json")
    ap.add_argument("--root", default="", help="Project root (defaults to gate.json directory)")
    ap.add_argument("--db", default="", help="codemap.db path (defaults to <root>/codemap.db)")
    args = ap.parse_args()
    config_path = os.path.abspath(args.config)
    root = os.path.abspath(args.root) if args.root else os.path.dirname(config_path)
    db = os.path.abspath(args.db) if args.db else os.path.join(root, "codemap.db")
    if not os.path.isdir(root):
        print(f"GATE: ERROR — --root {root!r} is not a directory"); sys.exit(2)
    if not os.path.isfile(db):
        print(f"GATE: ERROR — no plan database at {db!r}; the core check cannot run (nothing proven)"); sys.exit(2)
    try:
        checks = load_checks(config_path)
    except (ValueError, json.JSONDecodeError, OSError) as exc:
        print(f"GATE: ERROR — invalid config: {exc}"); sys.exit(2)
    results = [run_check(c, root) for c in [core_check(root, db)] + checks]
    failed_req = [r for r in results if r["required"] and not r["ok"]]
    warn_opt = [r for r in results if not r["required"] and not r["ok"]]
    print(f"summary: {sum(r['ok'] for r in results)}/{len(results)} passed, {len(failed_req)} required failed, {len(warn_opt)} optional warned")
    if failed_req:
        print("GATE: FAIL (" + ", ".join(r["name"] for r in failed_req) + ")"); sys.exit(1)
    print("GATE: PASS")


if __name__ == "__main__":
    main()
