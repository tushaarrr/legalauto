# QA results

All numbers are copied from tool output, run locally on 2026-11-18 (UTC). Nothing
is rounded by hand. CI configs (`.github/workflows/qa.yml`, `.gitlab-ci.yml`) are
written and linted (actionlint passes), but **have not run on GitHub or GitLab
yet**: nothing has been pushed.

## 0. Existing results still hold

Re-run before any QA change, and again on the final code. Every RESULTS.md figure
matched both times.

| Metric | RESULTS.md | Before QA work | Final code |
|---|---|---|---|
| Field extraction | 72/72 | 72/72 | 72/72 |
| Missing-field flagging | 18/18 | 18/18 | 18/18 |
| Conflict recall | 104/104 | 104/104 | 104/104 |
| False positives | 0/40 | 0/40 | 0/40 |
| Returning clients | 15/15 | 15/15 | 15/15 |
| Reviewer: planted errors caught | 118/148 | 118/148 | 118/148 |
| Reviewer: false alarms on clean records | 0/18 | 0/18 | 0/18 |
| Memory: questions avoided | 13/13, 0 wrong | 13/13, 0 wrong | 13/13, 0 wrong |

Pipeline latency (not a guarded number): median 3.62 s before, 2.89 s final.

## 1. Test counts by type

| Type | Tool | Count | Result |
|---|---|---|---|
| UI end-to-end | Playwright + Gherkin | 9 scenarios × 6 projects = 54 tests | 54 passed (see flake note) |
| API | Postman / Newman 6.2.1 | 25 requests, 60 assertions | 60 passed, 0 failed |
| Contract | Schemathesis 4.33.4 | 954 generated cases, 6 operations | 954 passed |
| Auth | `test_auth.py` | 5 protected routes × 6 bad tokens, plus role, public-route and fail-closed checks | pass |
| Contract regressions | `test_contract_regressions.py` | 5, one per Schemathesis bug | pass |
| SQL integrity | `test_sql_integrity.py` | 4 SQL queries + a row-by-row match + a planted-fault control | pass |
| Load | k6 v2.4.0 | 3 load levels × 20 s | 0 errors |
| Security | OWASP ZAP 2.17.0 | 2 targets, before and after | see §6 |
| Existing | `test_agents`, `test_approve_rescreen` | unchanged | pass |

**Flake:** one of four full Playwright runs had 1 failure in 54. That run took
51 s instead of about 21 s, which points to the dev server compiling cold. I did
not capture which test failed. The other three runs were 54/54. CI retries
twice (`retries: 2` in `playwright.config.ts`).

## 2. Browsers and viewports

Chromium, Firefox and WebKit, each at **mobile 390×844** and **desktop 1440×900**.
That is 6 projects, and every scenario runs in all of them.

| Feature | Scenarios |
|---|---|
| `approval-gate.feature` (existing) | conflict re-screen on approve; nothing filed before approval; reply copyable, never sendable |
| `intake-flow.feature` (new) | sample → screened editable record; process disabled without text; failed extraction shown; reviewer flags and recalled fields shown; follow-ups carry earlier turns; no sideways scroll |

## 3. Bugs found, by tool

| Tool | Finding | Real bug? | Fix | Regression test |
|---|---|---|---|---|
| Schemathesis | `/process` request timed out after 10 s. Cause: the reviewer's email regex is quadratic on long runs with no `@` (20 000 chars took 0.619 s and it grows with the square), and intake text had no size limit. A CPU denial of service. | **Yes** | The regex can only start at the beginning of a run (linear). Text capped at 20 000 chars, question at 2 000, history at 50 turns, names at 300. | `test_contract_regressions` #1, #2 |
| Schemathesis | ST201: `/approve` accepted `checked_against: false` as the integer `0` | Yes, minor (that block is re-screened server-side anyway) | Pydantic strict mode on all models | #4 |
| Schemathesis | ST202 ×2: blank `text` / `question` rejected with a 400 the schema didn't describe | Contract bug | Non-blank is now a schema rule, so blank input gets a documented 422. Two hand-written checks deleted. | #3 |
| Schemathesis | ST103 ×2: malformed JSON returns 400, which wasn't documented | Contract bug | 400 documented on every POST | #5 |
| Newman | `/ask` returned a real model answer | **Bug in my test stub, not the app** | Stub now patches `main.answer_question` and sets a dummy OpenAI key, so any leaked call fails instead of spending | collection asserts the stub's answer |
| Playwright | `getByRole('alert')` matched 2 elements | Test bug (Next.js renders its own empty `role="alert"` route announcer) | Step filters by text | — |
| ZAP | 5 Medium, 6 Low/Info (§6) | Yes (missing headers) | §6 | ZAP re-scan |
| SQL checks | none, on test data or the real `data/crm.csv` | — | — | — |
| k6 | none: 0 errors at every level | — | — | — |

Schemathesis summary:

- **Before:** 437 generated, 5 failures (ST201 ×1, ST202 ×2, ST103 ×2) and 1 error (the timeout).
- **After:** 954 generated, 954 passed. Command: `--checks all --max-examples 50 --seed 1`.

The before run was smaller because it stopped on failures.

**Cost disclosure:** the stub bug above means both Schemathesis runs before the
fix, and one Newman run, sent real `/ask` calls to gpt-4o-mini using the key in
`backend/.env`. `/process` was stubbed correctly throughout. The stub logged
nothing per request, so I can't give an exact call count. The final Schemathesis
run (954 passed) made no real calls.

## 4. JWT auth

New in `backend/app/auth.py`: HS256 tokens that must carry `sub`, `role` and
`exp`.

| Case | Expected | Result |
|---|---|---|
| No token | 401 + `WWW-Authenticate: Bearer` | 401 on all 5 protected routes |
| Expired token | 401 `Token expired.` | 401 on all 5 |
| Wrong signature | 401 `Invalid token.` | 401 on all 5 |
| `alg: none`, missing role claim, garbage | 401 | 401 on all 5 |
| Wrong role (`intake` calling `/approve`) | 403 | 403 |
| Unknown role | 403 | 403 |
| `JWT_SECRET` unset | fail closed | 500 |

- **Roles:** `intake` can process, ask, screen and read stats. Only `approver`
  can call `/approve`, the one route that writes.
- **Public:** `/health` and `/openapi.json`.

## 5. Load test: `POST /conflicts/check`

`/conflicts/check` is a new endpoint: the existing deterministic screen, with no
LLM involved. Nothing that calls the LLM was load-tested. Setup:

- Server: one uvicorn worker on an Apple-silicon Mac, with k6 on the same machine.
- Requests: half use a former client as the opposing party, half use fresh names.

Values are from `--summary-export`, verbatim.

| VUs | Requests | Req/s | p50 (ms) | p95 (ms) | p99 (ms) | Max (ms) | Error rate | Checks failed |
|---|---|---|---|---|---|---|---|---|
| 1 | 10046 | 502.278778721599 | 2.5054999999999996 | 2.705 | 2.749 | 4.2 | 0 | 0 / 20092 |
| 10 | 11373 | 568.4945735835822 | 17.509 | 22.574599999999997 | 25.61568 | 31.961 | 0 | 0 / 22746 |
| 50 | 11180 | 557.3492152268802 | 89.326 | 103.74805 | 114.62039999999999 | 172.892 | 0 | 0 / 22360 |

Throughput levels off at about 560 req/s on one worker. Beyond that, latency
grows with queueing, and no errors occurred. These numbers came from a laptop;
CI runner numbers will differ.

## 6. OWASP ZAP

**How it was run.** Docker isn't available on this machine, and the Homebrew ZAP
cask is disabled because it fails the macOS Gatekeeper check. So the local scans
used ZAP 2.17.0's automation framework with the same jobs a baseline runs:

1. spider (1 min)
2. passive scan only, with no attacks
3. report

The plan is `qa/zap/baseline-plan.yaml`. CI uses the official `zap-baseline.py`
(GitHub: `zaproxy/action-baseline`). Targets:

- Frontend: the production build (`next build && next start`).
- API: the stub server, with the spider started at `/docs`, because a spider
  started at `/` (a 404) found nothing.

### Frontend: 38 URLs crawled before and after

| Risk (confidence) | ID | Finding | Before | After |
|---|---|---|---|---|
| **Medium** (High) | 10038 | Content Security Policy header not set | 5 | **0** |
| **Medium** (Medium) | 10020 | Missing anti-clickjacking header | 3 | **0** |
| Low (Medium) | 10037 | `X-Powered-By` leaks server info | 5 | 0 |
| Low (Medium) | 10021 | `X-Content-Type-Options` missing | 5 | 0 |
| Informational (Low) | 10027 | Suspicious comments | 5 | 5 |

### API: 7 URLs crawled before, 4 after (`/docs` removed)

| Risk (confidence) | ID | Finding | Before | After |
|---|---|---|---|---|
| **Medium** (High) | 10038 | CSP header not set (`/docs`) | 1 | **0** |
| **Medium** (Medium) | 10020 | Missing anti-clickjacking header (`/docs`) | 1 | **0** |
| **Medium** (High) | 90003 | Subresource Integrity attribute missing (`/docs`) | 2 | **0** |
| Low (Medium) | 10017 | Cross-domain JavaScript source file inclusion | 1 | 0 |
| Low (Medium) | 10021 | `X-Content-Type-Options` missing | 1 | 0 |
| Informational (Medium) | 10109 | Modern web application | 1 | 0 |

A third after-scan, with the spider started at `/openapi.json`, found 0 alerts.

**High findings: none in either scan.**

**What changed:**

- `frontend/middleware.ts`: a per-request **nonce** CSP. The layout puts the
  nonce on its inline theme script. It uses a nonce rather than
  `'unsafe-inline'`, which ZAP rates Medium in its own right. `style-src-attr
  'unsafe-inline'` stays because Framer Motion and the charts set `style=""`
  attributes, which can't run code. A side effect: pages now render per request
  instead of being prerendered.
- `frontend/next.config.mjs`: `X-Frame-Options: DENY`, `X-Content-Type-Options:
  nosniff` and `Referrer-Policy`; `poweredByHeader: false`.
- `backend/app/main.py`: middleware adding `nosniff`, `DENY` and `default-src
  'none'; frame-ancestors 'none'` to every response. Swagger `/docs` and
  `/redoc` are **off unless `API_DOCS=1`**: the page loads CDN scripts without
  integrity hashes, and a strict CSP can't cover it.

**Checked in a real browser:** the production build under the new CSP in
Chromium, Firefox and WebKit. Processing works, the theme script runs, the
dashboard loads, and there were 0 CSP console errors.

**Not fixed:** 10027 (Informational) points at comments inside Next.js's own
minified framework chunks, not at app code.

## 7. SQL data integrity

The CRM is a CSV (or Airtable), not a SQL database. `test_sql_integrity.py`
loads it and the matter history into an in-memory SQLite (standard library),
then runs four queries:

1. no duplicate `intake_id`
2. no row that isn't `approved` or has no `approved_at`
3. no conflict match citing a matter missing from the history (a foreign key the
   CSV can't enforce)
4. no unknown conflict status

It also checks the saved row against the approved record column by column
(including a summary with commas, quotes and a newline) and confirms that
re-approving doesn't add a row.

**Negative control:** a copy of the file with a duplicate, an unapproved row, an
orphan matter `M-9999` and status `MAYBE` makes all 4 queries fire.

The real `backend/data/crm.csv` passes all 4 (`python -m
scripts.test_sql_integrity data/crm.csv` exits 0).

## 8. CI coverage

| Stage | GitHub Actions job | GitLab job |
|---|---|---|
| Unit, auth, SQL, deterministic evals | `backend` | `backend` |
| Schemathesis | `contract` | `contract` |
| Newman, report as artifact | `api` (`newman-report`) | `api` (artifact + JUnit) |
| Playwright × 3 browsers | `e2e` matrix | `e2e` parallel matrix |
| k6, 3 levels | `load` (`k6-summaries`) | `load` |
| ZAP baseline | `zap`: frontend + API | `zap`: **API only** |

**GitLab gap:** the official ZAP image has no Node, so the GitLab job doesn't
build and scan the frontend. Point it at a deployed review app to close that
gap.

The paid evals (`eval_samples`, `eval_memory`) are not in CI, because they need
an OpenAI key.
