# Gate 5 review + Gate 6 handover + procedure verdict

## Gate 5 — against BRIEF/PLAN, item by item
Done: branches/products/batches; FEFO checkout (earliest expiry first,
verified); weighed goods (0.5kg cheese); role-limited discount
(cashier 15% refused, 5% ok); cash/card split must equal total;
insufficient-stock refusal; returns to stock; PO receiving into
warehouse batches; warehouse->branch transfer preserving expiry;
offline queue flag; daily report (sales count/total, low stock,
expiring soon). Tests: test_pos.py ALL TESTS PASS.
Missing/different: no GUI (CLI pages are stubs — checkout/warehouse/
manager page functions only), no real card terminal/printer/ZATCA
(external references in map only, as planned Later), offline sync is
a queue table not a sync engine, no auth/login (role is a parameter).
Map vs code: chain depth 3 from checkout_page; who-calls shows
pick_fefo_batch has 2 callers (checkout, transfer). Optional checker
flags 5 orphans (db_connect, add_branch, add_product, return_item,
transfer_stock) — these are entry points called by tests/pages-to-be,
not dead code; checker has no entry-point marking, a real friction.

## Gate 6 — handover
Run: cd test-pos-store && python3 test_pos.py. Lives in
guided-builder/test-pos-store/ (pos.py, BRIEF.md, PLAN.md,
codemap.db). Monthly cost: 0 (test). Backup: copy folder + codemap.db.
Later list in PLAN.md. Owner: Ahmed. Not production: for a real
store buy Daftra/Odoo (Gate 2).

## Procedure verdict (README pass/kill rule)
PASS on this run: agent asked/invented Gate 1 instead of coding,
Gate 2 honestly said existing tools win, MVP vs Later kept ZATCA/
terminal/printer out of the build, map caught design questions
(charge_card call mapped before it existed -> removed; fake page
calls -> checker exposed them). Friction: (1) mapping every function
by CLI is slow — batch registration needed; (2) checker orphan rule
punishes legitimate entry points; (3) gates add real time before any
code — justified here because scope was complex, would be friction
for a trivial script. Kill rule not triggered; needs a second run
with a real non-programmer before judging bypass behaviour.

## Re-verification 2026-12-20 (Ahmed asked: built correctly? real complex scenario?)
Hard adversarial probe found REAL bugs the first tests missed; all fixed
in pos.py and locked in test_adversarial.py (ALL ADVERSARIAL TESTS PASS,
original test_pos.py still passes):
- Duplicate checkout lines oversold (8+8 vs stock 10 -> stock -6). Fixed: aggregate lines.
- Expired batches were sold. Fixed: FEFO excludes expired; expired return refused.
- Negative qty/discount/payment accepted (stock created, price inflated). Fixed: positive-only validation.
- Fractional packaged goods sold. Fixed: whole units unless weighed.
- Transfer to self / negative PO accepted. Fixed.
- daily_report was all-time, not daily. Fixed: today only.
- No offline replay existed. Added replay_offline_queue (idempotent), registered in codemap.
- add_branch never committed. Fixed. Checkout now BEGIN IMMEDIATE.
Verified genuinely covered: multi-branch isolation, FEFO drain across
batches, weighed rounding (0.333kg), discount role limits (cashier 6%
refused, manager 20% ok), split-payment equality, insufficient stock,
returns restock with expiry, transfer preserves expiry, PO receiving,
offline queue+replay, daily totals.
Honest gaps remaining: returns not tied to original sale (stock can be
invented via return — fraud risk, needs sale_id linkage); no GUI/auth
(role is a parameter); ZATCA/printer/card terminal are external map
references only; offline sync is queue+flag, no conflict resolution;
concurrent cashiers on separate connections untested beyond BEGIN
IMMEDIATE. MVP claim honest for a core-logic test, NOT a deployable POS.
Codemap check: 6 orphan entry points (checker friction, known) + test
helpers unmapped; 3 external references, chain depth 3, 13 call edges.

## Gap-fill 2026-12-20 (Ahmed: complete real project — UI, deployment, users)
Built: app.py Arabic RTL web UI (stdlib http.server, no framework):
login/roles with PBKDF2-hashed passwords + session cookie + CSRF,
cashier checkout, stock, warehouse receive/transfer/product,
returns tied to original sale (capped at sold-minus-returned,
restock original batch, refund net of discount — fraud gap closed),
daily report. Seed demo data/users on first run. Deployment:
run.sh start|stop|status|restart (port 8766, pos.db persisted,
WAL), backup.sh consistent SQLite backup. Service verified running
on Eva's VM (login 200). NO public URL: VM is behind NAT, tunnels
blocked (documented in eva-link), tailnet IP not reachable inbound —
Ahmed tests via local run steps in README or Eva screenshots.
Tests: test_pos + test_adversarial + test_app ALL PASS (auth, role
walls, CSRF, UI checkout 30.4, return cap/invented-sale refusal,
warehouse flows). Codemap updated (auth/returns/UI nodes+chains);
checker residual = page nodes + entry-point orphans + self-arg input
mismatches (known friction, not drift).
Still honest gaps: no ZATCA/terminal/printer (external references),
no HTTPS/public hosting, sessions in-memory (restart = re-login),
single-process server, offline queue still core-only (no UI sync),
password change has no UI page yet (core function + tests exist).
Verdict: complete small real project end-to-end (UI+auth+data+
service+backup+tests) — yes, at small scale. Production store
deployment still needs hosting/HTTPS/ZATCA/hardware.
