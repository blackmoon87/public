# Guided Builder — procedure, not another coder

Ahmed's idea (2026-12-20): ordinary people misuse agents — "اعمل لي تطبيق
متجر" — and get fast, lost output. The product is not a code editor
competing with Cursor/Windsurf. It is the **procedure**: a set of
instructions and gates imposed on any agent that forces it to work
properly from idea to delivery: questions → study → plan → design →
build in slices → review → deliver.

## Structure

- `PROCEDURE.md` — the instruction pack itself. Drop it into any agent
  (AGENTS.md / system prompt / rules file) and it must obey the gates.
- `example-store.md` — the same "make me a store app" request run through
  the procedure, showing where the agent is stopped and what it must ask.
- `codemap.py` — Ahmed's SQLite code map (2026-12-20), **language-
  agnostic**: our files only (dependency dirs never mapped internally,
  whatever the ecosystem calls them — `vendor/`, `node_modules/`,
  Rust `target/`, `.venv/`, `Pods/`, ...), pages/controllers/models/
  functions with inputs, outputs and frontend/backend layer, calls with
  rules and where results go, deep chains A→B→C→D. Well-known libraries
  are **external references** (`add-external`): library, function,
  inputs we pass, result we expect — internals never mapped. CLI: init,
  add-file/node/function/external/call, who-calls, chain, impact, and
  `check` (scans code vs map, flags mismatches; external calls must be
  mapped, their internals are not required in code). Batch registration
  (2026-12-20, Ahmed approved): `import --file map.json` registers
  files/nodes/functions/external/calls in ONE SQLite transaction —
  validated before insert, full rollback on any error, same schema and
  same information (callers/chains, inputs/outputs), only the
  registration is batched so large projects stay practical
  (`test_import.py`). Checker noise cut (2026-12-20 mini-test):
  default `check` ignores test-file functions and entry points
  (main, pages, framework handlers) — real orphans/unmapped code
  still flag at any size; `check --strict` lists everything
  (`test_check.py`). PROCEDURE sizes the gates: small projects merge
  Gates 1–3, anything with login/money/data/scale takes full gates.
  Stdlib only; the
  Scanner adapters so far: Python (AST) and Rust (`fn`/brace scan,
  `target/` excluded, crates as external references); other languages
  plug into the same map.
- `sample/store.py` + `demo.sh` — mini store (page → controller → model
  → db, chain depth 4, plus an external `paymentsdk.charge_card`
  reference). Run `./demo.sh`: builds the map, answers
  who-calls/chain/impact, checks map vs code, then breaks the code and
  shows the checker catching the unmapped function and call.
- `sample-rust/src/main.rs` + `demo-rust.sh` — the same store in Rust,
  same SQLite map: chain depth 4, `paymentsdk` crate as external
  reference, a decoy function under `target/` that must never enter
  the map. Run `./demo-rust.sh`: check passes, then an unmapped Rust
  function is added and the checker catches it.

## Status

**Ready for testing** — v4, 2026-12-20. Gap-fill done 2026-12-20: POS test core taken to a complete small real project (Arabic web UI, hashed-password login/roles, sale-linked returns, service via test-pos-store/run.sh on port 8766, backup.sh, test_app.py; no public URL — VM behind NAT, local run: `cd test-pos-store && ./run.sh start` then http://127.0.0.1:8766/login, test users manager/manager123, cashier/cashier123, warehouse/warehouse123 — change before any real use). Final corrections applied:
approval only for plan-changing / user-visible / new-data changes
(internal helpers are registered by the agent itself, user does not
pass every function); instructions are fully language-agnostic and
never teach a language — the agent maintains the map itself, and
checker/scanner adapters are optional audit only. Gate 2 rewritten
after test run 1 (POS store): the agent told the user to buy
ready-made software — Ahmed rejected that outright. Gate 2 now
compares alternatives, notes what they lack and what building gains,
and informs the plan; it never dismisses the user to buy ready-made
or refuses to build. If an existing tool fully solves it, that is
presented once as one option with costs, the user decides, and if
they choose build, the agent builds without re-arguing.

## How Ahmed reviews/tests
1. Optional: run `./demo.sh` / `./demo-rust.sh` — chain query and the
   optional checker catching a deliberately unmapped function.
2. Real test: give `PROCEDURE.md` to an agent with one small project
   idea; judge by the test/kill rule below.

## Honest limits
- The map only works if maintained: an agent that codes first and maps
  later (or never) defeats it. The optional `check` catches drift
  where an adapter exists, but only when run.
- The procedure/map/schema/CLI are language-neutral and need no
  per-language instruction; optional scanner adapters exist for
  Python (AST) and Rust (regex/brace-level, not a full parser — macros
  and generics with commas in params can fool it). Dynamic
  calls and same-named functions in different files need more work.
  Inputs are checked by name; outputs (including expected library
  results) are documented, not verified. It prevents getting lost; it
  does not prove correctness.

## Test / kill rule (proposed)

Run it on one real small project with a non-programmer (or Ahmed playing
one). It passes if the agent asks the gate questions instead of coding
immediately, and the final result matches the approved plan. If after
two real runs users just bypass the gates and feel slowed down with no
better result, kill it or narrow it to one niche (e.g. Arabic SMB apps,
Foodics/Salla integrations Ahmed already knows).
