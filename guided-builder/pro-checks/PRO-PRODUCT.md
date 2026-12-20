# PRO-PRODUCT — Is this a product or a script?

Loaded for **`internal`** and **`pro`** tiers.

A **script** does what the prompt literally said and passes its author's
own tests. A **product** lets a real person run their real day with it —
starting from an empty install, with no developer beside them.

**Evidence this gate exists:** a worked example had correct core logic and 100% green tests — and the owner still could
not run day 1: no screen to create the basic records, no way into an empty install except
demo accounts with published passwords, new records that appeared nowhere, no catalog, no
document, a tunable value hard-coded. Every test passed. Tests of the logic the agent chose to
build cannot find what the agent forgot to build; only a journey from an empty install can.

## 1. Day-1 Owner Story (written in Gate 1)
6–10 plain lines, from the owner's chair: *"Monday 08:00, just installed.
First hour I… First sale I… Before closing I… In week 1 I will need…"*
Each line becomes a journey (§4). If a line cannot be written, the
requirement is not understood yet — ask the user, do not guess.

## 2. Entity Lifecycle Matrix (written in Gate 3)
One row per **noun** in `BRIEF.md` (user, account, project, order, document, device, … whatever this
project manages). Columns:

| Entity | Created by (role, screen) | List + search | Edit (who, which fields, audited?) | Archive / void (history never hard-deleted) | Where it shows after create |
|---|---|---|---|---|---|

Rules:
- A blank cell is either `N/A — <reason>` or a **build item**. Never blank.
- A noun that exists only as a DB table with no screen is a **defect**.
- Price/limit/permission changes name the minimum role allowed.

## 3. Empty-start rule
The app MUST be fully operable from an **empty database through the UI
alone**: first-run setup creates the owner account with a password the
owner chooses (no default or published credentials on the production
path), then the owner creates everything else on screen. Demo data exists
only behind an explicit opt-in (`--demo` / env flag), and says so.

## 4. Journey Map (written in Gate 3, executed in Gate 5)
For every **role × real task** from the Day-1 story, list the exact
screens/clicks. This list is the acceptance test, verbatim.

## 5. No dead ends, visible consequences
- Every successful write is visible where the user expects it — including
  zero states (a record with nothing attached yet still appears in its list).
- Every submit shows a clear confirmation naming what happened.
- Every list has an empty state that says what to do next.
- Every error says what the user can do about it.
- Duplicate/overwrite actions (same key/name/code) are refused or warned about before replacing.
- A confirmation names **what** happened (the record, the quantity, the amount), not just "done".
- A choice with real consequences (source, destination, account, branch, recipient) **starts empty** — never silently pre-selected.
- After an error, **what the user typed is still there**.
- The same data has the **same scope on every screen**: if a role is limited on one page it is limited on all of them (lists, totals, reports, receipts).
- Internal vocabulary never reaches the user: audit codes, ids, ISO timestamps, acronyms and developer jargon are turned into the user's words and date format; mixed-direction text is isolated so it cannot reorder.
- Anything the user must **close or balance** (cash, stock, a ledger) is broken down along the dimension they reconcile on (e.g. by payment method, with reversals shown the same way).

## 6. No hidden constants
Thresholds and limits the owner will want to tune (alert levels, caps,
rates, tax) are fields or settings, or are listed in the
handover as fixed with the reason. Not silent literals in code.

## 7. Documents and reversibility
Anything that moves money, goods or commitments leaves a document the user can open,
keep or print (receipt, invoice, confirmation, export) and can be reversed (cancel, refund,
undo, adjustment) with an audit entry.

## 8. Data in / out
Lists of records can be bulk-imported (CSV) and reports exported — or both are
named in the "Not yet" list. Never silently absent.

## 9. Honest "Not yet" list
Write what a real operator will ask for in week 1 that is not built
(e.g. tax/compliance, bulk import, notifications, reporting period close). It ships in the
README. An app that hides its gaps is a script wearing a product's
clothes.

## 10. Executable verification (Gate 5, check 7)
1. **Day-1 Journey Test:** start from a brand-new empty DB and the real
   server; drive **only HTTP/browser** through every journey in §4, for
   every role. The test may not call domain functions, SQL or seed code
   to prepare state — assertions alone may read the DB. Any journey that
   needs a developer step fails the gate.
2. **Fresh-eyes review:** an agent or person that did **not** write the
   code receives only `BRIEF.md`, the Day-1 story and the running URL,
   tries the journeys, and reports friction. Each finding is fixed or
   written into the "Not yet" list with a reason.

## 11. Must-never-break rules (from Gate 1)
Every rule listed in `BRIEF.md` as "must never break" becomes at least one test that tries to
break it (through the UI/HTTP/CLI, not by calling internals) and fails if it can. If a rule cannot
be tested that way, say so in the handover.
