#!/usr/bin/env python3
"""Guided Builder code map — Ahmed's SQLite mental map (2026-12-20).

Language-agnostic: a SQLite database of every important project file and
every function — inputs, outputs, layer (frontend/backend), class, who
calls it, where its result goes, call rules/context. Pages, models and
controllers are first-class nodes. Deep call chains (A->B->C->D...) are
queryable, so the agent never loses its compass, whatever the language.

Dependencies are never mapped internally — in any ecosystem (PHP vendor/,
Node node_modules/, Rust target/ + cargo registry, Python .venv, iOS
Pods/, ...). A well-known library is recorded only as an *external
reference node*: library name, function, the inputs we pass and the
result we expect from it. Its internals are not our map's business.

Stdlib only. Usage:
  codemap.py init   --db map.db
  codemap.py add-file      --db map.db --path app/store.py --kind controller
  codemap.py add-node      --db map.db --name checkout_page --kind page --layer frontend --file app/pages.py
  codemap.py add-function  --db map.db --name place_order --file app/store.py --class OrderController \
                           --layer backend --inputs "cart_id:int, address:str" --outputs "order_id:int"
  codemap.py add-external  --db map.db --library paymentsdk --name charge_card \
                           --inputs "amount:float, card_token:str" --outputs "charge_id:str" \
                           --notes "expected: charge succeeds or raises PaymentError"
  codemap.py add-call      --db map.db --caller checkout_page --callee place_order \
                           --context "frontend calls backend for order result" --result-goes "confirmation page"
  codemap.py who-calls     --db map.db place_order
  codemap.py chain         --db map.db checkout_page [--depth 6]
  codemap.py impact        --db map.db save_order      # everything affected if it changes
  codemap.py check         --db map.db --root sample/  # scan code vs map, flag mismatches

The schema and CLI are language-neutral. `check` ships scanner adapters
for Python (AST) and Rust (fn/brace scan); other languages get their own
adapter feeding the same map — the map itself does not change.
"""
import argparse, ast, os, re, sqlite3, sys

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL,
  kind TEXT DEFAULT 'code');               -- page|controller|model|code|config
CREATE TABLE IF NOT EXISTS nodes(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL,   -- page|controller|model|function|external (library reference)
  layer TEXT DEFAULT 'backend',            -- frontend|backend|external
  file_id INTEGER REFERENCES files(id),    -- NULL for external references
  class_name TEXT DEFAULT '',
  library TEXT DEFAULT '',                 -- external only: which library provides it
  inputs TEXT DEFAULT '',                  -- external: what we pass it
  outputs TEXT DEFAULT '',                 -- external: result we expect from it
  notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS calls(
  id INTEGER PRIMARY KEY,
  caller_id INTEGER NOT NULL REFERENCES nodes(id),
  callee_id INTEGER NOT NULL REFERENCES nodes(id),
  context TEXT DEFAULT '',                 -- call rule: why/from where
  result_goes TEXT DEFAULT '',             -- where the result is used
  UNIQUE(caller_id, callee_id, context));
"""
# Dependency/build dirs are examples per ecosystem, not the rule: the rule
# is "code we did not write is never scanned or mapped internally".
EXCLUDE_DIRS = {
    "vendor",            # PHP/Composer, Go vendoring
    "node_modules",      # Node/JS
    "target",            # Rust/Cargo, Java/Maven
    ".venv", "venv", "site-packages", ".tox",   # Python
    "Pods", "DerivedData", ".build",            # iOS/Swift
    ".gradle", "build", "dist", "out",          # JVM / generic build output
    ".next", ".nuxt", "bower_components",       # JS frameworks
    ".terraform", "__pycache__", ".git",
}

def db(path):
    con = sqlite3.connect(path); con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(nodes)")}
    if "library" not in cols:  # migrate maps created before external nodes
        con.execute("ALTER TABLE nodes ADD COLUMN library TEXT DEFAULT ''")
    return con

def file_id(con, path, kind="code"):
    con.execute("INSERT OR IGNORE INTO files(path,kind) VALUES(?,?)", (path, kind))
    return con.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()[0]

def node_id(con, name, create=False, **kw):
    r = con.execute("SELECT id FROM nodes WHERE name=?", (name,)).fetchone()
    if r: return r[0]
    if not create: sys.exit(f"unknown node: {name} (add it first)")
    fid = file_id(con, kw.pop("file")) if kw.get("file") else None
    cur = con.execute(
        "INSERT INTO nodes(name,kind,layer,file_id,class_name,library,inputs,outputs,notes)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (name, kw.get("kind","function"), kw.get("layer","backend"), fid,
         kw.get("class_name",""), kw.get("library",""), kw.get("inputs",""),
         kw.get("outputs",""), kw.get("notes","")))
    return cur.lastrowid

def cmd_init(a): db(a.db).commit(); print(f"map ready: {a.db}")

def cmd_add_file(a):
    con = db(a.db); file_id(con, a.path, a.kind); con.commit(); print("file:", a.path)

def cmd_add_node(a):
    con = db(a.db)
    node_id(con, a.name, create=True, kind=a.kind, layer=a.layer, file=a.file,
            class_name=a.class_name, library=getattr(a, "library", ""),
            inputs=a.inputs, outputs=a.outputs, notes=a.notes)
    con.commit(); print("node:", a.name)

def cmd_add_external(a):
    """Record a library function as a reference: what we pass, what we
    expect back. Its internals are deliberately not mapped."""
    con = db(a.db)
    node_id(con, a.name, create=True, kind="external", layer="external",
            library=a.library, inputs=a.inputs, outputs=a.outputs, notes=a.notes)
    con.commit(); print(f"external reference: {a.library}.{a.name} (internals not mapped)")

def cmd_add_call(a):
    con = db(a.db)
    con.execute("INSERT OR IGNORE INTO calls(caller_id,callee_id,context,result_goes) VALUES(?,?,?,?)",
                (node_id(con, a.caller), node_id(con, a.callee), a.context, a.result_goes))
    con.commit(); print(f"call: {a.caller} -> {a.callee}")

def _node(con, name):
    r = con.execute("SELECT n.*, f.path FROM nodes n LEFT JOIN files f ON f.id=n.file_id"
                    " WHERE n.name=?", (name,)).fetchone()
    if not r: sys.exit(f"unknown node: {name}")
    return r

def cmd_who_calls(a):
    con = db(a.db); n = _node(con, a.name)
    where = f"library {n['library']} (external reference, internals not mapped)" \
        if n["kind"] == "external" else f"{n['class_name']} in {n['path']}"
    print(f"{n['name']} [{n['kind']}/{n['layer']}] {where}")
    print(f"  inputs: {n['inputs'] or '-'}   outputs: {n['outputs'] or '-'}")
    if n["notes"]: print(f"  notes: {n['notes']}")
    rows = con.execute("SELECT c.name, c.layer, k.context, k.result_goes FROM calls k"
                       " JOIN nodes c ON c.id=k.caller_id WHERE k.callee_id=?", (n["id"],)).fetchall()
    if not rows: print("  callers: NONE (orphan or entry point)")
    for r in rows:
        print(f"  called by {r['name']} ({r['layer']}) — {r['context']}; result -> {r['result_goes']}")

def _walk(con, start, direction, depth):
    seen, frontier = [], [(start, 0, [start])]
    while frontier:
        name, d, path = frontier.pop(0)
        if d: seen.append((d, path))
        if d >= depth: continue
        col, other = ("caller_id","callee_id") if direction=="down" else ("callee_id","caller_id")
        for r in con.execute(f"SELECT n.name FROM calls k JOIN nodes n ON n.id=k.{other}"
                             f" WHERE k.{col}=(SELECT id FROM nodes WHERE name=?)", (name,)):
            if r[0] not in path: frontier.append((r[0], d+1, path+[r[0]]))
    return seen

def cmd_chain(a):
    con = db(a.db); _node(con, a.name)
    rows = _walk(con, a.name, "down", a.depth)
    if not rows: print(f"{a.name}: calls nothing in the map"); return
    for d, path in rows: print("  " + " -> ".join(path) + f"   (depth {d})")
    print(f"max depth: {max(d for d,_ in rows)}")

def cmd_impact(a):
    con = db(a.db); _node(con, a.name)
    up = _walk(con, a.name, "up", 99)
    if not up: print(f"{a.name}: nothing depends on it in the map"); return
    print(f"If {a.name} changes, these are affected:")
    for d, path in up: print("  " + " <- ".join(path))

def scan_python(root):
    """Scanner adapter (Python/AST) — one adapter among future ones
    (Rust/PHP/JS/...), all feeding the same language-neutral map.
    Returns {function_name: {file, class, args, calls:set}} for code we
    wrote; dependency dirs (EXCLUDE_DIRS) are never entered."""
    found = {}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for fn in files:
            if not fn.endswith(".py"): continue
            path = os.path.join(dirpath, fn)
            tree = ast.parse(open(path, encoding="utf-8").read())
            def visit(node, cls=""):
                for ch in ast.iter_child_nodes(node):
                    if isinstance(ch, ast.ClassDef): visit(ch, ch.name)
                    elif isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        calls = {c.func.attr if isinstance(c.func, ast.Attribute) else
                                 getattr(c.func, "id", None)
                                 for c in ast.walk(ch) if isinstance(c, ast.Call)} - {None}
                        found[ch.name] = {"file": os.path.relpath(path, root), "class": cls,
                                          "args": [x.arg for x in ch.args.args if x.arg != "self"],
                                          "calls": calls}
                        visit(ch, cls)
                    else: visit(ch, cls)
            visit(tree)
    return found

def scan_rust(root):
    """Scanner adapter (Rust) — same map, different language. Finds
    `fn name(params)` definitions and the calls inside each body
    (plain, `crate::name(...)` and `.name(...)` forms). Dependency/build
    dirs (target/, ...) are never entered, so crate internals stay
    external references. Regex-level, not a full parser: macros and
    generics with commas in params are known limits."""
    found = {}
    fn_re = re.compile(r"\bfn\s+([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)")
    call_re = re.compile(r"([A-Za-z_]\w*)\s*(?:::|\s*\()")
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for fn in files:
            if not fn.endswith(".rs"): continue
            path = os.path.join(dirpath, fn)
            text = open(path, encoding="utf-8").read()
            for m in fn_re.finditer(text):
                name, params = m.group(1), m.group(2)
                args = []
                for part in params.split(","):
                    part = part.strip()
                    if not part or part in ("self", "&self", "&mut self"): continue
                    arg = part.split(":")[0].strip().removeprefix("mut ").strip()
                    if arg: args.append(arg)
                # body = text between the first { after the signature and
                # its matching } (brace counting)
                start = text.find("{", m.end())
                body, depth = "", 0
                if start != -1:
                    for i in range(start, len(text)):
                        if text[i] == "{": depth += 1
                        elif text[i] == "}":
                            depth -= 1
                            if depth == 0:
                                body = text[start+1:i]; break
                calls = {c for c in call_re.findall(body) if c != name}
                found[name] = {"file": os.path.relpath(path, root), "class": "",
                               "args": args, "calls": calls}
    return found

def scan_code(root):
    """All scanner adapters, merged into one language-neutral picture."""
    found = {}
    found.update(scan_python(root))
    found.update(scan_rust(root))
    return found

def cmd_check(a):
    con = db(a.db); code = scan_code(a.root); problems = []
    mapped = {r["name"]: r for r in con.execute(
        "SELECT n.*, f.path FROM nodes n LEFT JOIN files f ON f.id=n.file_id")}
    external = {n for n, m in mapped.items() if m["kind"] == "external"}
    for name, info in sorted(code.items()):
        if name not in mapped:
            problems.append(f"IN CODE, NOT IN MAP: {name}() in {info['file']} — add it or delete it")
            continue
        m = mapped[name]
        map_args = [x.split(":")[0].strip() for x in m["inputs"].split(",") if x.strip()]
        if map_args and map_args != info["args"]:
            problems.append(f"INPUTS MISMATCH: {name} map={map_args} code={info['args']}")
        map_calls = {r[0] for r in con.execute(
            "SELECT n.name FROM calls k JOIN nodes n ON n.id=k.callee_id WHERE k.caller_id=?", (m["id"],))}
        # Calls to our own functions AND to external references must be
        # mapped; calls to unknown names (builtins etc.) are ignored.
        for callee in sorted(info["calls"] & (set(code) | external) - map_calls):
            problems.append(f"CALL NOT IN MAP: {name} -> {callee}")
        for callee in sorted(map_calls - info["calls"]):
            if callee in code or callee in external:
                problems.append(f"MAP CALL MISSING IN CODE: {name} -> {callee}")
    # External references have no internals in our code — never required.
    for name in sorted(set(mapped) - set(code) - external):
        problems.append(f"IN MAP, NOT IN CODE: {name} — planned but not built, or deleted")
    for name, m in sorted(mapped.items()):
        callers = con.execute("SELECT COUNT(*) FROM calls WHERE callee_id=?", (m["id"],)).fetchone()[0]
        if callers == 0 and name in code and m["kind"] == "function":
            problems.append(f"ORPHAN: {name} has no caller in the map (entry point? mark it)")
    if problems:
        print(f"{len(problems)} mismatch(es):"); [print("  ✗", p) for p in problems]
        sys.exit(1)
    print("✓ map and code agree")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    def add(name, fn, *args):
        s = sub.add_parser(name); s.add_argument("--db", required=True)
        for x in args: s.add_argument(*x[0], **x[1])
        s.set_defaults(fn=fn)
    add("init", cmd_init)
    add("add-file", cmd_add_file, (["--path"], {"required": True}), (["--kind"], {"default": "code"}))
    for nm in ("add-node", "add-function"):
        add(nm, cmd_add_node, (["--name"], {"required": True}),
            (["--kind"], {"default": "function" if nm == "add-function" else "page"}),
            (["--layer"], {"default": "backend"}), (["--file"], {}),
            (["--class", "--class-name"], {"dest": "class_name", "default": ""}),
            (["--inputs"], {"default": ""}), (["--outputs"], {"default": ""}),
            (["--notes"], {"default": ""}))
    for nm in ("add-external", "add-reference"):
        add(nm, cmd_add_external, (["--library"], {"required": True}),
            (["--name"], {"required": True}),
            (["--inputs"], {"default": ""}), (["--outputs"], {"default": ""}),
            (["--notes"], {"default": ""}))
    add("add-call", cmd_add_call, (["--caller"], {"required": True}),
        (["--callee"], {"required": True}), (["--context"], {"default": ""}),
        (["--result-goes"], {"default": ""}))
    for nm, fn in (("who-calls", cmd_who_calls), ("impact", cmd_impact)):
        add(nm, fn, (["name"], {}))
    add("chain", cmd_chain, (["name"], {}), (["--depth"], {"type": int, "default": 6}))
    add("check", cmd_check, (["--root"], {"required": True}))
    a = p.parse_args(); a.fn(a)

if __name__ == "__main__":
    main()
