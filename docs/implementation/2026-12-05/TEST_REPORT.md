# Test Report: corrections round (5 Dec 2026)

Nothing below is claimed unless it was executed. "Not run" means not run.

## Environment and blockers (precise)
- Linux sandbox, Python 3 with borrowed pure-Python packages (no network), a small `time_machine` shim, local PostgreSQL 16, Django 5.2, `config.settings.test`, `DATABASE_URL` pointed at the **local sandbox Postgres** (`cfs_ops`). The uploaded snapshot's `.env` holds a remote database URL; it was **not used**, was not read into any output, and is **not in the patch**. The first attempt that picked it up failed on DNS (no network), so nothing remote was reached. No production or live database was touched.
- Sandbox clock is 5 Dec 2026, so many existing fixed-date tests fail on the untouched original too (baseline set below).
- **Frontend: `vite`, `vitest` and the Rollup native binary cannot start here** (Linux binaries absent; `node_modules/.bin/vitest: Permission denied`; only win32 Rollup/esbuild packages are installed). Consequently **`npm test` (vitest) and `npm run build` (vite) were NOT run.** Instead:
  - `npx tsc --noEmit` (strict): **clean**.
  - Frontend test files were executed under **Bun's test runner with jsdom and a thin compatibility setup** (not part of the patch) that maps the project's `src/test/setup.ts` to `bun:test`. This runs the same React Testing Library + MSW tests, but it is **not vitest**: treat it as strong evidence, not as the project's official run. Please run `npm test` and `npm run build` on your Windows machine.

## Backend
| Check | Command (abridged) | Result |
|---|---|---|
| Migrations in sync | `manage.py makemigrations --check --dry-run` | **No changes detected** |
| Sourcing app (incl. 13 new correction tests) | `pytest apps/sourcing` | **43 passed** |
| P6 KPI configuration (8 new tests) | `pytest apps/insurance/tests/client_policy/test_kpi_configuration.py` | **8 passed** |
| Root guard suites `backend/tests` | `pytest tests --create-db` | original: **718 passed**; patched before fix: 716 passed, **2 failed**; patched after fix: **718 passed** (see below) |
| Full `apps` regression, patched | `pytest -q -o addopts=""` (whole repo, 29m34s) | apps portion: **6,920 passed, 128 failed, 534 errors** |
| Baseline `apps`, untouched original | same machine and date | 6,762 passed, 128 failed, 534 errors |
| Failure-set comparison (`apps`) | sorted FAILED lists diffed | **identical: 0 new failures** (the 2 extra failures in that whole-repo run were in `backend/tests`, fixed, see below) |

### Two regressions this round's checks found in my earlier delivery, now fixed
The first delivery was compared only on `apps`. Running the repo-root `tests/` folder this time found two guards my work had tripped:
1. `tests/test_views_declare_permissions.py::test_r2...`: four sourcing action views inherited `permission_classes`; the guard requires each to declare it. Added the explicit `[IsAuthenticated]` (same behaviour).
2. `tests/test_schema_and_migrations.py::test_m2...`: its inventory of later `performance` migrations did not list `0021_component_targets_and_component_triggers`. Added that name to the expected list.
No assertion was weakened; no test deleted or skipped.

## New backend tests (21)
- `apps/sourcing/tests/test_corrections.py` (13): SIP and Lumpsum go to the **OPS** queue (not RM, not LOAN) and only OPS staff can claim/be assigned; `{id, full_name}` contract; candidate transactions filtered by product, status and authority; linking shows the transaction status and credits only on verification; duplicate link and duplicate credit refused; only the assigned employee or Admin can link; reversal reverses the credit and the source sees it; Insurance type required, details required when the option says so; the source sees stage, calls and responsible employee; `insurance-types` endpoint.
- `apps/insurance/tests/client_policy/test_kpi_configuration.py` (8): component target/direction/benchmark editable and audited; validation (negative, bad direction, over-precision, benchmark needs a target); API read/patch; non-admin refused; placeholder lines block activation and clearing needs an approval reference (audited); parent weights unchanged by child edits; the `CommonTarget.weight` is not settable (API 400, service has no parameter) and **I15-I18 actual scoring points = 1.00 x 0.125 / 0.500 = 0.25 each**.
- Changed existing test: `test_sourcing_flow.py` routing expectation (SIP/LUMPSUM to OPS).

## Frontend (Bun + jsdom, **not vitest**), one process per test file
Scope: every test file in the folders this patch touched (`src/app`, `features/insurance`, `sourcing`, `kraconfig`, `recurring`, `users`, plus the two menu tests elsewhere): 43 files, **423 passed, 3 failed**.
- New: `SourcingPage.test.tsx` (5): Insurance type shown, required, details required, sent in the request; server field error shown against the Insurance type; source employee sees stage, responsible employee, linked-transaction status and merged history; assigned employee searches candidates, selects and links (sends the version); server refusal (409) shown in the dialog. `ComponentTarget.test.tsx` (1): target/direction/benchmark shown, only the changed fields sent.
- Existing tests I updated (meaning unchanged): the exact-menu tests now expect the new **Business sourcing** entry (`navigation`, `LoanRoleNavigation`, `OwnTaskAccess`, `n4DepartmentVerifiers`); `InsurancePolicies` create-payload now includes `renewal_date: null`; one Delete test now waits for the dialog to finish closing before the second click.
- **3 failures remain and are not caused by this patch:** `ResponsibilityDeadline` (2) and `ResponsibilitySetup` (1) take 12-18 s under this runner. The **same three fail identically on the untouched original** under the same runner. They are likely runner speed/timeouts; please confirm under vitest.
- A single whole-`src` Bun run is not meaningful (one shared DOM; the failing set varies between unrelated files and between runs), so it is not reported.

## Not run / not covered
- vitest, `vite build`, ESLint, any real-browser test, accessibility run, load test, Windows-specific behaviour.
- Full backend suite on Windows with your own venv.
- Pre-existing failures (128 failed / 534 errors in `apps`) are the untouched snapshot's, dominated by fixed-date tests that fail on today's date; I did not edit them.
