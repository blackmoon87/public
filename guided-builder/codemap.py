#!/usr/bin/env python3
"""Guided Builder code map v3.2 — language-neutral, domain-neutral SQLite plan (scales to 1,000+ functions).

The map is written from the plan BEFORE code (nodes start `planned`, flip to `built`, and may later be
marked `deprecated` or `removed` during refactoring). Supports modules, rolling slices, fast search,
split markdown exports, WAL concurrency, and fail-closed verification via `codemap_verify.py`.

Stdlib only. Commands:
  init | add-file | add-node | add-function | add-external | add-call | apply-json
  add-rule | add-ignore | add-anchor | mark-built | deprecate | set-state | log
  who-calls | chain | impact | brief | search | export-md | check
"""
import argparse, datetime, fnmatch, json, os, re, sqlite3, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codemap_team, codemap_verify

NODE_STATUSES = ("planned", "built", "deprecated", "removed")
EDGE_KINDS = ("call", "entry", "reads", "writes")
NON_CODE_KINDS = {"external", "table", "route", "entry", "command", "job", "component", "test"}
ENTRY_KINDS = ("route", "entry", "command", "job")
GENERIC_CONTEXT = {"", "code call", "planned", "todo", "tbd"}
BARE_PLACEHOLDERS = {"any", "unknown", "object", "dict", "list", "set", "tuple", "result", "data", "ok", "todo", "tbd", "misc", "stuff",
                     "val", "value", "n/a", "na", "?", "-", "...", "later", "tba", "none yet", "whatever"}
# Dependency/tool dirs are skipped at any depth; generic output names only at the project root (nested ones are scanned).
EXCLUDE_ANY_DEPTH = {"node_modules", ".venv", "venv", "site-packages", ".tox", "Pods", "DerivedData", ".build", ".gradle", ".next", ".nuxt",
                     "bower_components", ".terraform", "__pycache__", ".git"}
EXCLUDE_ROOT_ONLY = {"vendor", "target", "build", "dist", "out", "backups"}
EXCLUDE_DIRS = EXCLUDE_ANY_DEPTH | EXCLUDE_ROOT_ONLY
CODE_EXT = set("py rs js mjs cjs ts tsx jsx vue svelte php rb go java kt kts swift c cc cpp h hpp cs lua sh bash zsh sql pl r scala "
               "dart ex exs erl clj hs ml fs groovy ps1 bat zig jl nim cr mm m vb f90 f95 elm rkt scm".split())
DOC_EXT = {"md", "markdown", "txt", "rst", "adoc", "org", "csv", "log"}
# Common test-file conventions across languages; projects add more with `add-test-glob`.
DEFAULT_TEST_GLOBS = ("test_*.py", "*_test.py", "*_test.go", "*.test.js", "*.spec.js", "*.test.ts", "*.spec.ts", "*.test.tsx",
                      "*.spec.tsx", "*.test.jsx", "*.spec.jsx", "*.test.mjs", "*Test.java", "*Tests.java", "*Test.kt", "*Tests.cs",
                      "*_spec.rb", "*_test.rb", "*Test.php", "*_test.exs", "*_test.dart", "*Tests.swift", "*_test.rs")
RESERVED_STATE_HINT = "reserved planner key: change it only through planmap.py (init/set --key tier/approve/advance/reopen)"


def _reserved_key(key):
    k = (key or "").strip()
    return k in ("gate", "tier") or k.endswith("_approved_at") or k.startswith("slice:")


def _broad_glob(glob):
    """True for ignore globs that would hide every file of a code extension (or everything)."""
    g = (glob or "").strip().replace("\\", "/")
    parts = [p for p in g.split("/") if p]
    if not parts or all(p in ("*", "**") for p in parts):
        return True
    prefix_wild = all(p in ("*", "**") for p in parts[:-1])
    last = parts[-1]
    if prefix_wild and (last in ("*", "**", "*.*") or (last.startswith(("*", "?", "[")) and "." in last
                        and any(fnmatch.fnmatch(f"a.{ext}", last.lower()) for ext in CODE_EXT))):
        return True
    return False

SCHEMA = """
CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, kind TEXT DEFAULT 'code');
CREATE TABLE IF NOT EXISTS nodes(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, qname TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL, layer TEXT DEFAULT 'backend', file_id INTEGER REFERENCES files(id),
  class_name TEXT DEFAULT '', module TEXT DEFAULT '', library TEXT DEFAULT '',
  inputs TEXT DEFAULT '', outputs TEXT DEFAULT '', notes TEXT DEFAULT '',
  entry_point INTEGER DEFAULT 0, auth_role TEXT DEFAULT '', tx_boundary TEXT DEFAULT '', test_ref TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'built', slice TEXT DEFAULT '', helper INTEGER DEFAULT 0,
  raises TEXT DEFAULT '', pre TEXT DEFAULT '', post TEXT DEFAULT '', returns_type TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS calls(
  id INTEGER PRIMARY KEY, caller_id INTEGER NOT NULL REFERENCES nodes(id), callee_id INTEGER NOT NULL REFERENCES nodes(id),
  context TEXT DEFAULT '', result_goes TEXT DEFAULT '', edge_kind TEXT NOT NULL DEFAULT 'call',
  UNIQUE(caller_id, callee_id, context));
CREATE TABLE IF NOT EXISTS anchors(id INTEGER PRIMARY KEY, node_id INTEGER NOT NULL REFERENCES nodes(id), file TEXT NOT NULL,
  regex TEXT NOT NULL, min_count INTEGER DEFAULT 1, UNIQUE(node_id, file, regex));
CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, kind TEXT NOT NULL, glob TEXT NOT NULL, regex TEXT NOT NULL, UNIQUE(kind, glob, regex));
CREATE TABLE IF NOT EXISTS ignores(id INTEGER PRIMARY KEY, glob TEXT UNIQUE NOT NULL, reason TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS test_globs(id INTEGER PRIMARY KEY, glob TEXT UNIQUE NOT NULL, reason TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY, ts TEXT NOT NULL, text TEXT NOT NULL);
"""

INDEX_SQL = """
CREATE INDEX IF NOT EXISTS idx_nodes_name ON nodes(name);
CREATE INDEX IF NOT EXISTS idx_nodes_slice ON nodes(slice);
CREATE INDEX IF NOT EXISTS idx_nodes_module ON nodes(module);
CREATE INDEX IF NOT EXISTS idx_nodes_file ON nodes(file_id);
CREATE INDEX IF NOT EXISTS idx_nodes_status ON nodes(status);
CREATE INDEX IF NOT EXISTS idx_calls_caller ON calls(caller_id);
CREATE INDEX IF NOT EXISTS idx_calls_callee ON calls(callee_id);
CREATE INDEX IF NOT EXISTS idx_anchors_node ON anchors(node_id);
"""


def _derive_module(file_path="", explicit=""):
    if (explicit or "").strip():
        return explicit.strip()
    norm = (file_path or "").replace("\\", "/").lstrip("./")
    return norm.split("/", 1)[0] if "/" in norm else ""


def _split_params(text):
    raw = (text or "").strip()
    if not raw or raw.lower() == "none":
        return []
    parts, buf, depth = [], [], 0
    for ch in raw:
        if ch in "[(":
            depth += 1
        elif ch in "])" and depth > 0:
            depth -= 1
        if ch == "," and depth == 0:
            if "".join(buf).strip():
                parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf).strip())
    out = []
    for p in parts:
        name, sep, typ = p.partition(":")
        out.append((name.strip(), typ.strip() if sep else ""))
    return out


def _norm_type(t):
    s = re.sub(r"\s+", "", (t or "").strip())
    if not s:
        return ""
    s = re.sub(r"\b(?:typing|builtins|decimal|collections\.abc|datetime)\.", "", s)
    if s.startswith("Optional[") and s.endswith("]"):
        depth, balanced = 0, True
        for ch in s[9:-1]:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth < 0:
                    balanced = False
                    break
        if balanced and depth == 0:
            s = f"{s[9:-1]}|None"
    parts, buf, depth = [], [], 0
    for ch in s:
        if ch in "[(":
            depth += 1
        elif ch in "])" and depth > 0:
            depth -= 1
        if ch == "|" and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return "|".join(sorted(p for p in parts if p)) if len(parts) > 1 else s


def _is_placeholder(val, context_mode=False):
    low = re.sub(r"\b(?:typing|builtins|t)\.", "", (val or "").strip().lower()).strip(" .;:")
    if not low:
        return True
    if re.search(r"\b(?:todo|tbd|fixme|xxx|placeholder)\b", low):
        return True
    parts = [p.strip() for p in re.split(r"[|]", low) if p.strip()]
    if any(p in BARE_PLACEHOLDERS for p in parts) or low in BARE_PLACEHOLDERS:
        return True
    return context_mode and low in GENERIC_CONTEXT


def _is_comment_line(line):
    s = line.strip()
    return not s or s.startswith(("#", "//", "--", ";", "/*", "*", "<!--", "%", "'"))


def _find_test_definition(path, rel, ident):
    """Python: a real def (optionally Class.method / Class::method). Other languages: the name/phrase on a non-comment line."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    if rel.endswith(".py"):
        import ast
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError:
            return f"cannot parse '{rel}'"
        bits = re.split(r"::|\.", ident)
        fn, cls = bits[-1], (bits[-2] if len(bits) > 1 else "")
        scopes = [tree] if not cls else [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == cls]
        for scope in scopes:
            for n in ast.walk(scope):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == fn:
                    return ""
        return f"no test function '{ident}' defined in '{rel}'"
    pat = re.compile(r"(?<![\w])" + re.escape(ident) + r"(?![\w])")
    if any(pat.search(line) and not _is_comment_line(line) for line in text.splitlines()):
        return ""
    return f"test '{ident}' not found on a code line in '{rel}'"


def _check_test_ref(root, ref, require_exists):
    raw = (ref or "").strip()
    if "::" not in raw:
        return f"bad format '{raw}' (expected path::test_name)"
    rel, _, ident = raw.partition("::")
    rel, ident = rel.strip(), ident.strip()
    if not rel or not ident:
        return f"bad format '{raw}' (expected path::test_name)"
    if not require_exists:
        return ""
    path = os.path.join(root, rel)
    if not os.path.isfile(path):
        return f"file not found '{rel}'"
    try:
        return _find_test_definition(path, rel, ident)
    except (OSError, UnicodeDecodeError):
        return f"cannot read '{rel}'"


def make_qname(name, file_path="", class_name="", kind="function", library=""):
    if kind == "external":
        return f"ext:{library}:{name}" if library else f"ext::{name}"
    return f"{file_path}::{class_name}::{name}" if (file_path or class_name) else name


def db(path):
    con = sqlite3.connect(path, timeout=5.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=5000")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(nodes)")}
    migrations = (
        ("library", "ALTER TABLE nodes ADD COLUMN library TEXT DEFAULT ''"),
        ("qname", "ALTER TABLE nodes ADD COLUMN qname TEXT DEFAULT ''"),
        ("module", "ALTER TABLE nodes ADD COLUMN module TEXT DEFAULT ''"),
        ("entry_point", "ALTER TABLE nodes ADD COLUMN entry_point INTEGER DEFAULT 0"),
        ("auth_role", "ALTER TABLE nodes ADD COLUMN auth_role TEXT DEFAULT ''"),
        ("tx_boundary", "ALTER TABLE nodes ADD COLUMN tx_boundary TEXT DEFAULT ''"),
        ("test_ref", "ALTER TABLE nodes ADD COLUMN test_ref TEXT DEFAULT ''"),
        ("status", "ALTER TABLE nodes ADD COLUMN status TEXT NOT NULL DEFAULT 'built'"),
        ("slice", "ALTER TABLE nodes ADD COLUMN slice TEXT DEFAULT ''"),
        ("helper", "ALTER TABLE nodes ADD COLUMN helper INTEGER DEFAULT 0"),
        ("raises", "ALTER TABLE nodes ADD COLUMN raises TEXT DEFAULT ''"),
        ("pre", "ALTER TABLE nodes ADD COLUMN pre TEXT DEFAULT ''"),
        ("post", "ALTER TABLE nodes ADD COLUMN post TEXT DEFAULT ''"),
        ("returns_type", "ALTER TABLE nodes ADD COLUMN returns_type TEXT DEFAULT ''"),
    )
    for col, sql in migrations:
        if col not in cols:
            con.execute(sql)
    ccols = {r[1] for r in con.execute("PRAGMA table_info(calls)")}
    if "edge_kind" not in ccols:
        con.execute("ALTER TABLE calls ADD COLUMN edge_kind TEXT NOT NULL DEFAULT 'call'")
    con.executescript(INDEX_SQL)
    for r in con.execute(
        "SELECT n.id, n.name, n.kind, n.class_name, n.library, n.module, COALESCE(f.path,'') AS path "
        "FROM nodes n LEFT JOIN files f ON f.id=n.file_id "
        "WHERE n.qname='' OR n.qname IS NULL OR (n.module='' AND f.path LIKE '%/%')"
    ).fetchall():
        qn = make_qname(r["name"], r["path"], r["class_name"], r["kind"], r["library"])
        mod = r["module"] or _derive_module(r["path"])
        con.execute("UPDATE nodes SET qname=?, module=? WHERE id=?", (qn, mod, r["id"]))
    return con


def file_id(con, path, kind="code"):
    con.execute("INSERT INTO files(path,kind) VALUES(?,?) ON CONFLICT(path) DO UPDATE SET kind=excluded.kind", (path, kind))
    return con.execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()[0]


def resolve_node_row(con, ref):
    r = con.execute("SELECT n.*, f.path FROM nodes n LEFT JOIN files f ON f.id=n.file_id WHERE n.qname=?", (ref,)).fetchone()
    if r:
        return r
    rows = con.execute("SELECT n.*, f.path FROM nodes n LEFT JOIN files f ON f.id=n.file_id WHERE n.name=?", (ref,)).fetchall()
    if len(rows) == 1:
        return rows[0]
    if rows:
        sys.exit(f"ambiguous node '{ref}'; use qualified name: " + ", ".join(x["qname"] for x in rows[:8]))
    return None


def node_id(con, ref):
    r = resolve_node_row(con, ref)
    if not r:
        sys.exit(f"unknown node: {ref} (add it first)")
    return r["id"]


def upsert_node(con, name, kind="function", layer="backend", file_path="", class_name="", library="", inputs="", outputs="", notes="",
                entry_point=0, auth_role="", tx_boundary="", test_ref="", status="planned", slice_="", helper=0,
                raises="", pre="", post="", returns_type="", module=""):
    if status not in NODE_STATUSES:
        sys.exit(f"status must be one of: {', '.join(NODE_STATUSES)}")
    fid = file_id(con, file_path) if file_path else None
    qn = make_qname(name, file_path, class_name, kind, library)
    mod = _derive_module(file_path, module)
    con.execute(
        """INSERT INTO nodes(name,qname,kind,layer,file_id,class_name,module,library,inputs,outputs,notes,entry_point,auth_role,tx_boundary,test_ref,status,slice,helper,raises,pre,post,returns_type)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(qname) DO UPDATE SET kind=excluded.kind, layer=excluded.layer, file_id=excluded.file_id, class_name=excluded.class_name,
             module=CASE WHEN excluded.module<>'' THEN excluded.module ELSE nodes.module END,
             library=excluded.library, inputs=excluded.inputs, outputs=excluded.outputs, notes=excluded.notes, entry_point=excluded.entry_point,
             auth_role=excluded.auth_role, tx_boundary=excluded.tx_boundary, test_ref=excluded.test_ref, slice=excluded.slice, helper=excluded.helper,
             raises=excluded.raises, pre=excluded.pre, post=excluded.post, returns_type=excluded.returns_type,
             status=CASE WHEN nodes.status='built' AND excluded.status='planned' THEN 'built' ELSE excluded.status END""",
        (name, qn, kind, layer, fid, class_name, mod, library, inputs, outputs, notes, 1 if entry_point else 0, auth_role, tx_boundary, test_ref,
         status, slice_, 1 if helper else 0, raises, pre, post, returns_type),
    )
    return con.execute("SELECT id FROM nodes WHERE qname=?", (qn,)).fetchone()[0], qn


def _edge(con, caller_id, callee_id, context="", result_goes="", edge_kind="call"):
    if edge_kind not in EDGE_KINDS:
        sys.exit(f"edge_kind must be one of: {', '.join(EDGE_KINDS)}")
    if edge_kind == "call" and context == "entry -> handler":
        edge_kind = "entry"
    con.execute("INSERT OR IGNORE INTO calls(caller_id,callee_id,context,result_goes,edge_kind) VALUES(?,?,?,?,?)",
                (caller_id, callee_id, context, result_goes, edge_kind))


def _anchor_problem(file, regex):
    """Evidence must live in source (not docs) and the pattern must say something specific."""
    ext = os.path.splitext(file or "")[1].lower().lstrip(".")
    if not file or ext in DOC_EXT:
        return f"anchor file '{file}' is documentation, not source evidence"
    try:
        cre = re.compile(regex)
    except re.error as e:
        return f"bad anchor regex {regex!r}: {e}"
    if cre.search("") is not None:
        return f"anchor regex {regex!r} matches the empty string (proves nothing)"
    if not re.search(r"[A-Za-z0-9_]{3,}", re.sub(r"\\.", " ", regex)):
        return f"anchor regex {regex!r} needs at least one literal word of 3+ characters"
    return ""


def _anchor(con, nid, file, regex, min_count=1):
    err = _anchor_problem(file, regex)
    if err:
        sys.exit(err)
    con.execute("INSERT OR IGNORE INTO anchors(node_id,file,regex,min_count) VALUES(?,?,?,?)", (nid, file, regex, int(min_count)))


def _ignore(con, glob, reason):
    if _is_placeholder(reason):
        sys.exit(f"ignore '{glob}' needs a real reason (why is this not code to verify?)")
    if _broad_glob(glob):
        sys.exit(f"ignore '{glob}' is too broad (hides every file of a code type); list files or a specific directory")
    con.execute("INSERT OR REPLACE INTO ignores(glob,reason) VALUES(?,?)", (glob, reason.strip()))


def _rule(con, kind, glob, regex):
    try:
        if "name" not in re.compile(regex).groupindex:
            sys.exit("rule regex needs a named group (?P<name>...) (optional (?P<class>...), (?P<args>...))")
    except re.error as e:
        sys.exit(f"bad rule regex {regex!r}: {e}")
    con.execute("INSERT OR IGNORE INTO rules(kind,glob,regex) VALUES(?,?,?)", (kind, glob, regex))


# ------------------------------------------------------------------ commands: writing the plan
def cmd_init(a):
    db(a.db).commit()
    print(f"map ready: {a.db}")


def cmd_add_file(a):
    con = db(a.db); file_id(con, a.path, a.kind); con.commit(); print("file:", a.path)


def cmd_add_node(a):
    con = db(a.db)
    nid, _ = upsert_node(con, a.name, a.kind, a.layer, a.file or "", a.class_name, "", a.inputs, a.outputs, a.notes, a.entry_point,
                         a.auth_role, a.tx_boundary, a.test_ref, a.status, a.slice, a.helper,
                         a.raises, a.pre, a.post, a.returns_type, a.module)
    if getattr(a, "handler", ""):
        _edge(con, nid, node_id(con, a.handler), "entry -> handler", a.outputs, "entry")
    con.commit()
    print("node:", a.name, f"[{a.status}]")


def cmd_add_external(a):
    con = db(a.db)
    upsert_node(con, a.name, "external", "external", library=a.library, inputs=a.inputs, outputs=a.outputs, notes=a.notes, status=a.status, slice_=a.slice)
    con.commit()
    print(f"external reference: {a.library}.{a.name} (internals not mapped)")


def cmd_add_call(a):
    con = db(a.db); _edge(con, node_id(con, a.caller), node_id(con, a.callee), a.context, a.result_goes, a.edge_kind)
    con.commit(); print(f"{a.edge_kind}: {a.caller} -> {a.callee}")


def cmd_add_anchor(a):
    con = db(a.db); _anchor(con, node_id(con, a.node), a.file, a.regex, a.min_count); con.commit()
    print(f"anchor on {a.node}: {a.file} ~ /{a.regex}/")


def cmd_add_rule(a):
    con = db(a.db); _rule(con, a.kind, a.glob, a.regex); con.commit(); print(f"rule: {a.kind} in {a.glob}")


def cmd_add_ignore(a):
    con = db(a.db); _ignore(con, a.glob, a.reason); con.commit()
    print(f"ignored: {a.glob} ({a.reason.strip()})")


def cmd_add_test_glob(a):
    con = db(a.db)
    if _broad_glob(a.glob):
        sys.exit(f"test glob '{a.glob}' is too broad; it would treat all code as tests")
    con.execute("INSERT OR REPLACE INTO test_globs(glob,reason) VALUES(?,?)", (a.glob, a.reason.strip()))
    con.commit(); print(f"test files: {a.glob}")


def cmd_mark_built(a):
    con = db(a.db)
    if a.name:
        row = resolve_node_row(con, a.name) or sys.exit(f"unknown node: {a.name}")
        codemap_team.check_slice_lock_for_build(con, [row["slice"]], getattr(a, "actor", ""))
        n = con.execute("UPDATE nodes SET status='built' WHERE id=?", (row["id"],)).rowcount
    elif a.slice:
        codemap_team.check_slice_lock_for_build(con, [a.slice], getattr(a, "actor", ""))
        n = con.execute("UPDATE nodes SET status='built' WHERE slice=? AND status='planned'", (a.slice,)).rowcount
    else:
        sys.exit("give --name or --slice")
    con.commit(); print(f"marked built: {n}")


def cmd_deprecate(a):
    con = db(a.db)
    row = resolve_node_row(con, a.name) or sys.exit(f"unknown node: {a.name}")
    new_st = "removed" if a.remove else "deprecated"
    tag = f"[{new_st}: {a.reason.strip()}]" if a.reason.strip() else f"[{new_st}]"
    notes = ((row["notes"] or "").strip() + " " + tag).strip()
    con.execute("UPDATE nodes SET status=?, notes=? WHERE id=?", (new_st, notes, row["id"]))
    ts = datetime.datetime.now().isoformat(timespec="minutes")
    con.execute("INSERT INTO journal(ts,text) VALUES(?,?)", (ts, f"{new_st} {row['qname']}: {a.reason.strip() or '-'}"))
    con.commit()
    print(f"{new_st}: {row['qname']}")


def cmd_set_state(a):
    if _reserved_key(a.key):
        sys.exit(f"'{a.key}' is a {RESERVED_STATE_HINT}")
    con = db(a.db); con.execute("INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (a.key, a.value))
    con.commit(); print(f"state {a.key} = {a.value}")


def cmd_log(a):
    con = db(a.db)
    con.execute("INSERT INTO journal(ts,text) VALUES(?,?)",
                (datetime.datetime.now().isoformat(timespec="minutes"), codemap_team.tag_actor(a.text, getattr(a, "actor", ""))))
    con.commit(); print("logged")


def cmd_export_json(a):
    counts = codemap_team.export_json(db(a.db), sys.modules[__name__], a.out)
    if a.out != "-":
        print(f"wrote {a.out}: {counts['nodes']} node(s), {counts['calls']} call(s), {counts['layer_rules']} layer rule(s)")


def cmd_add_layer_rule(a):
    con = db(a.db); codemap_team.add_layer_rule(con, a.from_layer, a.to_layer, a.reason, sys.modules[__name__]); con.commit()
    print(f"layer rule: forbid {a.from_layer} -> {a.to_layer}")


def cmd_claim_slice(a):
    con = db(a.db); codemap_team.claim_slice(con, a.slice, a.actor, a.reason, a.force); con.commit()
    print(f"claimed: {a.slice} by {codemap_team.actor_of(a.actor)}")


def cmd_release_slice(a):
    con = db(a.db); ok = codemap_team.release_slice(con, a.slice, a.actor, a.force); con.commit()
    print(f"released: {a.slice}" if ok else f"not locked: {a.slice}")


def cmd_apply_json(a):
    """Batch plan: files, nodes, externals, calls, rules, ignores, state — one transaction."""
    with (sys.stdin if a.file == "-" else open(a.file, encoding="utf-8")) as fh:
        spec = json.load(fh)
    bad_state = [k for k in spec.get("state", {}) if _reserved_key(k)]
    if bad_state:
        sys.exit(f"apply-json may not set {', '.join(bad_state)}: {RESERVED_STATE_HINT}")
    con = db(a.db)
    counts = dict.fromkeys(("files", "nodes", "externals", "calls", "rules", "anchors"), 0)
    try:
        con.execute("BEGIN IMMEDIATE")
        for f in spec.get("files", []):
            file_id(con, f["path"], f.get("kind", "code")); counts["files"] += 1
        for n in spec.get("nodes", []):
            nid, _ = upsert_node(
                con, n["name"], n.get("kind", "function"), n.get("layer", "backend"), n.get("file", ""),
                n.get("class_name", n.get("class", "")), n.get("library", ""), n.get("inputs", ""), n.get("outputs", ""),
                n.get("notes", ""), n.get("entry_point", False), n.get("auth_role", ""), n.get("tx_boundary", ""),
                n.get("test_ref", ""), n.get("status", "planned"), n.get("slice", ""), n.get("helper", False),
                n.get("raises", ""), n.get("pre", ""), n.get("post", ""), n.get("returns_type", ""), n.get("module", ""),
            )
            counts["nodes"] += 1
            for an in n.get("anchors", []):
                _anchor(con, nid, an.get("file", n.get("file", "")), an["regex"], an.get("min_count", 1)); counts["anchors"] += 1
        for e in spec.get("externals", []):
            upsert_node(con, e["name"], "external", "external", library=e["library"], inputs=e.get("inputs", ""), outputs=e.get("outputs", ""),
                        notes=e.get("notes", ""), status=e.get("status", "planned"), slice_=e.get("slice", "")); counts["externals"] += 1
        id_by_q, by_nm = {}, {}
        for r in con.execute("SELECT id, name, qname FROM nodes"):
            id_by_q[r["qname"]] = r["id"]
            by_nm.setdefault(r["name"], []).append(r["id"])
        fast_id = lambda ref: id_by_q[ref] if ref in id_by_q else (by_nm[ref][0] if len(by_nm.get(ref, ())) == 1 else node_id(con, ref))
        for n in spec.get("nodes", []):
            if n.get("handler"):
                qn = make_qname(n["name"], n.get("file", ""), n.get("class_name", n.get("class", "")), n.get("kind", "function"), n.get("library", ""))
                _edge(con, fast_id(qn), fast_id(n["handler"]), "entry -> handler", n.get("outputs", ""), "entry")
        for c in spec.get("calls", []):
            _edge(con, fast_id(c["caller"]), fast_id(c["callee"]), c.get("context", ""), c.get("result_goes", ""), c.get("edge_kind", "call"))
            counts["calls"] += 1
        for r in spec.get("rules", []):
            _rule(con, r["kind"], r["glob"], r["regex"]); counts["rules"] += 1
        for i in spec.get("ignores", []):
            _ignore(con, i["glob"], i.get("reason", ""))
        for tg in spec.get("test_globs", []):
            if _broad_glob(tg["glob"]):
                sys.exit(f"test glob '{tg['glob']}' is too broad; it would treat all code as tests")
            con.execute("INSERT OR REPLACE INTO test_globs(glob,reason) VALUES(?,?)", (tg["glob"], tg.get("reason", "project test convention").strip()))
        for lr in spec.get("layer_rules", []):
            codemap_team.add_layer_rule(con, lr["from_layer"], lr["to_layer"], lr.get("reason", ""), sys.modules[__name__])
        for k, v in spec.get("state", {}).items():
            con.execute("INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))
        con.commit()
    except Exception:
        con.rollback(); raise
    print("applied: " + ", ".join(f"{v} {k}" for k, v in counts.items()))


# ------------------------------------------------------------------ commands: reading & querying the plan
def _flags(n):
    f = [n["status"]]
    if n["module"]: f.append(f"module={n['module']}")
    if n["slice"]: f.append(f"slice={n['slice']}")
    if n["entry_point"]: f.append("entry_point")
    if n["helper"]: f.append("helper")
    for k in ("auth_role", "tx_boundary", "test_ref"):
        if n[k]: f.append(f"{k.split('_')[0]}={n[k]}")
    return ", ".join(f)


def cmd_who_calls(a):
    con = db(a.db); n = resolve_node_row(con, a.name) or sys.exit(f"unknown node: {a.name}")
    where = f"library {n['library']} (external reference, internals not mapped)" if n["kind"] == "external" else f"{n['class_name']} in {n['path'] or '-'}"
    print(f"{n['name']} [{n['kind']}/{n['layer']}] {where}  [{_flags(n)}]")
    print(f"  inputs: {n['inputs'] or '-'}   outputs: {n['outputs'] or '-'}   returns_type: {n['returns_type'] or '-'}")
    if n["raises"] or n["pre"] or n["post"] or n["test_ref"]:
        print(f"  raises: {n['raises'] or '-'}   pre: {n['pre'] or '-'}   post: {n['post'] or '-'}   test_ref: {n['test_ref'] or '-'}")
    if n["notes"]: print(f"  notes: {n['notes']}")
    for an in con.execute("SELECT file, regex, min_count FROM anchors WHERE node_id=?", (n["id"],)):
        print(f"  evidence: {an['file']} ~ /{an['regex']}/ (>= {an['min_count']})")
    for d in con.execute("SELECT t.name, k.edge_kind, k.context, k.result_goes FROM calls k JOIN nodes t ON t.id=k.callee_id WHERE k.caller_id=? AND k.edge_kind IN ('reads','writes')", (n["id"],)):
        print(f"  {d['edge_kind']}: {d['name']} — {d['context'] or '-'}" + (f" -> {d['result_goes']}" if d["result_goes"] else ""))
    rows = con.execute("SELECT c.name, c.layer, k.context, k.result_goes FROM calls k JOIN nodes c ON c.id=k.caller_id WHERE k.callee_id=?", (n["id"],)).fetchall()
    if not rows:
        print("  callers: NONE (entry point)" if n["entry_point"] else "  callers: NONE (orphan or entry point)")
    for r in rows[:40]:
        print(f"  called by {r['name']} ({r['layer']}) — {r['context']}; result -> {r['result_goes']}")
    if len(rows) > 40:
        print(f"  ... +{len(rows) - 40} more caller(s)")


def _walk(con, start_id, direction, depth, show_helpers=True, max_nodes=200):
    """O(V + E) BFS using global expanded set to prevent exponential diamond blowups."""
    meta = {r["id"]: (r["name"], r["helper"]) for r in con.execute("SELECT id, name, helper FROM nodes")}
    adj = {}
    col, other = ("caller_id", "callee_id") if direction == "down" else ("callee_id", "caller_id")
    for r in con.execute(f"SELECT {col} AS src, {other} AS dst FROM calls WHERE edge_kind IN ('call','entry')"):
        adj.setdefault(r["src"], []).append(r["dst"])
    start_name = meta[start_id][0]
    seen, expanded, frontier = [], {start_id}, [(start_id, 0, [start_name])]
    while frontier and len(seen) < max_nodes:
        nid, d, path = frontier.pop(0)
        if d:
            seen.append((d, path))
        if d >= depth:
            continue
        for nxt in adj.get(nid, ()):
            if nxt in expanded or nxt not in meta:
                continue
            nm, hlp = meta[nxt]
            if hlp and not show_helpers:
                continue
            expanded.add(nxt)
            frontier.append((nxt, d + 1, path + [nm]))
    return seen


def cmd_chain(a):
    con = db(a.db); n = resolve_node_row(con, a.name) or sys.exit(f"unknown node: {a.name}")
    rows = _walk(con, n["id"], "down", a.depth, a.all, a.max_nodes)
    if not rows: print(f"{a.name}: calls nothing in the map"); return
    for d, path in rows: print("  " + " -> ".join(path) + f"   (depth {d})")
    print(f"max depth: {max(d for d, _ in rows)}" + ("" if a.all else "   (helper nodes hidden; --all shows them)"))


def cmd_impact(a):
    con = db(a.db); n = resolve_node_row(con, a.name) or sys.exit(f"unknown node: {a.name}")
    up = _walk(con, n["id"], "up", 99, True, a.max_nodes)
    if not up: print(f"{a.name}: nothing depends on it in the map"); return
    print(f"If {a.name} changes, these are affected:")
    for _, path in up: print("  " + " <- ".join(path))


def _digest(con):
    q = lambda s, *p: con.execute(s, p).fetchall()
    out = ["== where we are =="]
    st = {r["key"]: r["value"] for r in q("SELECT key,value FROM state")}
    out += [f"  {k}: {v}" for k, v in sorted(st.items())] or ["  (no state recorded — run set-state gate/slice/next)"]
    if q("SELECT 1 FROM sqlite_master WHERE type='table' AND name='plan_items'"):
        p_tot = q("SELECT COUNT(*) c, SUM(approved=0) u FROM plan_items")[0]
        unlk = q("SELECT p.id FROM plan_items p WHERE p.kind IN ('rule','journey','entity') AND NOT EXISTS (SELECT 1 FROM plan_links l WHERE l.plan_id=p.id)")
        oq = q("SELECT id FROM plan_items WHERE kind='question' AND (status<>'answered' OR approved=0)")
        out.append(f"== planner == items={p_tot['c']} unapproved={p_tot['u'] or 0}"
                   + (f" open_questions={len(oq)}({','.join(r['id'] for r in oq[:5])})" if oq else "")
                   + (f" unlinked={','.join(r['id'] for r in unlk[:8])}" if unlk else ""))
    tot = {r["status"]: r["c"] for r in q("SELECT status, COUNT(*) c FROM nodes GROUP BY status")}
    extra = "".join(f" {k}={tot[k]}" for k in ("deprecated", "removed") if tot.get(k))
    out.append(f"== plan == planned={tot.get('planned', 0)} built={tot.get('built', 0)}{extra}")
    mods = q("SELECT module m, SUM(status='built') b, COUNT(*) t FROM nodes WHERE helper=0 AND status<>'removed' AND module<>'' GROUP BY m ORDER BY m LIMIT 25")
    if mods:
        out.append("== modules ==")
        out += [f"  module {r['m']}: {r['b']}/{r['t']} built" for r in mods]
    for r in q("SELECT COALESCE(NULLIF(slice,''),'(no slice)') s, SUM(status='built') b, COUNT(*) t FROM nodes WHERE helper=0 AND status<>'removed' GROUP BY s ORDER BY s LIMIT 25"):
        out.append(f"  slice {r['s']}: {r['b']}/{r['t']} built")
    pend = q("SELECT name, kind, slice FROM nodes WHERE status='planned' ORDER BY slice, name LIMIT 15")
    if pend:
        out.append("== next to build ==")
        out += [f"  - {r['name']} ({r['kind']}{', ' + r['slice'] if r['slice'] else ''})" for r in pend]
    gaps = q("SELECT name FROM nodes n WHERE status<>'removed' AND (auth_role<>'' OR tx_boundary<>'') AND NOT EXISTS (SELECT 1 FROM anchors a WHERE a.node_id=n.id)")
    if gaps: out.append(f"== WARNING == {len(gaps)} node(s) claim a contract with no evidence anchor: " + ", ".join(r['name'] for r in gaps[:8]))
    rules, ign = q("SELECT kind, glob FROM rules"), q("SELECT glob, reason FROM ignores")
    out.append("== verification setup ==")
    out += [f"  discovery rule: {r['kind']} in {r['glob']}" for r in rules] + [f"  ignored: {r['glob']} ({r['reason']})" for r in ign]
    out.append("  adapters: python (AST), rust (regex) — everything else needs a rule or an ignore")
    for r in q("SELECT ts, text FROM journal ORDER BY id DESC LIMIT 5"): out.append(f"  log {r['ts']}: {r['text']}")
    out.extend(codemap_team.team_digest_lines(con))
    return "\n".join(out)


def cmd_brief(a):
    con = db(a.db)
    if a.name:
        n = resolve_node_row(con, a.name) or sys.exit(f"unknown node: {a.name}")
        cmd_who_calls(argparse.Namespace(db=a.db, name=a.name))
        for _, path in _walk(con, n["id"], "down", 2, False): print("  calls: " + " -> ".join(path))
    elif a.slice or a.module:
        conds, params = ["status<>'removed'"], []
        if a.slice: conds.append("slice=?"); params.append(a.slice)
        if a.module: conds.append("module=?"); params.append(a.module)
        rows = con.execute(f"SELECT name, kind, status, inputs, outputs FROM nodes WHERE {' AND '.join(conds)} ORDER BY status DESC, name", params).fetchall()
        for r in rows[:a.limit]:
            print(f"[{r['status']:10}] {r['name']} ({r['kind']}) {r['inputs']} -> {r['outputs']}")
        if len(rows) > a.limit:
            print(f"... +{len(rows) - a.limit} more (pass --limit to view more)")
    else:
        print(_digest(con))


def cmd_search(a):
    con = db(a.db)
    pat = f"%{a.query.strip()}%"
    conds = ["(name LIKE ? OR qname LIKE ? OR inputs LIKE ? OR outputs LIKE ? OR notes LIKE ?)"]
    params = [pat, pat, pat, pat, pat]
    if a.module: conds.append("module=?"); params.append(a.module)
    if a.slice: conds.append("slice=?"); params.append(a.slice)
    if a.kind: conds.append("kind=?"); params.append(a.kind)
    rows = con.execute(f"SELECT qname, kind, status, module, slice, inputs, outputs FROM nodes WHERE {' AND '.join(conds)} ORDER BY qname", params).fetchall()
    for r in rows[:a.limit]:
        loc = "/".join(x for x in (r["module"], r["slice"]) if x)
        print(f"[{r['status']}] {r['qname']} ({r['kind']}{', ' + loc if loc else ''}) {r['inputs']} -> {r['outputs']}")
    if len(rows) > a.limit:
        print(f"... +{len(rows) - a.limit} more (pass --limit to view more)")
    elif not rows:
        print("no matching nodes")


def _render_file_nodes(con, file_paths):
    L = []
    for fp in file_paths:
        L.append(f"### {fp}")
        for n in con.execute("SELECT n.* FROM nodes n JOIN files f ON f.id=n.file_id WHERE f.path=? AND n.helper=0 AND n.status<>'removed' ORDER BY n.class_name, n.name", (fp,)):
            cls_p = f"{n['class_name']}." if n["class_name"] else ""
            L.append(f"- `{cls_p}{n['name']}({n['inputs']})` → {n['outputs'] or '?'} — {n['status']}" + (f", {n['tx_boundary']} tx" if n["tx_boundary"] else ""))
    return L


def cmd_export_md(a):
    con = db(a.db)
    L = ["# Code map (generated from the plan database — do not edit by hand)\n", "```", _digest(con), "```\n"]
    entries = con.execute("SELECT * FROM nodes WHERE status<>'removed' AND (entry_point=1 OR kind IN ('route','entry','command','job')) ORDER BY kind, name LIMIT 200").fetchall()
    if entries:
        L += ["## Entries\n", "| entry | status | access | outputs | handled by |", "|---|---|---|---|---|"]
        for n in entries:
            h = ", ".join(r["name"] for r in con.execute("SELECT c.name FROM calls k JOIN nodes c ON c.id=k.callee_id WHERE k.caller_id=? AND k.context='entry -> handler'", (n["id"],)))
            L.append(f"| {n['name']} | {n['status']} | {n['auth_role'] or '-'} | {n['outputs'] or '-'} | {h or '-'} |")
    if a.split_dir:
        os.makedirs(a.split_dir, exist_ok=True)
        mods = [r[0] for r in con.execute("SELECT DISTINCT COALESCE(NULLIF(n.module,''),'root') m FROM nodes n JOIN files f ON f.id=n.file_id WHERE n.status<>'removed' ORDER BY m")]
        L += ["\n## Modules\n"]
        for m in mods:
            fps = [r[0] for r in con.execute("SELECT DISTINCT f.path FROM nodes n JOIN files f ON f.id=n.file_id WHERE COALESCE(NULLIF(n.module,''),'root')=? AND n.status<>'removed' ORDER BY f.path", (m,))]
            part = [f"# Module `{m}` (generated — do not edit)\n"] + _render_file_nodes(con, fps)
            part_path = os.path.join(a.split_dir, f"{m}.md")
            with open(part_path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(part) + "\n")
            L.append(f"- [{m}]({os.path.join(os.path.basename(a.split_dir), m + '.md')}) ({len(fps)} file(s))")
    else:
        fps = [r[0] for r in con.execute("SELECT DISTINCT f.path FROM nodes n JOIN files f ON f.id=n.file_id WHERE n.status<>'removed' ORDER BY f.path")]
        L += ["\n## Nodes by file\n"] + _render_file_nodes(con, fps)
    ruled = con.execute("SELECT c.name callee, p.name caller, k.context, k.result_goes FROM calls k JOIN nodes c ON c.id=k.callee_id JOIN nodes p ON p.id=k.caller_id "
                        "WHERE k.context NOT IN ('', 'code call', 'planned', 'todo', 'tbd') ORDER BY p.name LIMIT 200").fetchall()
    if ruled:
        L += ["\n## Calls with a stated rule\n"] + [f"- {r['caller']} → {r['callee']}: {r['context']}" + (f" ⇒ {r['result_goes']}" if r["result_goes"] else "") for r in ruled]
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    print(f"wrote {a.out}")


# Re-exports for callers and CLI verification
def _py_file(path, rel): return codemap_verify._py_file(path, rel, make_qname)
def _rs_file(path, rel): return codemap_verify._rs_file(path, rel, make_qname)
def discover(root, rules, ignores): return codemap_verify.discover(root, rules, ignores, sys.modules[__name__])
def _check_spec_ready(con, rows, root, complete, problems, slice_filter=""):
    return codemap_verify.check_spec_ready(con, rows, root, complete, problems, sys.modules[__name__], slice_filter=slice_filter)
def cmd_check(a): return codemap_verify.run_check(a, sys.modules[__name__])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    def add(name, fn, *args):
        s = sub.add_parser(name); s.add_argument("--db", required=True)
        for x in args: s.add_argument(*x[0], **x[1])
        s.set_defaults(fn=fn)
    A = lambda *n, **k: (list(n), k)
    plan = [A("--status", choices=list(NODE_STATUSES), default="planned"), A("--slice", default="")]
    add("init", cmd_init)
    add("add-file", cmd_add_file, A("--path", required=True), A("--kind", default="code"))
    for nm in ("add-node", "add-function"):
        add(nm, cmd_add_node, A("--name", required=True), A("--kind", default="function" if nm == "add-function" else "page"), A("--layer", default="backend"),
            A("--file", default=""), A("--class", "--class-name", dest="class_name", default=""), A("--module", default=""), A("--inputs", default=""), A("--outputs", default=""),
            A("--notes", default=""), A("--entry-point", action="store_true"), A("--helper", action="store_true"), A("--auth-role", default=""),
            A("--tx-boundary", default=""), A("--test-ref", default=""), A("--handler", default=""),
            A("--raises", default=""), A("--pre", default=""), A("--post", default=""), A("--returns-type", default=""), *plan)
    for nm in ("add-external", "add-reference"):
        add(nm, cmd_add_external, A("--library", required=True), A("--name", required=True), A("--inputs", default=""), A("--outputs", default=""), A("--notes", default=""), *plan)
    add("add-call", cmd_add_call, A("--caller", required=True), A("--callee", required=True), A("--context", default=""), A("--result-goes", default=""),
        A("--edge-kind", choices=list(EDGE_KINDS), default="call"))
    add("add-anchor", cmd_add_anchor, A("--node", required=True), A("--file", required=True), A("--regex", required=True), A("--min-count", type=int, default=1))
    add("add-rule", cmd_add_rule, A("--kind", required=True), A("--glob", required=True), A("--regex", required=True))
    add("add-ignore", cmd_add_ignore, A("--glob", required=True), A("--reason", required=True))
    add("add-test-glob", cmd_add_test_glob, A("--glob", required=True), A("--reason", default="project test convention"))
    add("add-layer-rule", cmd_add_layer_rule, A("--from-layer", required=True), A("--to-layer", required=True), A("--reason", required=True))
    add("claim-slice", cmd_claim_slice, A("--slice", required=True), A("--actor", default=""), A("--reason", default=""), A("--force", action="store_true"))
    add("release-slice", cmd_release_slice, A("--slice", required=True), A("--actor", default=""), A("--force", action="store_true"))
    add("mark-built", cmd_mark_built, A("--name", default=""), A("--slice", default=""), A("--actor", default=""))
    add("deprecate", cmd_deprecate, A("--name", required=True), A("--reason", default=""), A("--remove", action="store_true"))
    add("set-state", cmd_set_state, A("--key", required=True), A("--value", required=True))
    add("log", cmd_log, A("--text", required=True), A("--actor", default=""))
    add("apply-json", cmd_apply_json, A("--file", required=True))
    add("export-json", cmd_export_json, A("--out", required=True))
    add("who-calls", cmd_who_calls, A("name"))
    add("impact", cmd_impact, A("name"), A("--max-nodes", type=int, default=200))
    add("chain", cmd_chain, A("name"), A("--depth", type=int, default=6), A("--all", action="store_true"), A("--max-nodes", type=int, default=200))
    add("brief", cmd_brief, A("name", nargs="?", default=""), A("--slice", default=""), A("--module", default=""), A("--limit", type=int, default=50))
    add("search", cmd_search, A("query"), A("--module", default=""), A("--slice", default=""), A("--kind", default=""), A("--limit", type=int, default=30))
    add("export-md", cmd_export_md, A("--out", required=True), A("--split-dir", default=""))
    add("check", cmd_check, A("--root", required=True), A("--strict-pro", action="store_true"), A("--complete", action="store_true"),
        A("--spec-ready", action="store_true"), A("--plan-only", action="store_true"), A("--only-slice", action="store_true"),
        A("--slice", default=""), A("--sync", action="store_true"))
    a = p.parse_args(); a.fn(a)


if __name__ == "__main__":
    main()
