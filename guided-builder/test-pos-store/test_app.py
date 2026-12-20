"""UI/API + auth + sale-linked returns tests. Stdlib only."""
import http.client, os, re, tempfile, threading, urllib.parse
import pos, app
from http.server import ThreadingHTTPServer

tmp = tempfile.mkdtemp(); app.DB_PATH = os.path.join(tmp, "t.db")
db = pos.db_connect(app.DB_PATH); app.seed(db); db.close()
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

def req(method, path, data=None, cookie=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    body = urllib.parse.urlencode(data) if data else None
    h = {"Content-Type": "application/x-www-form-urlencoded"} if data else {}
    if cookie: h["Cookie"] = cookie
    c.request(method, path, body, h); r = c.getresponse(); out = r.read().decode()
    return r.status, out, r.getheader("Set-Cookie"), r.getheader("Location")

def login(u, p):
    st, _, sc, _ = req("POST", "/login", {"username": u, "password": p})
    assert st == 303 and sc, (u, st)
    return sc.split(";")[0]

def csrf(cookie, path="/checkout"):
    st, body, _, _ = req("GET", path, cookie=cookie); assert st == 200, (path, st)
    return re.search(r"name=csrf value=([\w-]+)", body).group(1), body

# unauthenticated + bad login refused
st, _, _, loc = req("GET", "/checkout"); assert st == 303 and loc == "/login"
st, _, _, _ = req("POST", "/login", {"username": "cashier", "password": "wrong"}); assert st == 401

cash = login("cashier", "cashier123"); wh = login("warehouse", "warehouse123")
# role walls: cashier cannot warehouse, warehouse cannot checkout
st, _, _, _ = req("GET", "/warehouse", cookie=cash); assert st == 403
st, _, _, _ = req("GET", "/checkout", cookie=wh); assert st == 403

# checkout via UI: 2 milk + 0.5kg cheese -5% = 30.4, split cash/card
tok, body = csrf(cash); assert "حليب" in body
st, body, _, _ = req("POST", "/checkout", {"csrf": tok, "branch": 2, "qty_111": 2, "qty_222": 0.5,
                     "discount": 5, "cash": 20.4, "card": 10}, cash)
assert st == 200 and "فاتورة 1" in body and "30.4" in body, body
# CSRF-less POST refused; oversell refused; discount over role refused
st, _, _, _ = req("POST", "/checkout", {"branch": 2, "qty_111": 1, "cash": 6}, cash); assert st == 400
tok, _ = csrf(cash)
st, body, _, _ = req("POST", "/checkout", {"csrf": tok, "branch": 2, "qty_111": 9999, "cash": 1}, cash)
assert st == 400
st, body, _, _ = req("POST", "/checkout", {"csrf": tok, "branch": 2, "qty_111": 1, "discount": 15, "cash": 5.1}, cash)
assert st == 400

# sale-linked returns: return 1 milk ok, second return of remaining 1 ok, third refused (fraud cap)
tok, _ = csrf(cash, "/returns?sale_id=1")
st, body, _, _ = req("POST", "/returns", {"csrf": tok, "sale_id": 1, "barcode": "111", "qty": 1}, cash)
assert st == 200 and "5.7" in body, body  # 6.0 less 5% discount share
st, body, _, _ = req("POST", "/returns", {"csrf": tok, "sale_id": 1, "barcode": "111", "qty": 2}, cash)
assert st == 400  # exceeds returnable
st, body, _, _ = req("POST", "/returns", {"csrf": tok, "sale_id": 999, "barcode": "111", "qty": 1}, cash)
assert st == 400  # invented sale refused
st, body, _, _ = req("POST", "/returns", {"csrf": tok, "sale_id": 1, "barcode": "333", "qty": 1}, cash)
assert st == 400  # item not on sale

# warehouse receive + transfer via UI, stock/report pages render
tok, _ = csrf(wh, "/warehouse")
st, _, _, loc = req("POST", "/warehouse/receive", {"csrf": tok, "supplier": "S", "barcode": "333",
                    "qty": 100, "expiry": "2027-02-01", "branch": 1}, wh); assert st == 303
st, _, _, loc = req("POST", "/warehouse/transfer", {"csrf": tok, "barcode": "333", "qty": 10,
                    "from": 1, "to": 2}, wh); assert st == 303
st, body, _, _ = req("GET", "/stock", cookie=wh); assert st == 200 and "خبز" in body
st, body, _, _ = req("GET", "/report", cookie=cash); assert st == 200 and "30.4" in body

# auth core: hashed, change password, wrong old refused
db = pos.db_connect(app.DB_PATH)
row = db.execute("SELECT pw_hash FROM users WHERE username='cashier'").fetchone()
assert "cashier123" not in row["pw_hash"] and len(row["pw_hash"]) == 64
try: pos.change_password(db, "cashier", "nope", "newpass123"); assert False
except PermissionError: pass
pos.change_password(db, "cashier", "cashier123", "newpass123")
assert pos.verify_user(db, "cashier", "newpass123") and not pos.verify_user(db, "cashier", "cashier123")
db.close(); srv.shutdown()
print("ALL APP TESTS PASS")
