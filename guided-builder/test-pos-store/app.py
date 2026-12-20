"""سوبرماركت النور — POS + warehouse web UI. Stdlib only.
Run: python3 app.py [--port 8766] [--db pos.db]  (see run.sh)
"""
import argparse, html, os, secrets, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
import pos

DB_PATH = os.environ.get("POS_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "pos.db"))
SESSIONS = {}  # token -> {user, csrf}

def esc(x): return html.escape(str(x))

def seed(db):
    if db.execute("SELECT COUNT(*) c FROM branches").fetchone()["c"]: return
    wh = pos.add_branch(db, "المستودع المركزي"); b1 = pos.add_branch(db, "فرع النور ١")
    pos.add_branch(db, "فرع النور ٢")
    for bc, name, price, w in [("111", "حليب ١ لتر", 6.0, 0), ("222", "جبن (كغ)", 40.0, 1),
                               ("333", "خبز", 2.5, 0), ("444", "بيض ٣٠", 18.0, 0)]:
        pos.add_product(db, bc, name, price, w)
    pos.receive_stock(db, "111", wh, 200, "2027-01-10"); pos.receive_stock(db, "111", b1, 30, "2027-01-05")
    pos.receive_stock(db, "222", b1, 20.0, "2027-01-20"); pos.receive_stock(db, "333", b1, 50, "2026-12-25")
    pos.receive_stock(db, "444", b1, 40, "2027-01-15")
    pos.create_user(db, "manager", "manager123", "manager")
    pos.create_user(db, "cashier", "cashier123", "cashier", b1)
    pos.create_user(db, "warehouse", "warehouse123", "warehouse", wh)

def page(title, body, user=None):
    nav = ""
    if user:
        nav = ("<nav><a href='/'>الرئيسية</a> <a href='/checkout'>نقطة البيع</a> "
               "<a href='/stock'>المخزون</a> <a href='/warehouse'>المستودع</a> "
               "<a href='/returns'>المرتجعات</a> <a href='/report'>تقرير اليوم</a> "
               f"<span>{esc(user['username'])} ({esc(user['role'])})</span> "
               "<a href='/logout'>خروج</a></nav>")
    return (f"<!doctype html><html lang=ar dir=rtl><meta charset=utf-8>"
            f"<meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{esc(title)}</title><style>body{{font-family:sans-serif;margin:2em;max-width:900px}}"
            f"nav a{{margin-inline-end:1em}}table{{border-collapse:collapse}}td,th{{border:1px solid #999;padding:.3em .7em}}"
            f".err{{color:#b00}}.ok{{color:#070}}input,select{{margin:.2em;padding:.4em}}</style>"
            f"{nav}<h1>{esc(title)}</h1>{body}</html>").encode()

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def db(self): return pos.db_connect(DB_PATH)
    def session(self):
        c = SimpleCookie(self.headers.get("Cookie", ""))
        tok = c["session"].value if "session" in c else None
        return SESSIONS.get(tok), tok
    def send_html(self, body, code=200, headers=None):
        self.send_response(code); self.send_header("Content-Type", "text/html; charset=utf-8")
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def redirect(self, to, headers=None):
        h = {"Location": to}; h.update(headers or {}); self.send_html(b"", 303, h)
    def form(self):
        n = int(self.headers.get("Content-Length", 0))
        return {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(n).decode()).items()}
    def require(self, roles=None):
        s, _ = self.session()
        if not s: self.redirect("/login"); return None
        if roles and s["user"]["role"] not in roles:
            self.send_html(page("غير مصرّح", "<p class=err>دورك لا يسمح بهذه الصفحة.</p>", s["user"]), 403); return None
        return s
    def csrf_ok(self, s, f): return secrets.compare_digest(f.get("csrf", ""), s["csrf"])

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
        if path == "/login":
            return self.send_html(page("تسجيل الدخول",
                "<form method=post action=/login><input name=username placeholder='اسم المستخدم' required>"
                "<input name=password type=password placeholder='كلمة المرور' required>"
                "<button>دخول</button></form>"))
        if path == "/logout":
            _, tok = self.session(); SESSIONS.pop(tok, None)
            return self.redirect("/login", {"Set-Cookie": "session=; Path=/; Max-Age=0"})
        s = self.require()
        if not s: return
        user, db = s["user"], self.db()
        try:
            if path == "/":
                rep = pos.daily_report(db)
                body = (f"<p>مبيعات اليوم: {rep['sales_count']} فاتورة — {rep['sales_total']} ر.س</p>"
                        f"<p>أصناف منخفضة: {len(rep['low_stock'])}</p>")
                return self.send_html(page("سوبرماركت النور", body, user))
            if path == "/checkout":
                if not self.require(("cashier", "manager")): return
                prods = db.execute("SELECT * FROM products").fetchall()
                rows = "".join(f"<tr><td>{esc(p['barcode'])}</td><td>{esc(p['name'])}</td><td>{p['price']}</td>"
                               f"<td>{'بالوزن كغ' if p['weighed'] else 'حبة'}</td>"
                               f"<td><input name='qty_{esc(p['barcode'])}' type=number step=any min=0 value=0></td></tr>"
                               for p in prods)
                branches = db.execute("SELECT * FROM branches").fetchall()
                opts = "".join(f"<option value={b['id']}>{esc(b['name'])}</option>" for b in branches)
                body = (f"<form method=post action=/checkout><input type=hidden name=csrf value={s['csrf']}>"
                        f"<label>الفرع <select name=branch>{opts}</select></label>"
                        f"<table><tr><th>باركود</th><th>الصنف</th><th>السعر</th><th>النوع</th><th>الكمية</th></tr>{rows}</table>"
                        "<label>خصم % <input name=discount type=number step=any value=0></label>"
                        "<label>نقدي <input name=cash type=number step=any value=0></label>"
                        "<label>بطاقة <input name=card type=number step=any value=0></label>"
                        "<button>إتمام البيع</button></form>")
                return self.send_html(page("نقطة البيع", body, user))
            if path == "/stock":
                rows = db.execute("""SELECT p.name,b.name branch,SUM(bt.qty) q,MIN(bt.expiry) exp
                    FROM batches bt JOIN products p ON p.barcode=bt.barcode
                    JOIN branches b ON b.id=bt.branch_id GROUP BY bt.barcode,bt.branch_id""").fetchall()
                tr = "".join(f"<tr><td>{esc(r['name'])}</td><td>{esc(r['branch'])}</td><td>{r['q']}</td><td>{esc(r['exp'])}</td></tr>" for r in rows)
                return self.send_html(page("المخزون", f"<table><tr><th>الصنف</th><th>الموقع</th><th>الكمية</th><th>أقرب انتهاء</th></tr>{tr}</table>", user))
            if path == "/warehouse":
                if not self.require(("warehouse", "manager")): return
                branches = db.execute("SELECT * FROM branches").fetchall()
                opts = "".join(f"<option value={b['id']}>{esc(b['name'])}</option>" for b in branches)
                body = (f"<h2>استلام من مورد</h2><form method=post action=/warehouse/receive>"
                        f"<input type=hidden name=csrf value={s['csrf']}>"
                        "<input name=supplier placeholder=المورد required><input name=barcode placeholder=باركود required>"
                        "<input name=qty type=number step=any placeholder=الكمية required>"
                        "<input name=expiry type=date required>"
                        f"<select name=branch>{opts}</select><button>استلام</button></form>"
                        f"<h2>تحويل بين المواقع</h2><form method=post action=/warehouse/transfer>"
                        f"<input type=hidden name=csrf value={s['csrf']}>"
                        "<input name=barcode placeholder=باركود required><input name=qty type=number step=any placeholder=الكمية required>"
                        f"من <select name=from>{opts}</select> إلى <select name=to>{opts}</select><button>تحويل</button></form>"
                        f"<h2>صنف جديد</h2><form method=post action=/warehouse/product>"
                        f"<input type=hidden name=csrf value={s['csrf']}>"
                        "<input name=barcode placeholder=باركود required><input name=name placeholder=الاسم required>"
                        "<input name=price type=number step=any placeholder=السعر required>"
                        "<label><input type=checkbox name=weighed value=1> بالوزن</label><button>حفظ</button></form>")
                return self.send_html(page("المستودع", body, user))
            if path == "/returns":
                if not self.require(("cashier", "manager")): return
                body = ("<form method=get action=/returns><input name=sale_id type=number placeholder='رقم الفاتورة' required>"
                        "<button>بحث</button></form>")
                if q.get("sale_id"):
                    sale = pos.get_sale(db, int(q["sale_id"]))
                    if not sale: body += "<p class=err>فاتورة غير موجودة</p>"
                    else:
                        tr = "".join(
                            f"<tr><td>{esc(l['name'])}</td><td>{l['qty']}</td><td>{l['returned']}</td><td>{l['returnable']}</td>"
                            f"<td><form method=post action=/returns><input type=hidden name=csrf value={s['csrf']}>"
                            f"<input type=hidden name=sale_id value={sale['id']}>"
                            f"<input type=hidden name=barcode value={esc(l['barcode'])}>"
                            f"<input name=qty type=number step=any min=0 placeholder=كمية><button>إرجاع</button></form></td></tr>"
                            for l in sale["lines"])
                        body += (f"<p>فاتورة {sale['id']} — {esc(sale['cashier'])} — {sale['total']} ر.س — {esc(sale['created'])}</p>"
                                 f"<table><tr><th>الصنف</th><th>مباع</th><th>مرتجع</th><th>قابل للإرجاع</th><th></th></tr>{tr}</table>")
                return self.send_html(page("المرتجعات", body, user))
            if path == "/report":
                rep = pos.daily_report(db)
                low = "".join(f"<li>{esc(r['barcode'])} موقع {r['branch_id']}: {r['q']}</li>" for r in rep["low_stock"])
                exp = "".join(f"<li>{esc(r['barcode'])} موقع {r['branch_id']}: {r['qty']} ينتهي {esc(r['expiry'])}</li>" for r in rep["expiring_soon"])
                body = (f"<p>فواتير اليوم: {rep['sales_count']} — الإجمالي {rep['sales_total']} ر.س</p>"
                        f"<h2>مخزون منخفض</h2><ul>{low}</ul><h2>قرب الانتهاء</h2><ul>{exp}</ul>")
                return self.send_html(page("تقرير اليوم", body, user))
            return self.send_html(page("غير موجود", "<p class=err>صفحة غير موجودة</p>", user), 404)
        finally: db.close()

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        f = self.form(); db = self.db()
        try:
            if path == "/login":
                user = pos.verify_user(db, f.get("username", ""), f.get("password", ""))
                if not user:
                    return self.send_html(page("تسجيل الدخول", "<p class=err>بيانات غير صحيحة</p>"), 401)
                tok = secrets.token_urlsafe(32)
                SESSIONS[tok] = {"user": user, "csrf": secrets.token_urlsafe(16)}
                return self.redirect("/", {"Set-Cookie": f"session={tok}; Path=/; HttpOnly; SameSite=Lax"})
            s = self.require()
            if not s: return
            user = s["user"]
            if not self.csrf_ok(s, f):
                return self.send_html(page("خطأ", "<p class=err>طلب غير صالح</p>", user), 400)
            try:
                if path == "/checkout":
                    if user["role"] not in ("cashier", "manager"): raise PermissionError("role")
                    items = [(k[4:], float(v)) for k, v in f.items() if k.startswith("qty_") and float(v or 0) > 0]
                    pays = [(m, float(f[m])) for m in ("cash", "card") if float(f.get(m) or 0) > 0]
                    sid, total = pos.checkout(db, int(f["branch"]), user["username"], user["role"],
                                               items, float(f.get("discount") or 0), pays)
                    body = f"<p class=ok>تم البيع — فاتورة {sid} — الإجمالي {total} ر.س</p><a href=/checkout>بيع جديد</a>"
                    return self.send_html(page("نقطة البيع", body, user))
                if path == "/warehouse/receive":
                    if user["role"] not in ("warehouse", "manager"): raise PermissionError("role")
                    pos.receive_purchase_order(db, f["supplier"], f["barcode"], float(f["qty"]), f["expiry"], int(f["branch"]))
                    return self.redirect("/stock")
                if path == "/warehouse/transfer":
                    if user["role"] not in ("warehouse", "manager"): raise PermissionError("role")
                    pos.transfer_stock(db, f["barcode"], int(f["from"]), int(f["to"]), float(f["qty"]))
                    return self.redirect("/stock")
                if path == "/warehouse/product":
                    if user["role"] not in ("warehouse", "manager"): raise PermissionError("role")
                    pos.add_product(db, f["barcode"], f["name"], float(f["price"]), 1 if f.get("weighed") else 0)
                    return self.redirect("/stock")
                if path == "/returns":
                    if user["role"] not in ("cashier", "manager"): raise PermissionError("role")
                    amount = pos.return_sale_item(db, int(f["sale_id"]), f["barcode"], float(f["qty"]), user["username"])
                    body = f"<p class=ok>تم الإرجاع — مبلغ الاسترداد {amount} ر.س</p><a href=/returns>مرتجع آخر</a>"
                    return self.send_html(page("المرتجعات", body, user))
                return self.send_html(page("غير موجود", "", user), 404)
            except (ValueError, PermissionError, KeyError) as e:
                return self.send_html(page("خطأ", f"<p class=err>{esc(e)}</p><a href='javascript:history.back()'>رجوع</a>", user), 400)
        finally: db.close()

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--host", default="0.0.0.0"); a = ap.parse_args()
    db = pos.db_connect(DB_PATH); seed(db); db.close()
    print(f"POS UI on http://{a.host}:{a.port}  db={DB_PATH}", flush=True)
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()

if __name__ == "__main__":
    main()
