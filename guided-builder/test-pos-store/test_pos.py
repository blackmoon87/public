import pos, tempfile, os
db = pos.db_connect(os.path.join(tempfile.mkdtemp(), "t.db"))
wh = pos.add_branch(db, "warehouse"); b1 = pos.add_branch(db, "branch1")
pos.add_product(db, "111", "milk", 6.0); pos.add_product(db, "222", "cheese kg", 40.0, weighed=1)
pos.warehouse_page(db, "SupplierCo", "111", 100, "2026-12-25", wh)
pos.receive_stock(db, "111", b1, 10, "2026-12-22"); pos.receive_stock(db, "111", b1, 10, "2026-12-28")
pos.receive_stock(db, "222", b1, 5.0, "2026-12-30")
pos.transfer_stock(db, "111", wh, b1, 20)
assert pos.stock_at(db, "111", b1) == 40 and pos.stock_at(db, "111", wh) == 80
# FEFO + weighed + discount + split payment: 2 milk=12, 0.5kg cheese=20, total 32, -5% = 30.4
sid, total = pos.checkout_page(db, b1, "sara", "cashier", [("111", 2), ("222", 0.5)], 5, [("cash", 20.4), ("card", 10.0)])
assert total == 30.4, total
first = db.execute("SELECT qty FROM batches WHERE barcode='111' AND branch_id=? ORDER BY expiry LIMIT 1", (b1,)).fetchone()[0]
assert first == 8, first  # earliest-expiry batch consumed first
try:
    pos.checkout_page(db, b1, "sara", "cashier", [("111", 1)], 15, [("cash", 5.1)]); assert False
except PermissionError: pass
try:
    pos.checkout_page(db, b1, "sara", "cashier", [("111", 999)], 0, [("cash", 1)]); assert False
except ValueError: pass
pos.return_item(db, b1, "111", 1, "2026-12-22")
sid2, t2 = pos.checkout_page(db, b1, "omar", "cashier", [("111", 1)], 0, [("cash", 6.0)], offline=1)
assert db.execute("SELECT COUNT(*) FROM offline_queue WHERE synced=0").fetchone()[0] == 1
rep = pos.manager_page(db); assert rep["sales_count"] == 2 and rep["sales_total"] == 36.4, rep
print("ALL TESTS PASS", rep)
