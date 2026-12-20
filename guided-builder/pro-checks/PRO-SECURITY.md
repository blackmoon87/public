# PRO-SECURITY — Auth, Access Control & Hardening Gate

Loaded for **`internal`** and **`pro`** tiers when the project has users or exposes a network surface.

## 1. Role × Route × Scope matrix (defined in Gate 3, tested in Gate 5)
List **every** route/command/endpoint with: allowed roles, methods, CSRF requirement, and the **object scope** — which records that role may touch (own records / own team / own tenant / all).
- Every role promised in `BRIEF.md` exists, is testable, and has least privilege.
- Default-deny: anything not on an explicit public allow-list needs an authenticated session.
- A role whose scope depends on an assignment (team, branch, tenant) must be **impossible to create without that assignment** — otherwise "unassigned" silently means "sees everything".
- The last administrator can never be disabled or demoted.

## 2. Credentials, sessions, login
- **No default or published credentials on the production path.** First run creates the owner through a setup flow (optionally protected by a setup token); demo accounts exist only behind an explicit demo flag and say so.
- Passwords: slow salted KDF (PBKDF2-SHA256 ≥ 200k, scrypt or argon2) + constant-time compare.
- Sessions stored server-side with expiry, rotated on login, ended on logout, password change/reset and account disablement. Cookie flags `HttpOnly; SameSite=Lax` (+ `Secure` over HTTPS).
- Rate-limit failed logins (per account + client). Provide change-password and admin reset flows.

## 3. Input, output, network
- Reject oversized bodies before reading them (`413`).
- Validate everything: reject `NaN`/`Infinity`, negatives where meaningless, malformed ids/dates, unknown enum values → clean `400`, never `500` or a traceback.
- CSRF token (constant-time compare) on every state-changing request.
- Escape every dynamic value **and quote every attribute**.
- Security headers on every response: `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`.
- Bind `127.0.0.1` by default; expose to a network only behind HTTPS and on purpose.
- Secrets come from the environment (`.env.example` committed, real `.env` ignored); never in code or logs.
- First-run/setup endpoints must be **race-safe**: many simultaneous claims → exactly one winner.

## 4. Executable verification (Gate 5)
- Unauthenticated access to every protected route is refused.
- Every role × route pair behaves as the matrix says (including read-only roles attempting writes).
- **Horizontal isolation:** a user of scope A cannot read or mutate scope B's records by changing an id or form field.
- Missing/invalid CSRF refused; lockout engages after repeated failures; `NaN`/`inf`/oversize rejected cleanly.
- Headers present; attributes quoted; setup closes after the first owner and survives a parallel race.
