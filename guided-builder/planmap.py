#!/usr/bin/env python3
"""Guided Builder Planner Tracker (planmap.py) — tracks Gate 1 -> 5 inside the shared codemap.db.

Starts at Gate 1 (before Gate 3.5 coding map) with lightweight IDs, optional multi-round/mid-dev
questions (Q*), controlled slice reopen, and traceability links:
  question (Q*) / rule (R*) / journey (J*) / decision (D*) / entity (E*) / role (ROLE*) / slice (S*)
  -> codemap.nodes -> test_ref (path::test_name)

Stdlib only, domain-neutral, language-neutral. Shares state/journal/nodes with codemap.py.
Commands:
  init | set | add | approve | next-questions | answer | reopen | link | status | check-gate | advance | export-md
"""
import argparse, datetime, json, math, os, re, sqlite3, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import codemap

ITEM_KINDS = ("rule", "journey", "decision", "entity", "role", "slice", "question")
LINK_TYPES = ("plan", "node", "test")
TIERS = ("prototype", "internal", "pro")
GATES = ("1", "2", "3", "3.5", "4", "5")
LIFECYCLE_KEYS = ("create", "list", "edit", "archive", "visible")

PLAN_SCHEMA = """
CREATE TABLE IF NOT EXISTS plan_items(
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  gate INTEGER NOT NULL,
  title TEXT NOT NULL,
  detail TEXT DEFAULT '',
  slice TEXT DEFAULT '',
  approved INTEGER NOT NULL DEFAULT 0,
  approval_quote TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'open',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plan_links(
  plan_id TEXT NOT NULL REFERENCES plan_items(id) ON DELETE CASCADE,
  target_type TEXT NOT NULL,
  target_ref TEXT NOT NULL,
  note TEXT DEFAULT '',
  PRIMARY KEY(plan_id, target_type, target_ref)
);
CREATE TABLE IF NOT EXISTS slice_deps(
  slice_id TEXT NOT NULL,
  depends_on TEXT NOT NULL,
  reason TEXT DEFAULT '',
  PRIMARY KEY(slice_id, depends_on)
);
"""


def open_db(path):
    con = codemap.db(path)
    con.executescript(PLAN_SCHEMA)
    pcols = {r[1] for r in con.execute("PRAGMA table_info(plan_items)")}
    if "slice" not in pcols:
        con.execute("ALTER TABLE plan_items ADD COLUMN slice TEXT DEFAULT ''")
    if "approval_quote" not in pcols:
        con.execute("ALTER TABLE plan_items ADD COLUMN approval_quote TEXT DEFAULT ''")
    con.execute("CREATE INDEX IF NOT EXISTS idx_plan_items_slice ON plan_items(slice)")
    return con


def _now():
    return datetime.datetime.now().isoformat(timespec="minutes")


def _state(con):
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM state")}


def _set_state(con, key, value):
    con.execute(
        "INSERT INTO state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def _log(con, text, actor=""):
    con.execute("INSERT INTO journal(ts,text) VALUES(?,?)", (_now(), codemap.codemap_team.tag_actor(text, actor)))


QUOTE_PLACEHOLDERS = {"", "todo", "tbd", "fixme", "n/a", "na", "none", "?", "-", "...", "later", "tba", "placeholder"}


def _valid_quote(raw):
    q = (raw or "").strip()
    return bool(q) and q.lower() not in QUOTE_PLACEHOLDERS and any(ch.isalnum() for ch in q)


def _validate_entity_detail(detail):
    if not detail.strip():
        return "entity requires --detail JSON with keys: " + ", ".join(LIFECYCLE_KEYS)
    try:
        obj = json.loads(detail)
    except json.JSONDecodeError as exc:
        return f"entity --detail must be valid JSON: {exc}"
    if not isinstance(obj, dict):
        return "entity --detail JSON must be an object"
    missing = [k for k in LIFECYCLE_KEYS if not isinstance(obj.get(k), str) or not obj.get(k).strip()]
    if missing:
        return "entity lifecycle missing/blank field(s): " + ", ".join(missing)
    weak = []
    for k in LIFECYCLE_KEYS:
        v = obj[k].strip()
        if codemap._is_placeholder(v) or len(v) < 2 or re.match(r"^(?:n/?a|none)\s*[\u2014\u2013:-]?\s*$", v, re.I):
            weak.append(f"{k}={v!r}")
    if weak:
        return "entity lifecycle field(s) need concrete text or 'N/A — <reason>': " + ", ".join(weak)
    return ""


def _resolve_node(con, ref):
    r = con.execute("SELECT qname, name, test_ref, status FROM nodes WHERE qname=?", (ref,)).fetchone()
    if r:
        return r
    rows = con.execute("SELECT qname, name, test_ref, status FROM nodes WHERE name=?", (ref,)).fetchall()
    if len(rows) == 1:
        return rows[0]
    if rows:
        sys.exit(f"ambiguous node '{ref}'; use qualified name: " + ", ".join(x["qname"] for x in rows))
    return None


def cmd_init(a):
    con = open_db(a.db)
    if _state(con).get("tier"):
        sys.exit("planner already initialized for this map; change tier with `set --key tier` (resets approvals) instead of re-init")
    _set_state(con, "gate", "1")
    _set_state(con, "tier", a.tier)
    _set_state(con, "goal", a.goal.strip())
    if a.users:
        _set_state(con, "users", a.users.strip())
    if a.lang_dir:
        _set_state(con, "lang_dir", a.lang_dir.strip())
    _log(con, f"planner initialized: gate=1 tier={a.tier}")
    con.commit()
    print(f"planner ready: {a.db} (gate=1, tier={a.tier})")


def _gate_idx(g):
    return GATES.index(g) if g in GATES else -1


def _reset_from(con, target, slice_id=""):
    """Reset approvals for items at gate >= ceil(target) (questions keep their recorded answers)."""
    floor_gate = math.ceil(float(target))
    if slice_id:
        n = con.execute("UPDATE plan_items SET approved=0 WHERE kind<>'question' AND (id=? OR (slice=? AND gate>=?))",
                        (slice_id, slice_id, floor_gate)).rowcount
    else:
        n = con.execute("UPDATE plan_items SET approved=0 WHERE kind<>'question' AND gate>=?", (floor_gate,)).rowcount
        for g in range(floor_gate, 4):
            con.execute("DELETE FROM state WHERE key=?", (f"gate{g}_approved_at",))
    return n


def cmd_set(a):
    con = open_db(a.db)
    key, val = a.key.strip(), a.value.strip()
    if key == "gate":
        sys.exit("use `advance --to <gate>` (forward) or `reopen` (backward) instead of setting gate directly")
    if key.endswith("_approved_at") or key.startswith("slice:"):
        sys.exit(f"'{key}' is managed by approve/advance/reopen and cannot be set directly")
    if key == "tier":
        if val not in TIERS:
            sys.exit(f"tier must be one of: {', '.join(TIERS)}")
        old = _state(con).get("tier", "")
        if old and old != val:
            n = con.execute("UPDATE plan_items SET approved=0 WHERE kind<>'question'").rowcount
            con.execute("DELETE FROM state WHERE key LIKE 'gate%\\_approved\\_at' ESCAPE '\\' OR key LIKE 'slice:%'")
            _set_state(con, "gate", "1")
            _log(con, f"tier changed {old} -> {val}: {n} approval(s) reset, gate back to 1")
            print(f"tier changed {old} -> {val}: approvals reset ({n}), gate = 1 — re-run the gates under the new tier")
    _set_state(con, key, val)
    con.commit()
    print(f"state {key} = {val}")


def cmd_add(a):
    con = open_db(a.db)
    if int(a.gate) == 4 and a.kind != "question":
        sys.exit("gate 4 items in planmap must have --kind question (mid-development questions)")
    if a.kind == "entity":
        err = _validate_entity_detail(a.detail)
        if err:
            sys.exit(err)
    sl = a.slice.strip() or (a.id.strip() if a.kind == "slice" else "")
    prev = con.execute("SELECT kind, gate FROM plan_items WHERE id=?", (a.id.strip(),)).fetchone()
    if prev and (prev["kind"] != a.kind or int(prev["gate"]) != int(a.gate)):
        sys.exit(f"{a.id} already exists as {prev['kind']} at gate {prev['gate']}; kind and gate are immutable — use a new id")
    con.execute(
        """INSERT INTO plan_items(id,kind,gate,title,detail,slice,approved,status,created_at)
           VALUES(?,?,?,?,?,?,0,'open',?)
           ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, gate=excluded.gate,
             title=excluded.title, detail=excluded.detail, slice=excluded.slice,
             status=CASE WHEN plan_items.title=excluded.title AND plan_items.detail=excluded.detail
               AND plan_items.kind=excluded.kind AND plan_items.gate=excluded.gate
               AND plan_items.slice=excluded.slice
               THEN plan_items.status ELSE 'open' END,
             approved=CASE WHEN plan_items.title=excluded.title AND plan_items.detail=excluded.detail
               AND plan_items.kind=excluded.kind AND plan_items.gate=excluded.gate
               AND plan_items.slice=excluded.slice
               THEN plan_items.approved ELSE 0 END""",
        (a.id.strip(), a.kind, int(a.gate), a.title.strip(), a.detail.strip(), sl, _now()),
    )
    con.commit()
    print(f"plan item: {a.id} [{a.kind}, gate {a.gate}{', slice ' + sl if sl else ''}]")


def cmd_approve(a):
    con = open_db(a.db)
    quote = a.quote.strip()
    if not _valid_quote(quote):
        sys.exit("--quote must record the user's actual approval reply (non-placeholder; e.g. 'ok', 'تمام', or exact words)")
    if a.id:
        row = con.execute("SELECT kind FROM plan_items WHERE id=?", (a.id,)).fetchone()
        if not row:
            sys.exit(f"unknown plan item: {a.id}")
        if row["kind"] == "question":
            sys.exit(f"cannot approve question {a.id} without an answer; use `answer --id {a.id} --answer \"...\" --quote \"...\"`")
        n = con.execute("UPDATE plan_items SET approved=1, approval_quote=? WHERE id=?", (quote, a.id)).rowcount
        _log(con, f"approved plan item {a.id} (quote: {quote[:80]})", getattr(a, "actor", ""))
    elif a.gate is not None:
        sl = a.slice.strip()
        if sl:
            n = con.execute("UPDATE plan_items SET approved=1, approval_quote=? WHERE gate=? AND kind<>'question' AND (slice IN ('', ?) OR id=?)",
                            (quote, int(a.gate), sl, sl)).rowcount
            _log(con, f"approved gate {a.gate} for slice {sl} ({n} item(s), quote: {quote[:80]})", getattr(a, "actor", ""))
        else:
            n = con.execute("UPDATE plan_items SET approved=1, approval_quote=? WHERE gate=? AND kind<>'question'", (quote, int(a.gate))).rowcount
            _set_state(con, f"gate{a.gate}_approved_at", _now())
            _set_state(con, f"gate{a.gate}_approved_quote", quote)
            _log(con, f"approved gate {a.gate} ({n} item(s), quote: {quote[:80]})", getattr(a, "actor", ""))
    else:
        sys.exit("pass --id or --gate")
    con.commit()
    print(f"approved: {n}")


def cmd_next_questions(a):
    con = open_db(a.db)
    if a.batch < 1:
        sys.exit("--batch must be >= 1")
    conds = ["kind='question'", "(status<>'answered' OR approved=0)"]
    params = []
    if a.gate is not None:
        conds.append("gate=?")
        params.append(int(a.gate))
    if a.slice.strip():
        conds.append("slice IN ('', ?)")
        params.append(a.slice.strip())
    sql = f"SELECT id, gate, slice, title FROM plan_items WHERE {' AND '.join(conds)} ORDER BY gate ASC, (slice<>'') ASC, id ASC"
    rows = con.execute(sql, params).fetchall()
    shown = rows[:a.batch]
    print(f"open questions: {len(rows)} remaining (showing {len(shown)})")
    for r in shown:
        sl = f", slice {r['slice']}" if r["slice"] else ""
        print(f"  - [{r['id']} | gate {r['gate']}{sl}] {r['title']}")


def cmd_answer(a):
    con = open_db(a.db)
    row = con.execute("SELECT kind FROM plan_items WHERE id=?", (a.id,)).fetchone()
    if not row:
        sys.exit(f"unknown plan item: {a.id}")
    if row["kind"] != "question":
        sys.exit(f"{a.id} is a '{row['kind']}', not a 'question'")
    ans = a.answer.strip()
    quote = a.quote.strip()
    if codemap._is_placeholder(ans):
        sys.exit("answer must be a concrete non-placeholder decision")
    if not _valid_quote(quote):
        sys.exit("--quote must record the user's actual reply verbatim (non-placeholder)")
    con.execute("UPDATE plan_items SET detail=?, status='answered', approved=1, approval_quote=? WHERE id=?", (ans, quote, a.id))
    _log(con, f"answered {a.id}: {ans[:100]} (quote: {quote[:80]})", getattr(a, "actor", ""))
    con.commit()
    print(f"answered: {a.id}")


def cmd_reopen(a):
    con = open_db(a.db)
    reason = a.reason.strip()
    if codemap._is_placeholder(reason):
        sys.exit("--reason must say why (ideally the question id, e.g. 'Q16: ...')")
    st = _state(con)
    sl = a.slice.strip()
    if sl:
        row = con.execute("SELECT kind FROM plan_items WHERE id=?", (sl,)).fetchone()
        if not row or row["kind"] != "slice":
            sys.exit(f"unknown slice: {sl}")
        cur = st.get(f"slice:{sl}:gate", st.get("gate", "1"))
    else:
        cur = st.get("gate", "1")
    if _gate_idx(a.to) >= _gate_idx(cur):
        sys.exit(f"reopen only moves backward (current {cur}, requested {a.to}); use advance to move forward")
    n_appr = _reset_from(con, a.to, sl)
    n_nodes = 0
    if float(a.to) <= 3.5:
        q = "UPDATE nodes SET status='planned' WHERE status='built'" + (" AND slice=?" if sl else "")
        n_nodes = con.execute(q, (sl,) if sl else ()).rowcount
    if sl:
        _set_state(con, f"slice:{sl}:gate", a.to)
    else:
        _set_state(con, "gate", a.to)
        for k in [k for k in st if k.startswith("slice:") and k.endswith(":gate") and _gate_idx(st[k]) > _gate_idx(a.to)]:
            _set_state(con, k, a.to)
    label = f"slice {sl}" if sl else "project"
    _log(con, f"reopened {label} {cur} -> gate {a.to}: {reason} ({n_appr} approval(s) reset, {n_nodes} node(s) back to planned)", getattr(a, "actor", ""))
    con.commit()
    print(f"reopened {label}: {cur} -> {a.to}; {n_appr} approval(s) reset, {n_nodes} node(s) back to planned — re-approve, update map, re-sync")


def _has_dep_cycle(con, src, target):
    """True if `target` already transitively depends on `src` (adding src -> target would cycle)."""
    adj = {}
    for r in con.execute("SELECT slice_id, depends_on FROM slice_deps"):
        adj.setdefault(r["slice_id"], []).append(r["depends_on"])
    seen, stack = set(), [target]
    while stack:
        cur = stack.pop()
        if cur == src:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(adj.get(cur, ()))
    return False


def cmd_add_dep(a):
    con = open_db(a.db)
    sl, dep = a.slice.strip(), a.needs.strip()
    if sl == dep:
        sys.exit("a slice cannot depend on itself")
    for x in (sl, dep):
        row = con.execute("SELECT kind FROM plan_items WHERE id=?", (x,)).fetchone()
        if not row or row["kind"] != "slice":
            sys.exit(f"unknown slice '{x}' (register with add --id {x} --kind slice --gate 3)")
    if _has_dep_cycle(con, sl, dep):
        sys.exit(f"CIRCULAR SLICE DEPENDENCY: {sl} -> {dep} creates a cycle")
    con.execute("INSERT OR REPLACE INTO slice_deps(slice_id,depends_on,reason) VALUES(?,?,?)", (sl, dep, a.reason.strip()))
    _log(con, f"slice dep: {sl} depends_on {dep}" + (f" ({a.reason.strip()})" if a.reason.strip() else ""), getattr(a, "actor", ""))
    con.commit()
    print(f"dep: {sl} depends_on {dep}")


def cmd_link(a):
    con = open_db(a.db)
    if not con.execute("SELECT 1 FROM plan_items WHERE id=?", (a.id,)).fetchone():
        sys.exit(f"unknown plan item: {a.id}")
    ttype, _, tref = a.to.partition(":")
    ttype, tref = ttype.strip(), tref.strip()
    if ttype not in LINK_TYPES or not tref:
        sys.exit("target must be plan:<id>, node:<name>, or test:<path::test_name>")
    if ttype == "plan" and not con.execute("SELECT 1 FROM plan_items WHERE id=?", (tref,)).fetchone():
        sys.exit(f"unknown target plan item: {tref}")
    if ttype == "node":
        row = _resolve_node(con, tref)
        if not row:
            sys.exit(f"unknown target node: {tref}")
        tref = row["qname"]
    if ttype == "test":
        err = codemap._check_test_ref(".", tref, require_exists=False)
        if err:
            sys.exit(f"invalid test link: {err}")
    con.execute(
        "INSERT OR IGNORE INTO plan_links(plan_id,target_type,target_ref,note) VALUES(?,?,?,?)",
        (a.id, ttype, tref, a.note.strip()),
    )
    con.execute("UPDATE plan_items SET status='linked' WHERE id=? AND status='open' AND kind<>'question'", (a.id,))
    con.commit()
    print(f"linked: {a.id} -> {ttype}:{tref}")


def _links_by_item(con):
    out = {}
    for r in con.execute("SELECT plan_id, target_type, target_ref, note FROM plan_links ORDER BY plan_id, target_type, target_ref"):
        out.setdefault(r["plan_id"], []).append(dict(r))
    return out


def _in_slice_scope(item, slice_id):
    if not slice_id:
        return True
    if item["kind"] == "slice":
        return item["id"] == slice_id
    return item.get("slice", "") in ("", slice_id)


def _codemap_check_issues(db_path, root, tier, slice_id):
    """Gate 5 must be proven by the code, not by status flags: run the real codemap check."""
    cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "codemap.py"), "check",
           "--db", db_path, "--root", root, "--complete"]
    if tier in ("internal", "pro"):
        cmd += ["--strict-pro", "--spec-ready"]
    if slice_id:
        cmd += ["--slice", slice_id]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0:
        return []
    lines = [ln.strip() for ln in (r.stdout + r.stderr).splitlines() if ln.strip()]
    return [f"G5: codemap check failed (rc={r.returncode}): {ln}" for ln in lines[-8:]]


def _gate_issues(con, target, root, slice_id="", db_path=""):
    st = _state(con)
    tier = st.get("tier", "")
    is_full = tier in ("internal", "pro")
    all_items = [dict(r) for r in con.execute("SELECT * FROM plan_items ORDER BY gate, kind, id")]
    items = [x for x in all_items if _in_slice_scope(x, slice_id)]
    item_by_id = {x["id"]: x for x in all_items}
    links = _links_by_item(con)
    idx = {"2": 1, "3": 2, "3.5": 3, "4": 4, "5": 5}[target]
    issues = [] if tier in TIERS else [f"G1: invalid or missing tier '{tier}' (run init)"]
    max_q_gate = {1: 1, 2: 2, 3: 3, 4: 3, 5: 4}[idx]
    for x in items:
        if x["kind"] == "question" and x["gate"] <= max_q_gate and (x["status"] != "answered" or not x["approved"]):
            issues.append(f"G{x['gate']}: open question {x['id']} unanswered (run answer --id {x['id']} --answer ...)")

    if idx >= 1:  # leaving Gate 1
        for key in ("tier", "goal") + (("users",) if is_full else ()):
            if not st.get(key, "").strip():
                issues.append(f"G1: missing state '{key}'")
        g1 = [x for x in items if x["gate"] == 1 and x["kind"] != "question"]
        if is_full and not any(x["kind"] == "rule" for x in g1):
            issues.append("G1: need at least one must-never-break rule (--kind rule --gate 1)")
        if is_full and not any(x["kind"] == "journey" for x in g1):
            issues.append("G1: need at least one Day-1 journey (--kind journey --gate 1)")
        for x in g1:
            if not x["approved"]:
                issues.append(f"G1: item {x['id']} not approved")
        if not st.get("gate1_approved_at") and not (g1 and all(x["approved"] for x in g1)):
            issues.append("G1: Gate 1 not approved (run approve --gate 1)")

    if idx >= 2:  # leaving Gate 2
        for key in ("build_decision", "stack_choice"):
            if not st.get(key, "").strip():
                issues.append(f"G2: missing state '{key}'")
        g2 = [x for x in items if x["gate"] == 2 and x["kind"] != "question"]
        if is_full and not any(x["kind"] == "decision" for x in g2):
            issues.append("G2: need at least one decision item (--kind decision --gate 2)")
        for x in g2:
            if not x["approved"]:
                issues.append(f"G2: item {x['id']} not approved")

    if idx >= 3:  # leaving Gate 3
        g3 = [x for x in items if x["gate"] == 3 and x["kind"] != "question"]
        if slice_id and (slice_id not in item_by_id or item_by_id[slice_id]["kind"] != "slice"):
            issues.append(f"G3: unknown slice '{slice_id}' (register with add --id {slice_id} --kind slice --gate 3)")
        if is_full:
            if not any(x["kind"] == "entity" for x in g3) and not st.get("no_entities", "").strip():
                issues.append("G3: need at least one entity (or set no_entities reason)")
            if not any(x["kind"] == "role" for x in g3) and not st.get("no_roles", "").strip():
                issues.append("G3: need at least one role (or set no_roles reason)")
            if not any(x["kind"] == "slice" for x in g3):
                issues.append("G3: need at least one slice (--kind slice --gate 3)")
        for x in g3:
            if x["kind"] == "entity":
                err = _validate_entity_detail(x["detail"])
                if err:
                    issues.append(f"G3: {x['id']} — {err}")
            if not x["approved"]:
                issues.append(f"G3: item {x['id']} not approved")

    if idx >= 4:  # leaving Gate 3.5 -> Gate 4 (before coding!)
        if slice_id:
            for dep in con.execute("SELECT depends_on, reason FROM slice_deps WHERE slice_id=? ORDER BY depends_on", (slice_id,)):
                dg = st.get(f"slice:{dep['depends_on']}:gate", st.get("gate", "1"))
                if dg != "5":
                    why = f" ({dep['reason']})" if dep["reason"] else ""
                    issues.append(f"G{target}: slice {slice_id} depends on {dep['depends_on']} (currently gate {dg}, need 5){why}")
        all_rows = con.execute("SELECT n.*, COALESCE(f.path,'') AS path FROM nodes n LEFT JOIN files f ON f.id=n.file_id WHERE n.status NOT IN ('removed')").fetchall()
        rows = [r for r in all_rows if not slice_id or r["slice"] == slice_id]
        node_map = {r["qname"]: r for r in all_rows}
        slices_in_nodes = {r["slice"] for r in all_rows if r["slice"]}
        if is_full:
            if not rows:
                issues.append(f"G3.5: codemap has no planned nodes yet{f' for slice {slice_id}' if slice_id else ''}")
            spec_probs = []
            codemap._check_spec_ready(con, rows, root, complete=False, problems=spec_probs, slice_filter=slice_id)
            issues.extend(f"G3.5: {p}" for p in spec_probs)
            for x in items:
                il = links.get(x["id"], [])
                if x["kind"] == "rule":
                    has_test = any(l["target_type"] == "test" for l in il) or any(
                        l["target_type"] == "node" and l["target_ref"] in node_map and bool(node_map[l["target_ref"]]["test_ref"])
                        for l in il
                    )
                    if not has_test:
                        issues.append(f"G3.5: rule {x['id']} has no linked test (or node with test_ref)")
                elif x["kind"] in ("journey", "entity"):
                    if not any(l["target_type"] == "node" for l in il):
                        issues.append(f"G3.5: {x['kind']} {x['id']} has no linked node")
                elif x["kind"] == "slice":
                    if x["id"] not in slices_in_nodes and not any(l["target_type"] == "node" for l in il):
                        issues.append(f"G3.5: slice {x['id']} has no planned nodes")

    if idx >= 5:  # leaving Gate 4 -> Gate 5
        if slice_id:
            planned = [r["name"] for r in con.execute("SELECT name FROM nodes WHERE status='planned' AND slice=?", (slice_id,))]
        else:
            planned = [r["name"] for r in con.execute("SELECT name FROM nodes WHERE status='planned'")]
            for k, v in sorted(st.items()):
                if k.startswith("slice:") and k.endswith(":gate") and v != "5":
                    sl_nm = k.split(":", 2)[1]
                    issues.append(f"G5: slice {sl_nm} is at gate {v}, not 5 (re-advance --slice {sl_nm} --to 5)")
        for nm in planned:
            issues.append(f"G4: node still planned, not built: {nm}")
        scoped_ids = {x["id"] for x in items}
        for pid, plist in links.items():
            if pid not in scoped_ids:
                continue
            for l in plist:
                if l["target_type"] == "test":
                    err = codemap._check_test_ref(root, l["target_ref"], require_exists=True)
                    if err:
                        issues.append(f"G5: test link on {pid} — {err}")
        if db_path:
            issues.extend(_codemap_check_issues(db_path, root, tier, slice_id))
    return issues


def _current_gate(st, slice_id):
    return st.get(f"slice:{slice_id}:gate", st.get("gate", "1")) if slice_id else st.get("gate", "1")


def cmd_check_gate(a):
    con = open_db(a.db)
    sl = a.slice.strip()
    label = f"{a.to} (slice {sl})" if sl else a.to
    issues = _gate_issues(con, a.to, a.root, sl, a.db)
    if issues:
        print(f"GATE -> {label}: FAIL ({len(issues)} issue(s))")
        for i in issues:
            print("  ✗", i)
        sys.exit(1)
    print(f"GATE -> {label}: PASS")


def cmd_advance(a):
    con = open_db(a.db)
    sl = a.slice.strip()
    label = f"{a.to} (slice {sl})" if sl else a.to
    cur = _current_gate(_state(con), sl)
    if _gate_idx(a.to) <= _gate_idx(cur):
        sys.exit(f"advance only moves forward (current {cur}, requested {a.to}); use `reopen --reason ...` to go back")
    issues = _gate_issues(con, a.to, a.root, sl, a.db)
    if issues:
        print(f"CANNOT ADVANCE -> {label}: ({len(issues)} issue(s))")
        for i in issues:
            print("  ✗", i)
        sys.exit(1)
    if sl:
        _set_state(con, f"slice:{sl}:gate", a.to)
        _log(con, f"advanced slice {sl} to gate {a.to}", getattr(a, "actor", ""))
    else:
        _set_state(con, "gate", a.to)
        _log(con, f"advanced to gate {a.to}", getattr(a, "actor", ""))
    con.commit()
    print(f"advanced: {'slice:' + sl + ':gate' if sl else 'gate'} = {a.to}")


def cmd_status(a):
    con = open_db(a.db)
    st = _state(con)
    sl = a.slice.strip()
    q = "SELECT kind, approved FROM plan_items" + (" WHERE slice IN ('', ?) OR id=?" if sl else "")
    items = con.execute(q, (sl, sl) if sl else ()).fetchall()
    counts = {}
    unapproved = 0
    for r in items:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
        if not r["approved"]:
            unapproved += 1
    links = _links_by_item(con)
    uq = "SELECT id FROM plan_items WHERE kind IN ('rule','journey','entity')" + (" AND slice IN ('', ?)" if sl else "")
    unlinked = con.execute(uq, (sl,) if sl else ()).fetchall()
    unlinked_ids = [r["id"] for r in unlinked if not links.get(r["id"])]
    oq = "SELECT id FROM plan_items WHERE kind='question' AND (status<>'answered' OR approved=0)" + (" AND slice IN ('', ?)" if sl else "")
    open_qs = [r["id"] for r in con.execute(oq, (sl,) if sl else ()).fetchall()]
    slice_gates = [f"{k.split(':')[1]}={v}" for k, v in sorted(st.items()) if k.startswith("slice:") and k.endswith(":gate")]
    print(f"gate: {st.get('gate', '-')}   tier: {st.get('tier', '-')}   goal: {st.get('goal', '-')}"
          + (f"   slices: {', '.join(slice_gates)}" if slice_gates else ""))
    print("items: " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "none") + f"   unapproved={unapproved}")
    if open_qs:
        shown_q = ", ".join(open_qs[:15]) + (f" (+{len(open_qs) - 15} more)" if len(open_qs) > 15 else "")
        print("open_questions: " + shown_q)
    if unlinked_ids:
        shown = ", ".join(unlinked_ids[:15]) + (f" (+{len(unlinked_ids) - 15} more)" if len(unlinked_ids) > 15 else "")
        print("unlinked: " + shown)
    deps = con.execute("SELECT slice_id, depends_on FROM slice_deps ORDER BY slice_id, depends_on").fetchall()
    if deps:
        print("deps: " + ", ".join(f"{r['slice_id']}->{r['depends_on']}" for r in deps))
    for ln in codemap.codemap_team.team_digest_lines(con):
        print(ln)
    for r in con.execute("SELECT ts, text FROM journal ORDER BY id DESC LIMIT 3"):
        print(f"log {r['ts']}: {r['text']}")


def cmd_export_md(a):
    con = open_db(a.db)
    st = _state(con)
    links = _links_by_item(con)
    items = con.execute("SELECT * FROM plan_items ORDER BY gate, kind, id").fetchall()
    lines = [
        "# Project Brief & Traceable Plan (generated from codemap.db — do not edit by hand)\n",
        f"- **Gate:** {st.get('gate', '-')}",
        f"- **Tier:** {st.get('tier', '-')}",
        f"- **Goal:** {st.get('goal', '-')}",
        f"- **Users:** {st.get('users', '-')}",
        f"- **Language/Dir:** {st.get('lang_dir', '-')}",
        f"- **Build decision:** {st.get('build_decision', '-')}",
        f"- **Stack choice:** {st.get('stack_choice', '-')}\n",
        "## Items & Traceability\n",
        "| ID | Gate | Kind | Approved | Quote | Title | Links |",
        "|---|---|---|---|---|---|---|",
    ]
    for x in items:
        lstr = ", ".join(f"{l['target_type']}:{l['target_ref']}" for l in links.get(x["id"], [])) or "-"
        qt = (x["approval_quote"] or "").replace("|", "\\|").strip() or "-"
        lines.append(f"| {x['id']} | {x['gate']} | {x['kind']} | {'yes' if x['approved'] else 'no'} | {qt} | {x['title']} | {lstr} |")
    entities = [x for x in items if x["kind"] == "entity"]
    if entities:
        lines += ["\n## Entity Lifecycle Matrix\n", "| ID | Entity | Create | List | Edit | Archive | Visible |", "|---|---|---|---|---|---|---|"]
        for e in entities:
            d = json.loads(e["detail"]) if e["detail"].strip() else {}
            vals = [d.get(k, "-") for k in LIFECYCLE_KEYS]
            lines.append(f"| {e['id']} | {e['title']} | " + " | ".join(vals) + " |")
    questions = [x for x in items if x["kind"] == "question"]
    if questions:
        lines += ["\n## Questions & Recorded Answers\n"]
        for q in questions:
            ans = q["detail"].strip() if (q["status"] == "answered" and q["approved"]) else "OPEN"
            sl = f", slice {q['slice']}" if q["slice"] else ""
            qt = f" (quote: {q['approval_quote']})" if (q["status"] == "answered" and q["approval_quote"]) else ""
            lines.append(f"- **{q['id']}** (gate {q['gate']}{sl}): {q['title']} — *{ans}*{qt}")
    deps = con.execute("SELECT slice_id, depends_on, reason FROM slice_deps ORDER BY slice_id, depends_on").fetchall()
    if deps:
        lines += ["\n## Slice Dependencies\n"] + [f"- **{r['slice_id']}** depends on **{r['depends_on']}**" + (f" — {r['reason']}" if r["reason"] else "") for r in deps]
    if st.get("not_yet"):
        lines += ["\n## Not yet\n", st["not_yet"]]
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"wrote {a.out}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    def add(name, fn, *args):
        s = sub.add_parser(name)
        s.add_argument("--db", required=True)
        for flags, kw in args:
            s.add_argument(*flags, **kw)
        s.set_defaults(fn=fn)
    A = lambda *f, **k: (f, k)
    add("init", cmd_init, A("--tier", choices=list(TIERS), required=True), A("--goal", required=True), A("--users", default=""), A("--lang-dir", default=""))
    add("set", cmd_set, A("--key", required=True), A("--value", required=True))
    add("add", cmd_add, A("--id", required=True), A("--kind", choices=list(ITEM_KINDS), required=True),
        A("--gate", choices=["1", "2", "3", "4"], required=True), A("--title", required=True), A("--detail", default=""), A("--slice", default=""))
    add("approve", cmd_approve, A("--id", default=""), A("--gate", choices=["1", "2", "3"], default=None), A("--slice", default=""), A("--quote", required=True), A("--actor", default=""))
    add("next-questions", cmd_next_questions, A("--gate", choices=["1", "2", "3", "4"], default=None), A("--slice", default=""), A("--batch", type=int, default=3))
    add("answer", cmd_answer, A("--id", required=True), A("--answer", required=True), A("--quote", required=True), A("--actor", default=""))
    add("reopen", cmd_reopen, A("--slice", default=""), A("--to", choices=["1", "2", "3", "3.5", "4"], default="3.5"), A("--reason", required=True), A("--actor", default=""))
    add("add-dep", cmd_add_dep, A("--slice", required=True), A("--needs", required=True), A("--reason", default=""), A("--actor", default=""))
    add("link", cmd_link, A("--id", required=True), A("--to", required=True), A("--note", default=""))
    add("status", cmd_status, A("--slice", default=""))
    add("check-gate", cmd_check_gate, A("--to", choices=list(GATES[1:]), required=True), A("--root", default="."), A("--slice", default=""))
    add("advance", cmd_advance, A("--to", choices=list(GATES[1:]), required=True), A("--root", default="."), A("--slice", default=""), A("--actor", default=""))
    add("export-md", cmd_export_md, A("--out", required=True))
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
