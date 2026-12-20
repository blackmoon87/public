# BRIEF — Guided Builder test: medium store POS + warehouse

## Gate 1 scenario (invented by Eva at Ahmed's request, 2026-12-20)
«سوبرماركت النور»: 3 branches + 1 central warehouse in Saudi Arabia.
Sells packaged groceries (barcode), weighed goods (cheese/meat/produce,
price-per-kg), and expiry-sensitive dairy/bakery in batches.
Users: 2 cashiers per branch per shift, 1 warehouse keeper, 1 manager,
1 accountant (read-only reports). Core job it must do well: **never
sell what is not in stock, never lose track of a batch** — stock truth
across branches beats checkout speed by a hair; both matter.
Complexities deliberately included: multi-branch stock, expiry batches
(FEFO), weighed goods, suppliers + purchase orders, warehouse→branch
transfers, returns, discounts, cash/card split payment, offline queue,
roles/permissions, daily reports, ZATCA e-invoice (later).

## What it is NOT
Not an online store, not accounting/ERP, not HR/payroll, not a loyalty
app. Those are later or other tools.

## Gate 2 — Reality check (Gemini/agy research 2026-12-20, sources in
eva-gemini research-test outputs 20261220-061804; prices are researched
ranges, verify before buying)
- Existing tools largely solve this: **Daftra** (~SAR 95–320/mo tiers,
  offline POS app, weight barcodes, batch/expiry, multi-warehouse,
  ZATCA Phase 2) and **Odoo POS** (~$13.5–32/user/mo + KSA partner
  setup SAR 20k–60k+, offline cache, lots/expiry/FEFO, transfers).
  **Rewaa** (~SAR 275–350/register/mo, batches, transfers; offline and
  scale-barcode handling unverified). **Loyverse** free core + $25/mo
  inventory add-on but no expiry batches / no ZATCA. **Foodics** is
  F&B-centric, **Salla POS** e-commerce-centric, **Square** unavailable
  in GCC.
- Honest risk: building this ourselves competes with mature, ZATCA-
  compliant products at ~SAR 100–350/mo. Custom build only makes sense
  as (a) this procedure test, or (b) a niche the tools miss. Running a
  custom system also means owning backups, updates, ZATCA compliance.
- Recommendation recorded: for a real store, buy Daftra/Odoo. For this
  test, build the smallest MVP core to judge the procedure.
