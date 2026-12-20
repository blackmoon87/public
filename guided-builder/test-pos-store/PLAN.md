# PLAN — POS + warehouse MVP (test build)

## Screens/pages (CLI pages in test build; same flow as GUI later)
1. checkout_page — scan barcode / weighed item, discount, pay cash/card
2. warehouse_page — receive purchase order, transfer to branch
3. manager_page — stock/expiry/sales report, returns approval

## Data stored
branches, products (barcode, name, price, weighed flag), batches
(product, branch, qty, expiry), sales + sale_lines, payments,
transfers, purchase_orders, users/roles, offline_queue.

## User flow (plain words)
Cashier scans items → system picks earliest-expiry batch (FEFO) →
checks stock at that branch → applies allowed discount → takes
cash/card → stock decreases, receipt data saved. Warehouse receives
supplier delivery into batches → transfers stock to branches → branch
stock increases. Manager sees low-stock, expiring-soon, daily sales.
If offline, sale is queued and synced later (MVP: queue table + flag).

## MVP (approved scope for this test)
Products+batches+branches, FEFO checkout with weighed goods, discount
with role limit, cash/card split, returns to stock, PO receiving,
warehouse→branch transfer, offline queue, roles check, daily report.
## Later (NOT in MVP)
ZATCA e-invoice submission, real card terminal, barcode printer,
loyalty, online store, accounting export, GUI.
External references only: card terminal SDK (expected: approved/
declined + auth code), receipt printer (expected: printed/failed),
ZATCA API (expected: cleared invoice UUID) — none called in MVP;
payment is recorded, terminal is a reference node in the map.

## Gap-fill slice (2026-12-20, Ahmed: "Fill the gap")
Plan-changing items moved from Later/gaps into scope by Ahmed's
instruction: real web UI, login/roles with hashed passwords,
returns tied to original sale (fraud gap), deployment as a service
on Eva's VM with persisted SQLite + documented backup. Still Later:
ZATCA, card terminal, printer, loyalty, accounting.
