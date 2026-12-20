#!/usr/bin/env python3
"""Batch import tests: valid batch, invalid batch rollback, chains after."""
import json, os, sqlite3, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CM = [sys.executable, os.path.join(HERE, "codemap.py")]

def run(db, *args, ok=True):
    r = subprocess.run(CM + list(args) + ["--db", db], capture_output=True, text=True)
    assert (r.returncode == 0) == ok, f"{args}: rc={r.returncode}\n{r.stdout}{r.stderr}"
    return r.stdout + r.stderr

def counts(db):
    con = sqlite3.connect(db)
    return tuple(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                 for t in ("files", "nodes", "calls"))

with tempfile.TemporaryDirectory() as td:
    db = os.path.join(td, "map.db")
    batch = {
        "files": [{"path": "app/pages.py", "kind": "page"},
                  {"path": "app/store.py", "kind": "controller"}],
        "nodes": [{"name": "checkout_page", "kind": "page", "layer": "frontend",
                   "file": "app/pages.py", "inputs": "cart_id:int", "outputs": "html"}],
        "functions": [
            {"name": "place_order", "file": "app/store.py", "class": "OrderController",
             "layer": "backend", "inputs": ["cart_id:int", "address:str"],
             "outputs": "order_id:int"},
            {"name": "calc_total", "file": "app/store.py",
             "inputs": "cart_id:int", "outputs": "total:float"}],
        "external": [{"library": "paymentsdk", "name": "charge_card",
                      "inputs": "amount:float, card_token:str", "outputs": "charge_id:str",
                      "notes": "expected: charge succeeds or raises PaymentError"}],
        "calls": [
            {"caller": "checkout_page", "callee": "place_order",
             "context": "frontend calls backend for order result",
             "result_goes": "confirmation page"},
            {"caller": "place_order", "callee": "calc_total",
             "context": "needs total before charging", "result_goes": "charge amount"},
            {"caller": "place_order", "callee": "charge_card",
             "context": "external reference", "result_goes": "order record"}],
    }
    p = os.path.join(td, "batch.json"); json.dump(batch, open(p, "w"))
    out = run(db, "import", "--file", p)
    assert "2 file(s), 4 node(s), 3 call(s)" in out, out
    assert counts(db) == (2, 4, 3), counts(db)

    # father / grandfather chain + inputs/outputs survive the batch
    out = run(db, "chain", "checkout_page")
    assert "checkout_page -> place_order -> calc_total" in out, out
    assert "checkout_page -> place_order -> charge_card" in out, out
    out = run(db, "who-calls", "place_order")
    assert "cart_id:int, address:str" in out and "order_id:int" in out, out
    assert "called by checkout_page" in out and "confirmation page" in out, out
    out = run(db, "impact", "calc_total")
    assert "calc_total <- place_order <- checkout_page" in out, out

    # invalid batch (unknown callee) rolls back fully — nothing lands
    bad = {"functions": [{"name": "ghost_fn", "inputs": "x", "outputs": "y"}],
           "calls": [{"caller": "ghost_fn", "callee": "no_such_node"}]}
    p2 = os.path.join(td, "bad.json"); json.dump(bad, open(p2, "w"))
    out = run(db, "import", "--file", p2, ok=False)
    assert "unknown node" in out, out
    assert counts(db) == (2, 4, 3), counts(db)  # ghost_fn did NOT land

    # duplicate names / malformed JSON also import nothing
    dup = {"functions": [{"name": "a_fn"}, {"name": "a_fn"}]}
    p3 = os.path.join(td, "dup.json"); json.dump(dup, open(p3, "w"))
    run(db, "import", "--file", p3, ok=False)
    p4 = os.path.join(td, "broken.json"); open(p4, "w").write("{not json")
    run(db, "import", "--file", p4, ok=False)
    assert counts(db) == (2, 4, 3), counts(db)

    # old single commands still work alongside import
    run(db, "add-function", "--name", "apply_coupon", "--inputs", "code:str",
        "--outputs", "discount:float")
    run(db, "add-call", "--caller", "place_order", "--callee", "apply_coupon",
        "--context", "coupon check", "--result-goes", "total")
    assert counts(db)[1:] == (5, 4), counts(db)

print("test_import: ALL PASS")
