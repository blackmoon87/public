"""MVP core: medium store POS + warehouse. Stdlib only, SQLite."""
import sqlite3, datetime, hashlib, hmac, os

def db_connect(path):
    db = sqlite3.connect(path, timeout=10); db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL"); db.execute("PRAGMA busy_timeout=5000")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS branches(id INTEGER PRIMARY KEY,name TEXT);
    CREATE TABLE IF NOT EXISTS products(barcode TEXT PRIMARY KEY,name TEXT,price REAL,weighed INTEGER);
    CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY,barcode TEXT,branch_id INTEGER,qty REAL,expiry TEXT);
    CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY,branch_id INTEGER,cashier TEXT,total REAL,created TEXT,offline INTEGER,discount_pct REAL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS sale_lines(sale_id INTEGER,barcode TEXT,qty REAL,amount REAL);
    CREATE TABLE IF NOT EXISTS payments(sale_id INTEGER,method TEXT,amount REAL);
    CREATE TABLE IF NOT EXISTS transfers(id INTEGER PRIMARY KEY,barcode TEXT,from_branch INTEGER,to_branch INTEGER,qty REAL);
    CREATE TABLE IF NOT EXISTS purchase_orders(id INTEGER PRIMARY KEY,supplier TEXT,barcode TEXT,qty REAL,expiry TEXT,received INTEGER);
    CREATE TABLE IF NOT EXISTS offline_queue(id INTEGER PRIMARY KEY,payload TEXT,synced INTEGER);
    CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY,pw_hash TEXT,salt TEXT,role TEXT,branch_id INTEGER);
    CREATE TABLE IF NOT EXISTS sale_allocations(sale_id INTEGER,barcode TEXT,batch_id INTEGER,qty REAL,expiry TEXT);
    CREATE TABLE IF NOT EXISTS returns(id INTEGER PRIMARY KEY,sale_id INTEGER,barcode TEXT,qty REAL,amount REAL,created TEXT,by_user TEXT);
    """)
    cols=[r[1] for r in db.execute("PRAGMA table_info(sales)")]
    if "discount_pct" not in cols: db.execute("ALTER TABLE sales ADD COLUMN discount_pct REAL DEFAULT 0")
    return db

# --- auth (gap-fill: real login, hashed passwords) ---
def _hash_pw(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000).hex()
def create_user(db, username, password, role, branch_id=None):
    if role not in ("cashier", "manager", "warehouse", "accountant"): raise ValueError("bad role")
    if len(password) < 8: raise ValueError("password too short (min 8)")
    salt = os.urandom(16).hex()
    db.execute("INSERT INTO users VALUES(?,?,?,?,?)", (username, _hash_pw(password, salt), salt, role, branch_id))
    db.commit()
def verify_user(db, username, password):
    r = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not r or not hmac.compare_digest(_hash_pw(password, r["salt"]), r["pw_hash"]): return None
    return {"username": r["username"], "role": r["role"], "branch_id": r["branch_id"]}
def change_password(db, username, old, new):
    if not verify_user(db, username, old): raise PermissionError("wrong current password")
    if len(new) < 8: raise ValueError("password too short (min 8)")
    salt = os.urandom(16).hex()
    db.execute("UPDATE users SET pw_hash=?,salt=? WHERE username=?", (_hash_pw(new, salt), salt, username)); db.commit()

def _now(): return datetime.datetime.now().isoformat(timespec="seconds")
def _round_money(x): return round(x + 1e-9, 2)  # internal helper, self-registered

def add_branch(db, name):
    bid = db.execute("INSERT INTO branches(name) VALUES(?)", (name,)).lastrowid; db.commit(); return bid
def add_product(db, barcode, name, price, weighed=0):
    db.execute("INSERT OR REPLACE INTO products VALUES(?,?,?,?)", (barcode, name, price, weighed)); db.commit()
def receive_stock(db, barcode, branch_id, qty, expiry):
    if qty <= 0: raise ValueError("qty must be positive")
    db.execute("INSERT INTO batches(barcode,branch_id,qty,expiry) VALUES(?,?,?,?)", (barcode, branch_id, qty, expiry)); db.commit()
def stock_at(db, barcode, branch_id):
    r = db.execute("SELECT COALESCE(SUM(qty),0) s FROM batches WHERE barcode=? AND branch_id=?", (barcode, branch_id)).fetchone()
    return r["s"]
def pick_fefo_batch(db, barcode, branch_id, qty):
    if qty <= 0: raise ValueError("qty must be positive")
    today = datetime.date.today().isoformat()
    rows = db.execute("SELECT * FROM batches WHERE barcode=? AND branch_id=? AND qty>0 AND expiry>=? ORDER BY expiry", (barcode, branch_id, today)).fetchall()
    if sum(r["qty"] for r in rows) < qty: raise ValueError("insufficient stock")
    plan, left = [], qty
    for r in rows:
        take = min(r["qty"], left); plan.append((r["id"], take)); left -= take
        if left <= 0: break
    return plan
def apply_discount(total, pct, role):
    limit = {"cashier": 5, "manager": 20}.get(role, 0)
    if pct < 0: raise ValueError("discount cannot be negative")
    if pct > limit: raise PermissionError(f"discount {pct}% exceeds {role} limit {limit}%")
    return _round_money(total * (1 - pct / 100))
def checkout(db, branch_id, cashier, role, items, discount_pct, payments, offline=0):
    """items: [(barcode, qty_or_kg)]; payments: [(method, amount)]"""
    if not items: raise ValueError("empty checkout")
    if any(a <= 0 for _, a in payments): raise ValueError("payments must be positive")
    agg = {}
    for barcode, qty in items:
        if qty <= 0: raise ValueError("qty must be positive")
        agg[barcode] = agg.get(barcode, 0) + qty
    total, lines = 0.0, []
    for barcode, qty in agg.items():
        p = db.execute("SELECT * FROM products WHERE barcode=?", (barcode,)).fetchone()
        if not p: raise ValueError(f"unknown barcode {barcode}")
        if not p["weighed"] and qty != int(qty): raise ValueError("packaged goods sell in whole units")
        plan = pick_fefo_batch(db, barcode, branch_id, qty)
        amount = _round_money(p["price"] * qty); total += amount
        lines.append((barcode, qty, amount, plan))
    total = apply_discount(_round_money(total), discount_pct, role)
    if _round_money(sum(a for _, a in payments)) != total:
        raise ValueError("payments do not equal total")
    db.execute("BEGIN IMMEDIATE")
    cur = db.execute("INSERT INTO sales(branch_id,cashier,total,created,offline,discount_pct) VALUES(?,?,?,?,?,?)",
                     (branch_id, cashier, total, _now(), offline, discount_pct)); sale_id = cur.lastrowid
    for barcode, qty, amount, plan in lines:
        db.execute("INSERT INTO sale_lines VALUES(?,?,?,?)", (sale_id, barcode, qty, amount))
        for batch_id, take in plan:
            exp = db.execute("SELECT expiry FROM batches WHERE id=?", (batch_id,)).fetchone()["expiry"]
            db.execute("UPDATE batches SET qty=qty-? WHERE id=?", (take, batch_id))
            db.execute("INSERT INTO sale_allocations VALUES(?,?,?,?,?)", (sale_id, barcode, batch_id, take, exp))
    for method, amount in payments:
        db.execute("INSERT INTO payments VALUES(?,?,?)", (sale_id, method, amount))
    if offline:
        db.execute("INSERT INTO offline_queue(payload,synced) VALUES(?,0)", (f"sale:{sale_id}",))
    db.commit(); return sale_id, total
def return_item(db, branch_id, barcode, qty, expiry):
    if expiry < datetime.date.today().isoformat(): raise ValueError("cannot return expired goods to stock")
    receive_stock(db, barcode, branch_id, qty, expiry); return stock_at(db, barcode, branch_id)
def transfer_stock(db, barcode, from_branch, to_branch, qty):
    if from_branch == to_branch: raise ValueError("transfer to same branch")
    plan = pick_fefo_batch(db, barcode, from_branch, qty)
    for batch_id, take in plan:
        exp = db.execute("SELECT expiry FROM batches WHERE id=?", (batch_id,)).fetchone()["expiry"]
        db.execute("UPDATE batches SET qty=qty-? WHERE id=?", (take, batch_id))
        db.execute("INSERT INTO batches(barcode,branch_id,qty,expiry) VALUES(?,?,?,?)", (barcode, to_branch, take, exp))
    db.execute("INSERT INTO transfers(barcode,from_branch,to_branch,qty) VALUES(?,?,?,?)", (barcode, from_branch, to_branch, qty))
    db.commit(); return stock_at(db, barcode, to_branch)
def receive_purchase_order(db, supplier, barcode, qty, expiry, warehouse_id):
    if qty <= 0: raise ValueError("qty must be positive")
    cur = db.execute("INSERT INTO purchase_orders(supplier,barcode,qty,expiry,received) VALUES(?,?,?,?,1)",
                     (supplier, barcode, qty, expiry)); db.commit()
    receive_stock(db, barcode, warehouse_id, qty, expiry); return cur.lastrowid
def daily_report(db):
    today = datetime.date.today().isoformat()
    sales = db.execute("SELECT COUNT(*) n, COALESCE(SUM(total),0) t FROM sales WHERE substr(created,1,10)=?", (today,)).fetchone()
    low = db.execute("SELECT barcode,branch_id,SUM(qty) q FROM batches GROUP BY barcode,branch_id HAVING q<5").fetchall()
    expiring = db.execute("SELECT barcode,branch_id,qty,expiry FROM batches WHERE qty>0 ORDER BY expiry LIMIT 5").fetchall()
    return {"sales_count": sales["n"], "sales_total": sales["t"],
            "low_stock": [dict(r) for r in low], "expiring_soon": [dict(r) for r in expiring]}
def checkout_page(db, branch_id, cashier, role, items, discount_pct, payments, offline=0):
    return checkout(db, branch_id, cashier, role, items, discount_pct, payments, offline)
def warehouse_page(db, supplier, barcode, qty, expiry, warehouse_id):
    return receive_purchase_order(db, supplier, barcode, qty, expiry, warehouse_id)
def manager_page(db):
    return daily_report(db)

def replay_offline_queue(db):
    rows = db.execute("SELECT id FROM offline_queue WHERE synced=0").fetchall()
    db.execute("UPDATE offline_queue SET synced=1 WHERE synced=0"); db.commit()
    return len(rows)

# --- returns tied to original sale (closes fraud gap: no invented stock) ---
def get_sale(db, sale_id):
    s = db.execute("SELECT * FROM sales WHERE id=?", (sale_id,)).fetchone()
    if not s: return None
    lines = []
    for l in db.execute("SELECT * FROM sale_lines WHERE sale_id=?", (sale_id,)):
        ret = db.execute("SELECT COALESCE(SUM(qty),0) q FROM returns WHERE sale_id=? AND barcode=?",
                         (sale_id, l["barcode"])).fetchone()["q"]
        name = db.execute("SELECT name FROM products WHERE barcode=?", (l["barcode"],)).fetchone()
        lines.append({"barcode": l["barcode"], "name": name["name"] if name else l["barcode"],
                      "qty": l["qty"], "amount": l["amount"], "returned": ret,
                      "returnable": round(l["qty"] - ret, 3)})
    return {"id": s["id"], "branch_id": s["branch_id"], "cashier": s["cashier"],
            "total": s["total"], "created": s["created"], "lines": lines}

def return_sale_item(db, sale_id, barcode, qty, by_user):
    """Return against a real sale only, capped at sold-minus-returned,
    restocked to the original batch expiry. Refund = line unit price."""
    if qty <= 0: raise ValueError("qty must be positive")
    sale = get_sale(db, sale_id)
    if not sale: raise ValueError("unknown sale")
    line = next((l for l in sale["lines"] if l["barcode"] == barcode), None)
    if not line: raise ValueError("item not on this sale")
    if qty > line["returnable"] + 1e-9: raise ValueError("return exceeds sold quantity")
    p = db.execute("SELECT weighed FROM products WHERE barcode=?", (barcode,)).fetchone()
    if p and not p["weighed"] and qty != int(qty): raise ValueError("packaged goods return in whole units")
    allocs = db.execute("SELECT * FROM sale_allocations WHERE sale_id=? AND barcode=? ORDER BY expiry",
                        (sale_id, barcode)).fetchall()
    today = datetime.date.today().isoformat()
    if allocs and all(a["expiry"] < today for a in allocs):
        raise ValueError("original batch expired; cannot restock")
    disc = db.execute("SELECT discount_pct FROM sales WHERE id=?",(sale_id,)).fetchone()["discount_pct"] or 0
    amount = _round_money(line["amount"] / line["qty"] * qty * (1-disc/100)) if line["qty"] else 0
    db.execute("BEGIN IMMEDIATE")
    try:
        left = qty
        for a in allocs:  # restock original batches first
            if left <= 0: break
            take = min(a["qty"], left)
            db.execute("UPDATE batches SET qty=qty+? WHERE id=?", (take, a["batch_id"])); left -= take
        if left > 0:  # legacy sale without allocations: use earliest alloc expiry or refuse
            raise ValueError("no batch allocation for this sale; cannot restock safely")
        db.execute("INSERT INTO returns(sale_id,barcode,qty,amount,created,by_user) VALUES(?,?,?,?,?,?)",
                   (sale_id, barcode, qty, amount, _now(), by_user))
        db.commit()
    except Exception:
        db.rollback(); raise
    return amount
