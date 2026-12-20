"""Verification and discovery engine for Guided Builder codemap.py (stdlib only)."""
import ast, fnmatch, io, os, re, sys, tokenize

_C_COMMENT_EXT = {"js", "mjs", "cjs", "ts", "tsx", "jsx", "go", "rs", "java", "kt", "kts", "cs", "c", "cc", "cpp", "h", "hpp",
                  "swift", "php", "dart", "scala", "zig", "mm", "m"}
_HASH_COMMENT_EXT = {"sh", "bash", "zsh", "rb", "pl", "r", "ex", "exs", "yml", "yaml", "toml", "shebang"}
_DASH_COMMENT_EXT = {"sql", "lua", "hs"}
_HTTP_ROUTE_RE = re.compile(r"^(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+/", re.I)


def _strip_comments(text, rel):
    """Strip comments outside string literals so comment-only anchors cannot pass."""
    ext = os.path.splitext(rel)[1].lower().lstrip(".")
    if not ext and text.startswith("#!"):
        ext = "shebang"
    if ext == "py":
        try:
            spans = [(t.start, t.end) for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type == tokenize.COMMENT]
        except (tokenize.TokenError, IndentationError):
            return text
        if not spans:
            return text
        lines = text.splitlines(keepends=True)
        for (sr, sc), (er, ec) in reversed(spans):
            if sr == er and 1 <= sr <= len(lines):
                ln = lines[sr - 1]
                lines[sr - 1] = ln[:sc] + " " * (ec - sc) + ln[ec:]
        return "".join(lines)
    if ext in ("html", "htm", "vue", "svelte"):
        return re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    if ext not in (_C_COMMENT_EXT | _HASH_COMMENT_EXT | _DASH_COMMENT_EXT):
        return text
    out, i, n, q = [], 0, len(text), ""
    c_style, h_style, d_style = ext in _C_COMMENT_EXT, ext in _HASH_COMMENT_EXT, ext in _DASH_COMMENT_EXT
    while i < n:
        ch = text[i]
        if q:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1]); i += 2; continue
            if ch == q:
                q = ""
            i += 1; continue
        if ch in ('"', "'", "`") and not (ch == "`" and h_style):
            q = ch; out.append(ch); i += 1; continue
        if c_style and text[i:i + 2] == "//":
            while i < n and text[i] != "\n":
                out.append(" "); i += 1
            continue
        if c_style and text[i:i + 2] == "/*":
            out.append("  "); i += 2
            while i < n and text[i:i + 2] != "*/":
                out.append("\n" if text[i] == "\n" else " "); i += 1
            if i < n:
                out.append("  "); i += 2
            continue
        if (h_style and ch == "#") or (d_style and text[i:i + 2] == "--"):
            while i < n and text[i] != "\n":
                out.append(" "); i += 1
            continue
        out.append(ch); i += 1
    return "".join(out)


def _declared_exc_names(raw):
    """If declared raises lists only exception identifiers, return normalized base names; else None (free-form prose)."""
    parts = [p.strip() for p in re.split(r"[,;|/]", raw) if p.strip()]
    if not parts:
        return None
    if all(re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", p) for p in parts):
        return {p.split(".")[-1] for p in parts}
    return None


def _py_file(path, rel, make_qname, text=None):
    found = {}
    src = text if text is not None else open(path, encoding="utf-8").read()
    tree = ast.parse(src, filename=rel)

    def _recv_name(expr):
        if isinstance(expr, ast.Name):
            return expr.id
        return "<expr>"

    def visit(node, cls="", iface=False):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, ast.ClassDef):
                bases = {getattr(b, "id", getattr(b, "attr", "")) for b in ch.bases}
                visit(ch, ch.name, bool(bases & {"Protocol", "ABC", "ABCMeta"}))
            elif isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                direct_calls, attr_calls = set(), set()
                for c in ast.walk(ch):
                    if not isinstance(c, ast.Call):
                        continue
                    if isinstance(c.func, ast.Name) and c.func.id != ch.name:
                        direct_calls.add(c.func.id)
                    elif isinstance(c.func, ast.Attribute):
                        attr_calls.add((_recv_name(c.func.value), c.func.attr))
                calls = (direct_calls | {a for _, a in attr_calls}) - {ch.name}
                raises = set()
                for r_ in ast.walk(ch):
                    if isinstance(r_, ast.Raise) and r_.exc is not None:
                        ex = r_.exc.func if isinstance(r_.exc, ast.Call) else r_.exc
                        nm = ex.id if isinstance(ex, ast.Name) else (ex.attr if isinstance(ex, ast.Attribute) else "")
                        if nm:
                            raises.add(nm)
                body = list(ch.body)
                if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
                    body = body[1:]
                def _stub_stmt(s):
                    if isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis):
                        return True
                    if isinstance(s, ast.Raise) and s.exc is not None:
                        ex = s.exc.func if isinstance(s.exc, ast.Call) else s.exc
                        return getattr(ex, "id", getattr(ex, "attr", "")) == "NotImplementedError"
                    return False
                is_stub = (not body) or all(_stub_stmt(s) for s in body)
                abstract = any(getattr(d, "id", getattr(d, "attr", "")) in ("abstractmethod", "overload") for d in ch.decorator_list)
                is_stub = is_stub and not abstract and not iface
                all_args = list(ch.args.posonlyargs) + list(ch.args.args) + list(ch.args.kwonlyargs)
                args = [x.arg for x in all_args if x.arg != "self"]
                arg_types = {x.arg: ast.unparse(x.annotation) for x in all_args if x.arg != "self" and x.annotation is not None}
                if ch.args.vararg:
                    args.append("*" + ch.args.vararg.arg)
                    if ch.args.vararg.annotation is not None:
                        arg_types["*" + ch.args.vararg.arg] = ast.unparse(ch.args.vararg.annotation)
                if ch.args.kwarg:
                    args.append("**" + ch.args.kwarg.arg)
                    if ch.args.kwarg.annotation is not None:
                        arg_types["**" + ch.args.kwarg.arg] = ast.unparse(ch.args.kwarg.annotation)
                ret = ast.unparse(ch.returns) if ch.returns is not None else ""
                found[make_qname(ch.name, rel, cls)] = {
                    "name": ch.name, "file": rel, "class": cls, "args": args,
                    "arg_types": arg_types, "returns": ret, "calls": calls,
                    "direct_calls": direct_calls, "attr_calls": attr_calls, "raises": raises, "is_stub": is_stub,
                }
                visit(ch, cls, iface)
            else:
                visit(ch, cls, iface)

    visit(tree)
    return found


def _py_imports(text, rel):
    """Dotted module names imported anywhere in a Python file."""
    out = set()
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError:
        return out
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out.update(a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            out.add(n.module)
    return out


def _rs_file(path, rel, make_qname, text=None):
    found = {}
    src = text if text is not None else open(path, encoding="utf-8").read()
    fn_re = re.compile(r"\bfn\s+([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\(([^)]*)\)")
    call_re = re.compile(r"([A-Za-z_]\w*)\s*(?:::|\s*\()")
    for m in fn_re.finditer(src):
        name, args = m.group(1), []
        for part in m.group(2).split(","):
            part = part.strip()
            if part and part not in ("self", "&self", "&mut self"):
                arg = part.split(":")[0].strip().removeprefix("mut ").strip()
                if arg:
                    args.append(arg)
        start, body, depth = src.find("{", m.end()), "", 0
        if start != -1:
            for i in range(start, len(src)):
                if src[i] == "{":
                    depth += 1
                elif src[i] == "}":
                    depth -= 1
                    if depth == 0:
                        body = src[start + 1:i]
                        break
        found[make_qname(name, rel, "")] = {
            "name": name, "file": rel, "class": "", "args": args,
            "calls": {c for c in call_re.findall(body) if c != name},
        }
    return found


def iter_files(root, cm, allowed_files=None, skipped=None):
    root_abs = os.path.abspath(root)
    for dirpath, dirs, files in os.walk(root):
        at_root = os.path.abspath(dirpath) == root_abs
        keep = []
        for d in sorted(dirs):
            if d in cm.EXCLUDE_ANY_DEPTH or (at_root and d in cm.EXCLUDE_ROOT_ONLY):
                if skipped is not None and at_root:
                    skipped.append(d)
                continue
            keep.append(d)
        dirs[:] = keep
        for fn in sorted(files):
            rel = os.path.relpath(os.path.join(dirpath, fn), root)
            if allowed_files is None or rel in allowed_files:
                yield rel


def _glob(rel, g):
    return fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(os.path.basename(rel), g)


def _is_shebang(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(2) == b"#!"
    except OSError:
        return False


def discover(root, rules, ignores, cm, allowed_files=None, text_cache=None, test_globs=(), skipped=None):
    """Coverage-aware discovery. A file is 'covered' only by a parser adapter or a rule that matched something in it."""
    code, kinds, covered, uncovered, broken, ignored, tests = {}, {}, [], [], [], [], []
    cache = text_cache if text_cache is not None else {}
    all_test_globs = tuple(cm.DEFAULT_TEST_GLOBS) + tuple(test_globs)

    def _read(path, rel):
        if rel not in cache:
            with open(path, encoding="utf-8") as fh:
                cache[rel] = fh.read()
        return cache[rel]

    compiled_rules = [(k, g, re.compile(rx, re.M)) for k, g, rx in rules]
    for rel in iter_files(root, cm, allowed_files, skipped):
        ext, path = os.path.splitext(rel)[1].lower().lstrip("."), os.path.join(root, rel)
        if any(_glob(rel, g) for g, _ in ignores):
            ignored.append(rel)
            continue
        if not ext and _is_shebang(path):
            ext = "shebang"
        if (ext in cm.CODE_EXT or ext == "py") and any(_glob(rel, g) for g in all_test_globs):
            tests.append(rel)
            continue
        ok, rule_applied = False, False
        try:
            if ext == "py":
                ok = True
                code.update(_py_file(path, rel, cm.make_qname, _read(path, rel)))
            elif ext == "rs":
                ok = True
                code.update(_rs_file(path, rel, cm.make_qname, _read(path, rel)))
        except (SyntaxError, UnicodeDecodeError) as e:
            broken.append(f"{rel} ({type(e).__name__})")
            continue
        for kind, glob, cre in compiled_rules:
            if not _glob(rel, glob):
                continue
            if kind == "function" and ext in ("py", "rs"):
                continue
            rule_applied = True
            try:
                text = _read(path, rel)
            except UnicodeDecodeError:
                broken.append(f"{rel} (not UTF-8)")
                break
            for m in cre.finditer(text):
                gd = m.groupdict()
                name = gd["name"]
                cls = (gd.get("class") or "").strip()
                ok = True
                if kind == "function":
                    code[cm.make_qname(name, rel, cls)] = {
                        "name": name, "file": rel, "class": cls, "args": None, "calls": None,
                    }
                else:
                    kinds.setdefault(kind, {})[name] = rel
        if ok:
            covered.append(rel)
        elif ext in cm.CODE_EXT or ext == "shebang":
            uncovered.append(rel + (" (discovery rule matched nothing)" if rule_applied else ""))
    return code, kinds, covered, uncovered, broken, ignored, tests


def check_spec_ready(con, rows, root, complete, problems, cm, slice_filter=""):
    """Validate contracts on every non-helper node matched to code (any kind except entries/data/externals) + boundary edges."""
    rule_kinds = {r[0] for r in con.execute("SELECT kind FROM rules WHERE kind<>'function'")}
    for r in rows:
        if r["status"] == "removed" or r["helper"]:
            continue
        if r["kind"] in cm.NON_CODE_KINDS or r["kind"] in rule_kinds:
            continue
        if slice_filter and r["slice"] != slice_filter:
            continue
        raw_in = (r["inputs"] or "").strip()
        if not raw_in:
            problems.append(f"SPEC MISSING: {r['name']} missing inputs (use 'name:type, ...' or 'none')")
        elif raw_in.lower() != "none":
            for pname, ptype in cm._split_params(raw_in):
                if not ptype:
                    problems.append(f"SPEC MISSING: {r['name']}.{pname} missing type ('{pname}:type')")
                elif cm._is_placeholder(ptype):
                    problems.append(f"PLACEHOLDER: {r['name']}.{pname} uses bare placeholder type '{ptype}'")
        if not (r["outputs"] or "").strip():
            problems.append(f"SPEC MISSING: {r['name']} missing outputs")
        elif cm._is_placeholder(r["outputs"]):
            problems.append(f"PLACEHOLDER: {r['name']} outputs uses bare placeholder '{r['outputs']}'")
        if (r["returns_type"] or "").strip() and cm._is_placeholder(r["returns_type"]):
            problems.append(f"PLACEHOLDER: {r['name']} returns_type uses bare placeholder '{r['returns_type']}'")
        if not (r["raises"] or "").strip():
            problems.append(f"SPEC MISSING: {r['name']} missing raises (list errors or 'none')")
        if not (r["test_ref"] or "").strip():
            problems.append(f"SPEC MISSING: {r['name']} missing test_ref (path::test_name)")
        else:
            req = (r["status"] == "built" or complete)
            err = cm._check_test_ref(root, r["test_ref"], require_exists=req)
            if err:
                tag = "TEST REF MISSING" if req else "TEST REF"
                problems.append(f"{tag}: {r['name']} — {err}")
    sql = (
        "SELECT c.name caller, c.layer clayer, c.slice cslice, c.status cstatus, "
        "t.name callee, t.layer tlayer, t.kind tkind, k.edge_kind, k.context "
        "FROM calls k JOIN nodes c ON c.id=k.caller_id JOIN nodes t ON t.id=k.callee_id"
    )
    for k in con.execute(sql):
        if k["edge_kind"] == "entry" or k["cstatus"] == "removed":
            continue
        if slice_filter and k["cslice"] != slice_filter:
            continue
        cross = bool(k["clayer"] and k["tlayer"] and k["clayer"] != k["tlayer"])
        if k["tkind"] == "external" or k["edge_kind"] == "writes" or cross:
            if cm._is_placeholder(k["context"], context_mode=True):
                problems.append(f"EDGE RULE MISSING: {k['caller']} -> {k['callee']} ({k['edge_kind']}) needs a non-generic context rule")


def _observed_py_calls(info, mc, code, code_names, ext_names, project_receivers, make_qname):
    obs = {c for c in info["direct_calls"] if c in (code_names | ext_names)}
    for recv, attr in info["attr_calls"]:
        if recv in ("self", "cls"):
            if attr != info["name"] and (make_qname(attr, info["file"], info["class"]) in code or attr in mc or attr in ext_names):
                obs.add(attr)
        elif recv in project_receivers or attr in mc:
            if attr in (code_names | ext_names):
                obs.add(attr)
    return obs


def run_check(a, cm):
    if not os.path.isdir(a.root):
        print(f"✗ COVERAGE: --root {a.root!r} is not a directory — nothing was verified")
        sys.exit(2)
    if getattr(a, "only_slice", False) and not a.slice:
        sys.exit("--only-slice requires --slice <S>")
    con = cm.db(a.db)
    all_rows = con.execute("SELECT n.*, COALESCE(f.path,'') AS path FROM nodes n LEFT JOIN files f ON f.id=n.file_id").fetchall()
    only_sl = a.slice if getattr(a, "only_slice", False) else ""
    allowed_files = {r["path"] for r in all_rows if r["slice"] == only_sl and r["path"]} if only_sl else None
    rules = [tuple(r) for r in con.execute("SELECT kind, glob, regex FROM rules")]
    ignores = [tuple(r) for r in con.execute("SELECT glob, reason FROM ignores")]
    test_globs = [r[0] for r in con.execute("SELECT glob FROM test_globs")]
    text_cache, skipped = {}, []
    code, kinds, covered, uncovered, broken, ignored, tests = discover(a.root, rules, ignores, cm, allowed_files, text_cache, test_globs, skipped)
    cov, problems, pending = [], [], []
    if a.plan_only:
        existing = covered + uncovered
        if existing:
            cov.append(f"PLAN-ONLY REFUSED: source code already exists ({', '.join(existing[:5])}{' ...' if len(existing) > 5 else ''}) "
                       "— --plan-only is only for Gate 3.5 before any code; run a normal check")
    else:
        if not covered:
            cov.append("NOTHING VERIFIED: no source file under --root is covered by an adapter or a discovery rule")
        cov += [f"UNCOVERED SOURCE: {f} — add a discovery rule that matches it (add-rule) or a narrow ignore with a reason (add-ignore)" for f in uncovered]
    cov += [f"UNREADABLE SOURCE: {b}" for b in broken]
    test_mods = set()
    for t in tests:
        if t.endswith(".py"):
            test_mods.add(t[:-3].replace(os.sep, "/").replace("/", "."))
            test_mods.add(os.path.splitext(os.path.basename(t))[0])
    for rel in covered:
        if rel.endswith(".py") and rel in text_cache:
            for imp in sorted(_py_imports(text_cache[rel], rel) & test_mods):
                problems.append(f"PRODUCTION CODE IMPORTS TEST FILE: {rel} imports '{imp}' — move that code out of the test file and map it")
    unverified_calls = sum(1 for v in code.values() if v["calls"] is None)
    print(f"coverage: {len(covered)} file(s) verified, {len(tests)} test file(s), {len(ignored)} ignored, {len(uncovered)} uncovered, {len(broken)} unreadable"
          + (f"; skipped root dirs: {', '.join(skipped)}" if skipped else "")
          + (f"; call/argument checks skipped for {unverified_calls} rule-discovered function(s)" if unverified_calls else ""))

    rows = [r for r in all_rows if not only_sl or r["slice"] == only_sl or r["kind"] == "external"]
    by_q, by_name = {r["qname"]: r for r in all_rows}, {}
    for r in all_rows:
        by_name.setdefault(r["name"], []).append(r)
    ext_names = {r["name"] for r in all_rows if r["kind"] == "external"}
    code_names = {i["name"] for i in code.values()}
    project_receivers = (
        {r["library"] for r in all_rows if r["kind"] == "external" and r["library"]}
        | {r["class_name"] for r in all_rows if r["class_name"]}
        | {os.path.splitext(os.path.basename(f))[0] for f in covered if f.endswith(".py")}
    )

    # Preload call graph once (avoids N+1 SQL across 1,000+ functions)
    callees_by_caller, has_caller_ids, entry_outs, ext_calls = {}, set(), {}, {}
    for k in con.execute("SELECT k.caller_id, k.callee_id, k.edge_kind, k.context, n.name FROM calls k JOIN nodes n ON n.id=k.callee_id"):
        has_caller_ids.add(k["callee_id"])
        entry_outs.setdefault(k["caller_id"], []).append(k["context"])
        ext_calls.setdefault(k["callee_id"], []).append(k["context"])
        if k["edge_kind"] in ("call", "entry"):
            callees_by_caller.setdefault(k["caller_id"], set()).add(k["name"])

    matched, now_built, edge_checked = set(), [], set()
    for qn, info in sorted(code.items()):
        m = by_q.get(qn)
        if not m:
            c = [
                x for x in by_name.get(info["name"], [])
                if x["id"] not in matched
                and x["path"] in ("", info["file"])
                and (not info["class"] or x["class_name"] in ("", info["class"]))
            ]
            m = c[0] if len(c) == 1 else None
        if not m:
            label = f"{info['class']}.{info['name']}" if info.get("class") else info["name"]
            problems.append(f"IN CODE, NOT IN MAP: {label}() in {info['file']} — plan it (add-function) or remove it")
            continue
        matched.add(m["id"])
        if m["status"] == "removed":
            problems.append(f"REMOVED NODE STILL IN CODE: {info['name']}() in {info['file']} — delete it from code")
            continue
        if m["status"] == "planned":
            now_built.append(m["id"])
        if info["args"] is not None:
            raw_in = (m["inputs"] or "").strip()
            want_pairs = cm._split_params(raw_in)
            want = [n for n, _ in want_pairs]
            if raw_in.lower() == "none" and info["args"]:
                problems.append(f"INPUTS MISMATCH: {info['name']} map=none code={info['args']}")
            elif not raw_in and info["args"] and a.spec_ready and not m["helper"]:
                problems.append(f"INPUTS EMPTY: {info['name']} has code params {info['args']} but map inputs is empty")
            elif want and want != info["args"]:
                problems.append(f"INPUTS MISMATCH: {info['name']} map={want} code={info['args']}")
            arg_types = info.get("arg_types")
            if arg_types is not None:
                for pname, ptype in want_pairs:
                    if not ptype:
                        continue
                    if pname in arg_types and cm._norm_type(ptype) != cm._norm_type(arg_types[pname]):
                        problems.append(f"TYPE MISMATCH: {info['name']}.{pname} map={ptype} code={arg_types[pname]}")
                    elif a.spec_ready and not m["helper"] and pname in info["args"] and pname not in arg_types:
                        problems.append(f"TYPE UNTYPED IN CODE: {info['name']}.{pname} declared '{ptype}' in map")
            mret, cret = (m["returns_type"] or "").strip(), info.get("returns", "")
            if mret and cret and cm._norm_type(mret) != cm._norm_type(cret):
                problems.append(f"RETURN TYPE MISMATCH: {info['name']} map={mret} code={cret}")
            elif mret and a.spec_ready and not m["helper"] and info.get("arg_types") is not None and not cret:
                problems.append(f"RETURN TYPE UNTYPED IN CODE: {info['name']} declared '{mret}' in map")
        if a.spec_ready and info.get("is_stub"):
            problems.append(f"STUB: {info['name']}() in {info['file']} has no implementation (pass / ... / NotImplementedError)")
        if a.spec_ready and not m["helper"]:
            raw_raises = (m["raises"] or "").strip()
            code_raises = (info.get("raises") or set()) - {"NotImplementedError"}
            if raw_raises.lower() == "none":
                if code_raises:
                    problems.append(f"RAISES MISMATCH: {info['name']} declares raises=none but code raises {', '.join(sorted(code_raises))}")
            elif raw_raises and code_raises:
                declared = _declared_exc_names(raw_raises)
                if declared is not None:
                    undeclared = sorted(code_raises - declared)
                    if undeclared:
                        problems.append(f"RAISES MISMATCH: {info['name']} raises undeclared {', '.join(undeclared)} (declared: {raw_raises})")
        if info["calls"] is not None:
            edge_checked.add(m["id"])
            mc = callees_by_caller.get(m["id"], set())
            if "direct_calls" in info:
                obs = _observed_py_calls(info, mc, code, code_names, ext_names, project_receivers, cm.make_qname)
            else:
                obs = info["calls"] & (code_names | ext_names)
            for c in sorted(obs - mc):
                problems.append(f"CALL NOT IN MAP: {info['name']} -> {c}")
            for c in sorted(mc - obs):
                if c in code_names or c in ext_names:
                    problems.append(f"MAP CALL MISSING IN CODE: {info['name']} -> {c}")

    rule_kinds = {k for k, _, _ in rules if k != "function"}
    for kind in sorted(rule_kinds):
        mapped = {r["name"]: r for r in rows if r["kind"] == kind}
        found = kinds.get(kind, {})
        for name, rel in sorted(found.items()):
            if name not in mapped:
                problems.append(f"IN CODE, NOT IN MAP: {kind} {name} in {rel} — plan it or remove it")
            elif mapped[name]["status"] == "removed":
                problems.append(f"REMOVED NODE STILL IN CODE: {kind} {name} in {rel}")
            elif mapped[name]["status"] == "planned":
                now_built.append(mapped[name]["id"])
        for name, r in sorted(mapped.items()):
            if name in found or r["status"] in ("removed", "deprecated"):
                continue
            if r["status"] == "planned":
                pending.append(f"{kind} {name}")
            else:
                problems.append(f"IN MAP, NOT IN CODE: {kind} {name} — deleted or renamed?")

    for r in sorted(rows, key=lambda x: x["qname"]):
        if r["kind"] in cm.NON_CODE_KINDS or r["kind"] in rule_kinds or r["status"] == "removed":
            continue
        if r["id"] not in matched:
            if r["status"] == "deprecated":
                continue
            if r["status"] == "planned":
                pending.append(r["name"])
            else:
                problems.append(f"IN MAP, NOT IN CODE: {r['name']} ({r['qname']}) — deleted or renamed?")
        elif r["kind"] == "function" and r["id"] in edge_checked and not r["entry_point"] and not r["helper"] and r["status"] == "built":
            if r["id"] not in has_caller_ids:
                problems.append(f"ORPHAN: {r['name']} has no caller in the map (mark --entry-point if intentional)")

    anchored_ids = set()
    an_sql = "SELECT a.*, n.name nname, n.status nstatus, n.slice nslice FROM anchors a JOIN nodes n ON n.id=a.node_id"
    for an in con.execute(an_sql):
        anchored_ids.add(an["node_id"])
        if an["nstatus"] == "removed" or (only_sl and an["nslice"] != only_sl):
            continue
        rel = an["file"]
        path = os.path.join(a.root, rel)
        if an["nstatus"] == "planned" and not os.path.exists(path):
            continue
        bad = cm._anchor_problem(rel, an["regex"])
        if bad:
            problems.append(f"EVIDENCE INVALID: {an['nname']} — {bad}")
            continue
        try:
            if rel not in text_cache:
                with open(path, encoding="utf-8") as fh:
                    text_cache[rel] = fh.read()
            n_found = len(re.findall(an["regex"], _strip_comments(text_cache[rel], rel), re.M))
        except OSError:
            problems.append(f"EVIDENCE LOST: {an['nname']} — file {rel} is gone")
            continue
        if n_found < an["min_count"]:
            if an["nstatus"] == "planned":
                continue
            problems.append(f"EVIDENCE LOST: {an['nname']} — /{an['regex']}/ no longer matches in {rel} (contract changed?)")

    if a.sync and now_built:
        con.executemany("UPDATE nodes SET status='built' WHERE id=?", [(i,) for i in set(now_built)])
        con.commit()
        print(f"synced: {len(set(now_built))} planned node(s) found in code are now marked built")
        now_built = []
        all_rows = con.execute("SELECT n.*, COALESCE(f.path,'') AS path FROM nodes n LEFT JOIN files f ON f.id=n.file_id").fetchall()
        rows = [r for r in all_rows if not only_sl or r["slice"] == only_sl or r["kind"] == "external"]

    if a.strict_pro:
        if not only_sl and not any(r["status"] != "removed" and (r["kind"] in cm.ENTRY_KINDS or r["entry_point"]) for r in rows):
            problems.append("PRO CONTRACT: no entry declared (route/entry/command/job node or an --entry-point function) — what does a user run?")
        for r in rows:
            if r["status"] == "removed" or (a.slice and r["slice"] and r["slice"] != a.slice):
                continue
            if r["kind"] not in cm.ENTRY_KINDS and _HTTP_ROUTE_RE.match((r["name"] or "").strip()):
                problems.append(f"PRO CONTRACT: '{r['name']}' looks like an HTTP route but uses kind '{r['kind']}' (use 'route' or 'entry')")
            if r["kind"] in cm.ENTRY_KINDS and r["id"] not in anchored_ids:
                problems.append(f"PRO CONTRACT: entry '{r['name']}' has no evidence anchor in code (add-anchor on the line that binds it)")
            if r["kind"] in ("route", "entry", "command", "job"):
                outs = entry_outs.get(r["id"], [])
                if not outs:
                    problems.append(f"PRO CONTRACT: entry '{r['name']}' has no handler (add-node --handler)")
                if not r["outputs"]:
                    problems.append(f"PRO CONTRACT: entry '{r['name']}' has no stated output")
                if not r["auth_role"]:
                    problems.append(f"PRO CONTRACT: entry '{r['name']}' missing auth_role (use 'public' or the allowed roles)")
                if any(o in cm.GENERIC_CONTEXT for o in outs):
                    problems.append(f"PRO CONTRACT: entry '{r['name']}' has a placeholder handler rule")
            restricted = r["auth_role"] and r["auth_role"].lower() not in ("public", "authenticated") and not r["auth_role"].lower().startswith("public")
            if (restricted or r["tx_boundary"]) and r["id"] not in anchored_ids:
                problems.append(f"PRO CONTRACT: '{r['name']}' claims a contract (access/transaction) with no evidence anchor (add-anchor)")
            if r["kind"] == "external":
                for ctx in ext_calls.get(r["id"], []):
                    if ctx in cm.GENERIC_CONTEXT:
                        problems.append(f"PRO CONTRACT: call into external '{r['name']}' has no expected-result rule")
            if r["tx_boundary"] == "required" and not r["test_ref"]:
                problems.append(f"PRO CONTRACT: '{r['name']}' missing test_ref")

    if a.spec_ready:
        check_spec_ready(con, rows, a.root, a.complete, problems, cm, slice_filter=a.slice)
    if hasattr(cm, "codemap_team"):
        cm.codemap_team.check_layer_rules(con, problems, slice_filter=a.slice)
    if a.complete:
        for r in rows:
            if r["status"] == "planned" and (not a.slice or r["slice"] == a.slice):
                problems.append(f"NOT BUILT: {r['name']} ({r['kind']}{', slice ' + r['slice'] if r['slice'] else ''}) — planned work remains")
    elif now_built:
        print(f"note: {len(set(now_built))} planned node(s) already exist in code — run `check --sync` to mark them built")
    if pending and not a.complete:
        print(f"planned, not built yet ({len(pending)}): " + ", ".join(sorted(pending)[:10]) + (" …" if len(pending) > 10 else ""))
    for c in cov:
        print("  ✗", c)
    if problems:
        print(f"{len(problems)} mismatch(es):")
        for p in problems:
            print("  ✗", p)
    if cov:
        sys.exit(2)
    if problems:
        sys.exit(1)
    print("✓ map and code agree")
