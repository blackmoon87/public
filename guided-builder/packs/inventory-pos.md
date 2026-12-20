# Domain pack: inventory + point of sale (retail, warehouse, multi-branch)

**This is a pack, not the procedure.** Load it only when the project's `BRIEF.md` is an
inventory / POS / retail-warehouse app. For any other kind of project do **not** import
these rules — write that project's own contracts in `PLAN.md`
(`pro-checks/PRO-PRODUCT.md` tells you how).

Everything below was learned building `test-pos-store/` (the worked example of this pack).

## Evidence — why the procedure now has a "product, not script" gate
`test-pos-store` v5 had correct FEFO, exact money, race-safe transactions and 100% green
tests — and the owner still could not open a shop: no screen to create a branch or a user
(only `seed()` could), an empty install could only be entered through demo accounts with
published passwords, a newly saved product was invisible, there was no catalog and no
receipt, and the low-stock level was a constant. Every test passed.

## Data rules for this domain (what `PRO-DATA.md` states generically)
- Stock is split into **batches with an expiry**; selling consumes the earliest unexpired
  batch first (**FEFO**). Allocation, stock check and decrement happen inside the **same**
  `BEGIN IMMEDIATE` transaction.
- A return is tied to the original invoice, capped at *sold − already returned*, and
  restocks the **original batches** (track `returned_qty` per allocation so repeated partial
  returns are exact). An expired original batch is not restocked.
- Reports separate **expired** (blocked from sale) from **expiring soon**.
- Index `(barcode, branch_id, expiry)`; `CHECK(qty >= 0)` on batches.
- Weighed goods are decimals; packaged goods are whole units; the flag is fixed after creation.
- Money: `Decimal`, half-up, 2 places; a product price edit is audited with before/after.

## Security rules for this domain
- A **cashier is pinned to one branch**: cannot sell for, return against, list, or open
  receipts of another branch (a cashier with no branch must be impossible to create).
- Discount limit by role (cashier 5%, manager 20%). **Price changes: manager only.**
- Archiving a product: manager only. Last active manager can never be disabled.

## UI ergonomics for this domain
- Checkout shows live subtotal, discount, total and the remaining/over-paid amount; one-tap
  "pay full cash/card"; barcode scanner = type + Enter adds the item.
- Show branch/product **names**, never ids. A receipt is printable and shows returns.
- Low-stock threshold is a per-product field, not a constant.

## Typical entities (Entity Lifecycle Matrix rows)
owner/manager · branch & warehouse · staff user · product (+opening stock) · stock batch ·
sale + receipt · supplier (free text until a ledger is built).

## Typical "Not yet" list
tax/e-invoicing (e.g. ZATCA) · barcode/label printing · supplier ledger & priced purchase
orders · product cost & margin · categories · CSV import/export · out-of-stock alert for
items with no batch at a location · branch deactivation · offline sync screen · hosting/HTTPS ·
scheduled backups.

## Tests that earn their keep here
Parallel buyers racing for the last unit (exactly one wins) · parallel returns of the same
unit · cashier of branch A against branch B (403) · duplicate barcode must not overwrite ·
archived product not sellable but history intact · `backup → restore → integrity_check`.
