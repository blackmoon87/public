---
name: guided-builder
description: Use when a person (often non-technical) asks an agent to build any software — an app, API, CLI, bot, automation, website — and the agent must not rush into code. Imposes a gated procedure from idea to delivery (questions, reality check, plan with product/UI/security/data contracts, code map, vertical slices, executable quality gate, handover) so the result is a usable product, not a demo script.
---

# Guided Builder

A **procedure, not another coder.** It forces any agent to work properly from idea to delivery. It is **domain-neutral**: it applies to any kind of software. Nothing in the core files is about a particular kind of app.

## How to use
1. Read `PROCEDURE.md` fully and obey its gates in order. No code before Gate 4 is approved.
2. At Gate 1 initialize the **shared plan database** immediately with `planmap.py init` (do not wait until Gate 3.5) and choose the **App Tier** (`prototype` / `internal` / `pro`). Keep ceremony proportional: simple projects take 1 short question round (`0` `Q*` rows needed), 1 slice, and 1 `MAP.md`; complex projects queue real unknowns as `--kind question` (`Q*`, global or `--slice S`), ask `2–4` per round via `next-questions`, and resolve via `answer` (or `reopen --slice` if a mid-dev Gate 4 discovery impacts an old slice). Track Gate 1 rules (`R*`) and journeys (`J*`), Gate 2 decisions (`D*`), Gate 3 entities/roles/slices (`E*`/`ROLE*`/`S*`), and advance only with `planmap.py advance`. Load only the modules that tier needs:
   - `pro-checks/PRO-UI.md` — screens, tokens, language/direction, responsive, five states.
   - `pro-checks/PRO-SECURITY.md` — roles × routes × scope, credentials, sessions, hardening.
   - `pro-checks/PRO-DATA.md` — constraints, exact values, atomic transactions, backup + tested restore.
   - `pro-checks/PRO-PRODUCT.md` — **product vs script**: Day-1 owner story, entity lifecycle matrix, empty-start rule, journeys, "must never break" rules, honest "Not yet" list, fresh-eyes review.
3. Gate 3.5 deepens the **same** `codemap.db` before coding (nodes start `planned`, flip to `built`); never generate it from finished code. Link every rule/journey/entity/slice to its nodes/tests with `planmap.py link`, then pass `planmap.py advance --to 4` (or `advance --to 4 --slice S` for multi-step rolling slices). Re-read with `codemap.py brief [--module M | --slice S] [--limit N]`, `codemap.py search <q>`, and `planmap.py status [--slice S]` at the start of every session, slice, or after any context loss. It works for any language/format via per-project discovery rules (with optional `(?P<class>...)`) and evidence anchors; unverifiable source fails closed (exit 2).
4. Gate 5: prove it with executable checks — `gate.py --config gate.json` (combining `codemap.py check --strict-pro --complete --spec-ready` with the project's native typechecker/linter/test/security tools), `ui_check.py`, a Day-1 journey test from an empty install, and an independent fresh-eyes review. Passing the author's own tests is not "done".

## Installable core (stdlib only)
- `SKILL.md`, `PROCEDURE.md`, `pro-checks/`, `tests/`
- `planmap.py` — Gate 1→5 planner tracker inside the shared `codemap.db` (`init`, `set`, `add [--slice S]`, `approve [--slice S] --quote "..."`, `next-questions`, `answer --quote "..."`, `reopen`, `add-dep`, `link`, `status [--slice S]`, `check-gate [--slice S]`, `advance [--slice S]`, `export-md`). Supports optional multi-round/mid-dev `question` queues (`Q*`, immutable `kind`/`gate`), non-placeholder entity lifecycle cells (`N/A — <reason>` allowed), verbatim `--quote` attestation recorded in the journal and `export-md`, optional `--actor` attribution, slice `depends_on` ordering with cycle checks, backward-only `reopen` that resets downstream approvals and built nodes, and rolling slices; blocks advancing when open questions, approvals, lifecycle cells, dependencies, traceability links (`R/J/E/S → node/test`), or Gate 5 `codemap.py check` fail.
- `codemap.py` + `codemap_verify.py` + `codemap_team.py` — SQLite **plan** (WAL-enabled, indexed for 1,000+ functions / 100+ classes) of entries/functions/data/calls/external references with `--module`, typed contracts (`--returns-type`, `--raises` with full Python exception-set comparison when listing exception names, `--pre`, `--post`, `--test-ref` on every non-helper code node), edge kinds (`call|entry|reads|writes`), `deprecate [--remove]`, `search`, `export-md [--split-dir]`, deterministic git-mergeable `export-json` (round-trips through `apply-json`, excluding reserved state keys), project-defined `add-layer-rule` boundary enforcement, opt-in `claim-slice`/`release-slice` multi-agent locks (zero friction when unclaimed), `--actor` journal attribution (`GUIDED_BUILDER_ACTOR`), receiver-aware call matching, non-comment source-only evidence anchors (3+ char literal word), discovery rules (`(?P<class>...)`, empty-match rules stay uncovered), narrow `add-ignore --reason`, `add-test-glob`, `#!` shebang & nested dir scanning, stub detection, HTTP-route-kind guard (`GET|POST ... /path`), reserved state keys (`gate`, `tier`, `*_approved_at`, `slice:*`), and journal. Checks: `--spec-ready`, `--plan-only` (refuses if code already exists), `--only-slice`, `--sync`, `--complete`, `--strict-pro` (requires entries + anchored contracts). No `--allow-uncovered` bypass.
- `gate.py` — fail-closed runner executing a fixed mandatory core first (`planmap.py check-gate --to 5` if initialized, else `codemap.py check --strict-pro --complete --spec-ready`), refusing missing `codemap.db`, all-optional configs, or shell wrappers (`sh -c`, `env sh -c`, etc.), without `shell=True`. Prints output tail on PASS and FAIL.
- `ui_check.py` — stdlib static HTML/CSS/a11y/CSP auditor (checks viewport, static color contrast, tiny fonts/targets, oversized body width, `[data-theme=]` / `@media prefers-color-scheme`, empty labels, Unicode-aware `aria-label`, `<div/span onclick>`, leaked tracebacks/`id=NNN`, headers/CSP). Does not replace real browser visual QA.
- Tests: `python3 -m unittest discover -s tests`.

## Not part of the installed procedure (source repo only)
- `packs/` — optional domain notes (read one only if the project is that kind of app; never copy its rules into an unrelated project).
- `examples/plan-first/` — tiny genuine **plan-first** reference (`plan.json` checked on an empty dir before code).
- Legacy worked examples exist only in the source repository (not copied into installed skill folders); never imitate retroactive map-generation scripts.

## Rules that never change
- The user decides; never answer a build request with "go buy something ready-made".
- Never invent prices, deadlines or capabilities you did not verify.
- If stuck or unsure, stop and ask — do not guess and build.
- User-facing wording is in the user's language (Arabic by default, per `AGENTS.md`).
- Honest limit: these local tools catch drift, missing contracts, and structural gaps, but cannot cryptographically prove a human approved a gate or answered a question — honesty and review remain mandatory.
