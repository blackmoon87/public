# PRO-UI — Visual, UX & Accessibility Gate

Loaded for **`internal`** and **`pro`** tiers when the project has a screen (web/desktop/mobile).

## 1. Design tokens, no bare inline CSS
- Ship a real stylesheet (own file or one centralized token block) — never a few lines of inline CSS.
- Semantic custom properties for background, surface, border, text, muted text, accent, accent-contrast, ok/warn/error; light and dark (`prefers-color-scheme` and/or an explicit toggle).
- Contrast **≥ 4.5:1** for body text and button labels, **≥ 3:1** for large text and UI borders.
- No external CDN when the app must work offline/locally; use self-hosted assets or a system font stack suited to the project's language.
- Tabular/monospace numerals wherever numbers are compared in columns (amounts, quantities, dates, ids).

## 2. Language, direction, layout
- Declare `lang` and `dir` for the project's language (RTL for Arabic/Hebrew, LTR otherwise) and use **logical CSS properties** (`margin-inline`, `padding-inline`, `text-align: start`) so both directions work.
- Responsive layout, tables in a horizontally scrollable wrapper: **zero page-level horizontal overflow** at **`1440×900`** and **`390×844`**.
- On a phone the **primary task's key columns** (identity, amount, quantity controls) stay visible **without horizontal scrolling** — hide secondary columns instead of scrolling past the important one. Check it in the emulated viewport; page-level `scrollWidth` alone does not catch a clipped column inside a scroll container.
- Tap/click targets **≥ 40–44px** on touch devices. Clear hierarchy: page title, summary, one primary action, calm secondary actions, a visibly different destructive action.

## 3. Five states on every screen
1. **Loading / pending** — disabled submit or a visible indicator.
2. **Empty** — says what this is and the next action (never a blank table).
3. **Validation / error** — human wording near the cause, saying what to do; never raw exceptions, stack traces, SQL, or `javascript:history.back()`.
4. **Success** — names exactly what happened (the record, the number, the amount).
5. **Confirmation** — before destructive or irreversible actions.

**Ergonomics rule:** never make a person do arithmetic or lookups the app can do (running totals, remaining balance, defaults, search/filter on long lists). Show human names, never raw database ids.

## 4. Executable verification (Gate 5)
1. `python3 ui_check.py <url-or-file> --strict-headers` — viewport, `lang`/`dir`, tokens, theme cascade, label coverage, quoted attributes, no `javascript:` links, no inline styles blocked by CSP.
2. Open the **live app** in a real browser at `1440×900` and `390×844` and look at the pixels: zero console errors / failed assets, `scrollWidth <= innerWidth`, and screenshots of at least: entry/login, home, the primary action, an error state, the mobile navigation.
