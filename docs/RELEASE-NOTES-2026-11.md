# CFS Operations Platform — release notes (November 2026 release)

Status: **release candidate, not yet released.** State on 20 Nov 2026: branch `integration/friend-approved-release` has HEAD
`c93536f`, identical to `origin/main` (0 commits ahead). Redemption, Leave and the Portfolio redesign (flags off) are in that
HEAD. **Insurance, the Insurance / Insurance Manager / Loan roles, the Insurance Manager role-grant workflow, Daily KRA
Progress, the Priority SLA policy and the `cfs_precheck` additions are uncommitted working-tree changes** (17 new migrations),
never run by CI. Nothing here has been deployed. See `docs/PRODUCTION-RUNBOOK.md`, section 1.

Verification evidence for the working tree (19-20 Nov 2026, disposable PostgreSQL databases only, never production):
- Backend, full run: 8,045 passed, 10 skipped (Redemption database tests marked "not a transition"), 1 failed; coverage 95.20%
  against the 95% gate. The failure (an allow-list in `test_r16_field_history.py` that did not yet know the Insurance
  deactivation write) was fixed in the test and that test passes; **the full backend suite has not been rerun since**.
- Focused after that: migration graph and `cfs_precheck` tests 1,064 passed; Priority SLA tests 80 passed;
  `makemigrations --check` no changes; OpenAPI validation (`--fail-on-warn`) exit 0.
- Frontend: `tsc --noEmit`, ESLint and `vite build` exit 0. Vitest: 108 files, 1,098 tests. **No single full run has passed
  yet**: two full one-worker runs on the development machine failed 10 and then 6 tests, every one a timeout (or a 3-second
  wait) in a different file, each passing when rerun alone. One deterministic case (Product Master duplicate code) was fixed in
  the test. CI is the evidence still to be gathered.
- Browser E2E (Playwright, local only): 7 passed. They cover login (Admin creates an Employee) and the Redemption journeys A, B,
  C, D, E and G only. **There is no browser E2E for Insurance, the Loan role, the Insurance Manager grant workflow, Daily KRA
  Progress, Leave or the Portfolio Product Master.**

## What is in this release

### Integration additions (working tree, uncommitted)
- **Insurance module** (no feature flag; live on deploy, gated by roles and object-level scope): prospects, follow-ups, clients,
  policies, renewals, insurers, business receipts. A user sees only records assigned to them; the Insurance Manager also sees
  the unassigned queue. Admin and Boss gain no access from their own roles. A verified Insurance business transaction links an
  Insurance client; a deactivated user's assigned clients, policies and cases are released to the unassigned queue.
- **Roles**: Insurance, Insurance Manager (renewal management only) and Loan, created by `accounts` 0023 with no members.
- **Insurance Manager role-grant workflow** (`accounts` 0024): one Admin requests, a different Admin approves or rejects, and
  an authorized Admin other than the target executes; the requester may execute after another Admin has approved (owner
  decision). Direct granting through the user form or API is refused; removing the role stays a single-Admin action.
- **Daily KRA Progress** (no flag; `performance` 0019): own page, team view, remarks, append-only day-close snapshots written
  by a Celery Beat job every 15 minutes from the company calendar's closing time, 7-day catch-up, audited correction command.
  The approved calculation and closing policy is unchanged by this release. Open owner decisions are listed in the runbook,
  section 7.
- **Priority SLA**: Critical 2 h (120 min), High 4 h (240), Medium 8 h (480), Low 24 h (1,440) through
  `configure_priority_sla`. Production holds the earlier 8/24/48/72-hour mappings, so a dry run, owner review and a separately
  approved `--force` are required; running clocks never change.
- **`cfs_precheck`**: read-only checks for the integration migrations, the three roles and their grants, notification kinds and
  the Priority SLA mappings (`--require-sla`, implemented, opt-in).
- **Responsibilities** page department filter (client side); Users screen tab for role-grant requests.
- **Not in this release**: Custom KPI Line; no new feature flags; the three Portfolio flags are unchanged and default OFF.

### Clients and portfolio
- Client onboarding from converted leads, assignment history, client KYC status.
- **Portfolio review is an Admin-only workflow** (30 Oct 2026): a non-Boss Admin recommends/returns a submitted proposal and
  approves/returns/rejects a recommended one. The Boss has no authority in it. Every revision, proposal line and decision is
  kept (append-only); a rejected review keeps its remarks (database-enforced).
- Review schedule page for RMs; client context and client history panels (approved value history, past reviews, recent
  activities, open opportunities).
- **R16 field-presence history** (append-only; stores presence only, never PAN/mobile/e-mail values).
- **KYC gate**: new business cannot be submitted or verified until the client's KYC is COMPLETED (`KYC_GATE_STAGES`);
  KYC is recorded only by the Operations department verifiers.

### CRM and business transactions
- RM activities, opportunities, IAP register and sessions.
- **IAP evidence verification by HR** (N5): one append-only decision per session; a rejected session is corrected by a new one.
- **My Schedule** (P3/P4): appointments and scheduled IAP sessions (plans only — they never count for any KPI).
- Transactions are submitted by the RM and **verified by the department that owns the product bucket** (Operations: SIP, Lumpsum,
  Other; Insurance; Loan). Nobody verifies their own submission or business credited to them. `REVERSED` means a correction of a
  verified entry.
- **Flow Report** (read-only): verified investment inflows, SIP run-rate, insurance/loan booked, unclassified. Outflows are
  reported as "not recorded" and Net Flow as "unavailable" while the Redemption module is switched off
  (`REDEMPTIONS_ENABLED`, off by default); when it is on they come from verified redemption executions.
- RM daily tracker and dashboards.

### Verification rules (Admin)
- Admin chooses, per category (SIP, LUMPSUM, NONE, INSURANCE, LOAN, KYC), whether every eligible member of the protected
  department verifies or only named members. The department scope can never be widened; changes need a reason, are audited,
  and a change that would leave a category with nobody able to verify is refused.

### Performance / KRA (R01–R16)
- Metric engine and live preview for the RM items, target overrides with approval and database guards, month governance
  panel (including the R12 shadow comparison), activation-readiness command (`cfs_activation_readiness`).
- The RM metric code (`apps/performance/metrics/rm.py` and the KRA engine/config services) is **modified in the working tree
  compared with the last commit** (for `rm.py` roughly +448/−106 lines). Its behaviour is pinned by the 512 performance
  tests, which pass, but a formula-level review of R01–R16 by the KRA owner is recommended before release; this release
  note does not claim the formulas are unchanged.

### Leads
- Call logging with void/correction, follow-up queue and reminders, closure requests.

### Platform
- Tasks, SLA clocks, notifications, calendars, recurring responsibilities, overdue cases, command centre with job heartbeats,
  realtime events, incentives, audit log (append-only at database level).
- **Action Center** (N6): RM daily cards. Built but **off** until `ACTION_CENTER_ENABLED=True` (backend) and
  `VITE_ACTION_CENTER=true` (frontend build).

## Database changes
**Authoritative list and order: `docs/PRODUCTION-RUNBOOK.md`, section 11, and the `cfs_precheck` output.** The table below is the
2 Nov 2026 batch (15 migrations, additive) and is kept for its data checks. The integration additions are 17 further
migrations: insurance 0001-0013, accounts 0023 and 0024, notifications 0010 and performance 0019. Reversing the insurance
migrations or performance 0019 deletes data once used; rollback means restoring a verified backup to a new database.
| App | Migrations | Purpose |
|---|---|---|
| accounts | 0015–0020 | HR IAP verification grant; MIS department-bound verification; Admin verification-rules grant; KYC by Operations only; Admin-only portfolio review grants |
| clients | 0004–0007 | rejection-remarks constraint; field-presence history; portfolio proposal workflow; Admin-only review |
| crm | 0003–0005 | rejection-note constraint; IAP decisions; appointments and scheduled IAPs |
| leads | 0006 | call correction (void) |
| org | 0006 | `date_of_leaving` |
| performance | 0011–0013 | target overrides, approval step, database guards |
| verification | 0001 | verification rules and named verifiers (new app) |
Data checks that can stop a migration (they change nothing and print the offending rows): crm 0003 (rejected transactions
without a note), clients 0004 (rejected reviews without remarks), performance 0013 (overrides that break governance rules).
`python manage.py cfs_precheck` reports all of them read-only before you migrate.

## Settings and flags that change behaviour
| Setting | Default in code | Meaning |
|---|---|---|
| `ACTION_CENTER_ENABLED` | False | Action Center API (404 when off) |
| `KYC_GATE_STAGES` | `TRANSACTION_SUBMIT`, `TRANSACTION_VERIFY` | stages blocked until KYC is COMPLETED |
| `IAP_R12_COUNTING` | `EXCLUDE_REJECTED` | how HR IAP decisions affect R12; changing it needs a recorded approval (`IAP_R12_MODE_APPROVAL`) |
| `DEPARTMENT_TRANSACTION_VERIFIER_BUCKETS`, `DEPARTMENT_KYC_VERIFIERS` | OPS / INS / LOAN mapping | protected verifier departments (not editable on screen) |

## Known limitations and open decisions
- Priority SLA, the Insurance Manager workflow, Insurance and Daily KRA need the owner's deployment steps in the runbook
  (backup and restore test, `cfs_precheck` before and after `migrate`, exactly one Celery Beat process, `configure_priority_sla`
  dry run then `--force`). Render and Vercel mechanics, the deploy branch, the release tag name and media storage are **TO CONFIRM**.
- Vercel Preview deployments stay prohibited while `frontend/vercel.json` rewrites `/api` to the production Render API.
- Open owner decisions: Daily KRA DK-1, DK-3, DK-4 and DK-11; team visibility; Insurance audit visibility for managers.
- Insurance residual gaps: prospects are not released when their owner is deactivated; unlinking a login, moving department and
  removing a role do not release records.
- R12: the `VERIFIED_ONLY` shadow is to be reviewed once November 2026 data is complete (target **2026-11-30**); no automatic switch.
- KYC gate does not yet cover portfolio-review submission (not approved for gating).
- Action Center reminders ("Phase 2") are not approved; only the read-only cards exist.
- Security hardening beyond secure cookies and SSL redirect (for example HSTS) is not yet specified or applied.
- Redemption module (Phase 5, packages 1-9) is built and tested but **off and not deployed**: requests, executions, portfolio
  updates with RM declarations, outflow and Net Flow, lifecycle notifications and realtime signals. Realtime delivery is
  blocked on the production topology (see `docs/PRODUCTION-RUNBOOK.md`, section 10.5); notifications and polling work
  without it.
- Style gates: `ruff check` and `ruff format --check` were clean on the working tree on 19-20 Nov 2026.
