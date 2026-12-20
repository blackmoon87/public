# PRO-DATA — Schema, Exact Values, Concurrency & Recovery Gate

Loaded for **`internal`** and **`pro`** tiers when the project stores data.

## 1. Schema integrity & migrations
- Enforce relations with real `FOREIGN KEY`s (and turn enforcement on), business rules with `UNIQUE` and `CHECK` (non-negative amounts/quantities, valid enums).
- Index the columns you filter/sort/join on in hot paths (lookups, reports, expiry/TTL cleanups).
- Migrations are additive; an upgrade never drops or silently rewrites user data.
- Never use "insert or replace" on records that other records point to; use explicit insert, or update with an audit entry. A duplicate key is refused with a clear message, not overwritten.

## 2. Exact values
- Money (and anything that must add up exactly) uses **integer minor units or fixed-precision decimal** with a stated rounding rule. No binary floats, no epsilon hacks.
- Validate that numbers are finite before using them.

## 3. Atomic transactions & races
- Any read-then-write on shared state (balances, stock, quotas, counters, uniqueness checks) does **the read, the validation and the write inside one transaction** (`BEGIN IMMEDIATE` or row locks) with commit/rollback. Reading first and opening the transaction afterwards is a race bug.
- Reversals (refund, cancel, undo) track what has already been reversed per underlying record so repeated partial reversals stay exact.
- Time-based categories are separated clearly in reports (e.g. already expired vs expiring soon).

## 4. Audit trail & tested recovery
- Append-only audit log (who, what, which record, before/after, when) for price/permission/role/credential changes and every reversal.
- Every backup command has a matching **restore** that is exercised in a test: write → backup → restore into a clean location → integrity check + row counts match.
- Single-node SQLite: WAL + busy timeout; move to a server database when you need many writers or many nodes.

## 5. Executable verification (Gate 5)
- Directly violating a constraint (bad foreign key, negative amount, invalid enum) raises an integrity error.
- Classic float traps stay exact to the minor unit.
- **Parallel clients** racing for the last unit of anything allow exactly one winner and never break an invariant.
- Repeated partial reversals leave exact totals.
- `backup → restore → integrity_check == ok` with matching counts.
