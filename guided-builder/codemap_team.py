"""Multi-agent and large-repo helpers for Guided Builder codemap.py (stdlib only).

Domain-neutral and language-neutral:
  * export-json: deterministic, git-mergeable snapshot compatible with `codemap.py apply-json`
  * layer_rules: project-defined forbidden directional layer edges checked by `codemap.py check`
  * slice_locks: opt-in slice ownership locks (`claim-slice` / `release-slice`) for parallel agents

Solo projects that never define layer rules or claim slices incur zero extra friction.
"""
import datetime, json, os, sys

TEAM_SCHEMA = """
CREATE TABLE IF NOT EXISTS layer_rules(
  from_layer TEXT NOT NULL,
  to_layer TEXT NOT NULL,
  reason TEXT NOT NULL,
  PRIMARY KEY(from_layer, to_layer)
);
CREATE TABLE IF NOT EXISTS slice_locks(
  slice_id TEXT PRIMARY KEY,
  actor TEXT NOT NULL,
  reason TEXT DEFAULT '',
  claimed_at TEXT NOT NULL
);
"""


def _now():
    return datetime.datetime.now().isoformat(timespec="minutes")


def _has_table(con, name):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def ensure_schema(con):
    con.executescript(TEAM_SCHEMA)


def actor_of(explicit=""):
    return ((explicit or "").strip() or os.environ.get("GUIDED_BUILDER_ACTOR", "").strip())


def tag_actor(text, actor=""):
    who = actor_of(actor)
    return f"[{who}] {text}" if who else text


def _log(con, text, actor=""):
    con.execute("INSERT INTO journal(ts,text) VALUES(?,?)", (_now(), tag_actor(text, actor)))


def add_layer_rule(con, from_layer, to_layer, reason, cm):
    fl, tl, rs = from_layer.strip(), to_layer.strip(), reason.strip()
    if not fl or not tl:
        sys.exit("--from-layer and --to-layer must be non-empty")
    if fl == tl:
        sys.exit("layer rule requires distinct layers (--from-layer != --to-layer)")
    if cm._is_placeholder(rs):
        sys.exit("layer rule requires a concrete --reason")
    ensure_schema(con)
    con.execute(
        "INSERT INTO layer_rules(from_layer,to_layer,reason) VALUES(?,?,?) "
        "ON CONFLICT(from_layer,to_layer) DO UPDATE SET reason=excluded.reason",
        (fl, tl, rs),
    )
    _log(con, f"layer rule added: {fl} -> {tl} forbidden ({rs})")


def check_layer_rules(con, problems, slice_filter=""):
    if not _has_table(con, "layer_rules"):
        return
    rules = {(r["from_layer"], r["to_layer"]): r["reason"] for r in con.execute("SELECT from_layer, to_layer, reason FROM layer_rules")}
    if not rules:
        return
    sql = (
        "SELECT c.name caller, c.layer clayer, c.slice cslice, c.status cstatus, "
        "t.name callee, t.layer tlayer, t.status tstatus, k.edge_kind "
        "FROM calls k JOIN nodes c ON c.id=k.caller_id JOIN nodes t ON t.id=k.callee_id"
    )
    for k in con.execute(sql):
        if k["cstatus"] == "removed" or k["tstatus"] == "removed":
            continue
        if slice_filter and k["cslice"] != slice_filter:
            continue
        pair = (k["clayer"], k["tlayer"])
        if pair in rules:
            problems.append(
                f"LAYER VIOLATION: {k['caller']} ({k['clayer']}) -> {k['callee']} ({k['tlayer']}) "
                f"[{k['edge_kind']}] forbidden: {rules[pair]}"
            )


def claim_slice(con, slice_id, actor, reason="", force=False):
    sl, who, rs = slice_id.strip(), actor_of(actor), reason.strip()
    if not sl:
        sys.exit("--slice must be non-empty")
    if not who:
        sys.exit("claim-slice requires --actor (or GUIDED_BUILDER_ACTOR env var)")
    ensure_schema(con)
    cur = con.execute("SELECT actor, claimed_at FROM slice_locks WHERE slice_id=?", (sl,)).fetchone()
    if cur and cur["actor"] != who:
        if not force:
            sys.exit(f"SLICE LOCKED: '{sl}' is claimed by '{cur['actor']}' since {cur['claimed_at']} — pass --force --reason to take over")
        if not rs or rs.lower() in ("todo", "tbd", "n/a", "na", "-", "?"):
            sys.exit("--force takeover requires a concrete --reason")
    con.execute(
        "INSERT INTO slice_locks(slice_id,actor,reason,claimed_at) VALUES(?,?,?,?) "
        "ON CONFLICT(slice_id) DO UPDATE SET actor=excluded.actor, reason=excluded.reason, claimed_at=excluded.claimed_at",
        (sl, who, rs, _now()),
    )
    prev = f" (took over from {cur['actor']}: {rs})" if (cur and cur["actor"] != who) else (f" ({rs})" if rs else "")
    _log(con, f"claimed slice {sl}{prev}", who)


def release_slice(con, slice_id, actor, force=False):
    sl, who = slice_id.strip(), actor_of(actor)
    if not who:
        sys.exit("release-slice requires --actor (or GUIDED_BUILDER_ACTOR env var)")
    ensure_schema(con)
    cur = con.execute("SELECT actor FROM slice_locks WHERE slice_id=?", (sl,)).fetchone()
    if not cur:
        return False
    if cur["actor"] != who and not force:
        sys.exit(f"SLICE LOCKED: '{sl}' is owned by '{cur['actor']}', not '{who}' — pass --force to release")
    con.execute("DELETE FROM slice_locks WHERE slice_id=?", (sl,))
    _log(con, f"released slice {sl}" + (f" (forced from {cur['actor']})" if cur["actor"] != who else ""), who)
    return True


def check_slice_lock_for_build(con, slice_ids, actor=""):
    if not _has_table(con, "slice_locks"):
        return
    who = actor_of(actor)
    for sl in sorted({s for s in slice_ids if s}):
        row = con.execute("SELECT actor, claimed_at FROM slice_locks WHERE slice_id=?", (sl,)).fetchone()
        if row and row["actor"] != who:
            got = f"'{who}'" if who else "no actor"
            sys.exit(
                f"SLICE LOCKED: '{sl}' is owned by '{row['actor']}' since {row['claimed_at']} (got {got}) "
                f"— pass --actor {row['actor']} or release-slice first"
            )


def export_json(con, cm, out_path):
    """Export sorted, merge-friendly JSON compatible with `codemap.py apply-json` (excludes reserved state keys)."""
    ensure_schema(con)
    files = [{"kind": r["kind"], "path": r["path"]} for r in con.execute("SELECT path, kind FROM files ORDER BY path")]
    anchors_by_node = {}
    for a in con.execute("SELECT node_id, file, regex, min_count FROM anchors ORDER BY node_id, file, regex"):
        anchors_by_node.setdefault(a["node_id"], []).append({"file": a["file"], "min_count": a["min_count"], "regex": a["regex"]})
    nodes, externals = [], []
    sql = "SELECT n.*, COALESCE(f.path,'') AS path FROM nodes n LEFT JOIN files f ON f.id=n.file_id ORDER BY n.qname"
    for n in con.execute(sql):
        if n["kind"] == "external":
            externals.append({
                "inputs": n["inputs"], "library": n["library"], "name": n["name"],
                "notes": n["notes"], "outputs": n["outputs"], "slice": n["slice"], "status": n["status"],
            })
            continue
        item = {
            "auth_role": n["auth_role"], "class": n["class_name"], "entry_point": bool(n["entry_point"]),
            "file": n["path"], "helper": bool(n["helper"]), "inputs": n["inputs"], "kind": n["kind"],
            "layer": n["layer"], "module": n["module"], "name": n["name"], "notes": n["notes"],
            "outputs": n["outputs"], "post": n["post"], "pre": n["pre"], "raises": n["raises"],
            "returns_type": n["returns_type"], "slice": n["slice"], "status": n["status"],
            "test_ref": n["test_ref"], "tx_boundary": n["tx_boundary"],
        }
        if n["id"] in anchors_by_node:
            item["anchors"] = anchors_by_node[n["id"]]
        nodes.append(item)
    calls = [
        {"callee": r["callee"], "caller": r["caller"], "context": r["context"],
         "edge_kind": r["edge_kind"], "result_goes": r["result_goes"]}
        for r in con.execute(
            "SELECT c.qname caller, t.qname callee, k.edge_kind, k.context, k.result_goes "
            "FROM calls k JOIN nodes c ON c.id=k.caller_id JOIN nodes t ON t.id=k.callee_id "
            "ORDER BY c.qname, t.qname, k.edge_kind, k.context"
        )
    ]
    rules = [{"glob": r["glob"], "kind": r["kind"], "regex": r["regex"]} for r in con.execute("SELECT kind, glob, regex FROM rules ORDER BY kind, glob, regex")]
    ignores = [{"glob": r["glob"], "reason": r["reason"]} for r in con.execute("SELECT glob, reason FROM ignores ORDER BY glob")]
    test_globs = [{"glob": r["glob"], "reason": r["reason"]} for r in con.execute("SELECT glob, reason FROM test_globs ORDER BY glob")]
    layer_rules = [
        {"from_layer": r["from_layer"], "reason": r["reason"], "to_layer": r["to_layer"]}
        for r in con.execute("SELECT from_layer, to_layer, reason FROM layer_rules ORDER BY from_layer, to_layer")
    ]
    state = {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM state ORDER BY key") if not cm._reserved_key(r["key"])}
    payload = {
        "calls": calls, "externals": externals, "files": files, "ignores": ignores,
        "layer_rules": layer_rules, "nodes": nodes, "rules": rules, "state": state, "test_globs": test_globs,
    }
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if out_path == "-":
        sys.stdout.write(text)
    else:
        parent = os.path.dirname(os.path.abspath(out_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(text)
    return {k: len(v) for k, v in payload.items()}


def team_digest_lines(con):
    lines = []
    if _has_table(con, "layer_rules"):
        lr = con.execute("SELECT from_layer, to_layer, reason FROM layer_rules ORDER BY from_layer, to_layer").fetchall()
        if lr:
            lines.append("== layer rules ==")
            lines += [f"  forbid {r['from_layer']} -> {r['to_layer']}: {r['reason']}" for r in lr]
    if _has_table(con, "slice_locks"):
        lk = con.execute("SELECT slice_id, actor, claimed_at FROM slice_locks ORDER BY slice_id").fetchall()
        if lk:
            lines.append("== slice locks ==")
            lines += [f"  {r['slice_id']}: {r['actor']} (since {r['claimed_at']})" for r in lk]
    return lines
