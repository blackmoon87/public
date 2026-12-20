# Guided Builder — procedure, not another coder

The product is not an editor or a template app. It is a **domain-neutral, language-neutral procedure** (`SKILL.md` → `PROCEDURE.md` + `pro-checks/` + stdlib verification tools) that forces any coding agent to work cleanly from idea to delivery:

`questions → reality check → contracts → plan-first map → vertical slices (TDD) → gate runner & live review → handover`

## Installable core (copy only these into a skills directory)
- `SKILL.md` — entrypoint and loading order.
- `PROCEDURE.md` — tiered gates (`prototype` / `internal` / `pro`), TDD + minimal-diff rules, and Brownfield mode.
- `pro-checks/` — `PRO-UI.md`, `PRO-SECURITY.md`, `PRO-DATA.md`, `PRO-PRODUCT.md`.
- `planmap.py` — Gate 1→5 planner tracker sharing `codemap.db` (proportional fast-path for simple apps + optional `Q*` multi-round/mid-dev question queue with immutable `kind`/`gate` via `next-questions`/`answer --quote`, backward-only `reopen --slice` that resets downstream approvals and built nodes, `approve --gate G --slice S --quote`, `add-dep` slice ordering with cycle detection, optional `--actor` tagging, lightweight IDs `R*/J*/D*/E*/ROLE*/S*`, `--slice S` rolling gates, approval resets on edits, Entity Lifecycle validation, traceability links, Gate 5 `codemap.py check` integration, and `export-md`).
- `codemap.py` + `codemap_verify.py` + `codemap_team.py` — SQLite **plan-first** map (WAL + indexed for 1,000+ functions / 100+ classes) with `--module` zoom, `search`, `--limit`, `--split-dir` exports, deterministic `export-json` round-trip (`apply-json`), `add-layer-rule` forbidden edge checks, opt-in `claim-slice`/`release-slice` locks & `--actor` attribution, `deprecate [--remove]`, typed contracts (`--inputs name:type`, `--outputs`, `--returns-type`, `--raises`, `--pre`, `--post`, `--test-ref path::test_name` on every non-helper code node), edge kinds (`call|entry|reads|writes`), receiver-aware call matching, optional `(?P<class>...)` rules (empty-match rules stay uncovered), narrow `add-ignore --reason`, `add-test-glob`, `#!` shebang & nested dir scanning, non-comment source-only evidence anchors (3+ char literal word), stub & full `raises` checks, HTTP-route-kind guard, reserved state keys, `--spec-ready`, `--plan-only` (refuses once code exists), `--only-slice`, and fail-closed coverage (`exit 2`; no `--allow-uncovered`).
- `gate.py` — fail-closed runner executing a fixed mandatory core first (`planmap.py check-gate --to 5` or `codemap.py check --strict-pro --complete --spec-ready`), then `gate.json` checks without `shell=True`; refuses missing `codemap.db`, all-optional configs, and shell wrappers, and prints output tails on PASS and FAIL.
- `ui_check.py` — lightweight stdlib HTML/CSS/a11y/CSP smoke check (strips CSS comments, checks labels on `input`/`select`/`textarea`, `img alt`, button names, duplicate `id`s, `<title>`, local CDN dependencies, strict CSP directives). Not a replacement for real browser visual QA.
- `tests/` — unit tests for `codemap.py`, `gate.py`, and `ui_check.py`.

## Not part of the installed core (source repo only)
- `packs/` — optional domain notes. Read only when building that kind of app; never copy into unrelated projects.
- `examples/plan-first/` — minimal, genuine **plan-first** demonstration (validates `plan.json` on an empty directory before introducing code, then runs `gate.py`).
- Historical demos (`sample/`, `sample-rust/`, `demo.sh`, `demo-rust.sh`, `example-store.md`, `test-pos-store/`) remain only in the source repository and are excluded from installed skill folders; retroactive map scripts must not be imitated for new builds.

## Quick verification
```bash
python3 -m unittest discover -s tests -v
bash examples/plan-first/run_demo.sh
# In the source repo only:
./demo.sh
./demo-rust.sh
```

## Honest limits
- **No compiler/LSP replacement:** `codemap.py` guards plan structure, anchors, and contracts (full AST type comparison is built in for Python; other languages plug in via discovery rules and regex anchors). Semantic correctness, dynamic dispatch, and cross-file type inference belong to the project's native compiler/typechecker/linter/test suite executed inside `gate.py`.
- **Approval & plan-first honesty:** `--quote` forces the agent to record the user's claimed reply in `approve`/`answer` (stored in `plan_items.approval_quote`, `journal`, and `export-md`), yet a local CLI cannot cryptographically prove a human spoke that quote or wrote the plan before coding (normal `check --sync` cannot tell if `--plan-only` was skipped). Behavioral evaluations and human review remain necessary.
- **Static analysis gaps:** `codemap_verify.py` does not scan inline `<script>` inside HTML, Python module-level statements/lambdas/aliased calls (`f = fn; f()`), or production code intentionally placed inside `test_*.py` filenames. Anchors are comment-stripped across common languages (`.py`, C-family, `#`-comment, `--`-comment, HTML comments), but checked per file rather than within a single function's span. Full `raises` set matching applies when `raises` lists exception identifiers (or `none`), not free-form prose.
- **UI static audit only:** `ui_check.py` catches direct static CSS contrast (`#hex`/`rgb`), tiny fonts/inline targets, fixed `body` width, fake `.data-theme{}` selectors, empty/punctuation-only labels, `<div onclick>`, leaked tracebacks/`id=NNN`, and CSP headers — it does NOT resolve CSS variables/cascade or JS-rendered layout, so real browser visual QA at `1440×900` and `390×844` remains mandatory.
- **Test discovery:** `gate.py` cannot verify whether a project's custom test runner command matched zero files via a wrong glob pattern; verify test counts in the printed tail output.
- **Map discipline:** `codemap.py` only prevents drift when run continuously via `brief`, `check --sync --complete --spec-ready`, and `gate.py`.
- **Rust adapter:** regex/brace-level helper (macros and complex lifetimes/generics can fool it).

## Test / kill rule
Run the procedure on real projects with non-programmers. It succeeds if the agent stops at Gate 1, writes a verified plan map before code, and delivers a working product matching the approved plan. If users consistently bypass the gates without better outcomes, narrow or retire it.
