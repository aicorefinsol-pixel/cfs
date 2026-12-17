# CFS Operations Platform — production runbook

Scope: how to take the November 2026 release candidate to production safely and how to back out. It is written from the
repository only. Items marked **TO CONFIRM** depend on Render / Vercel / GitHub settings that are not stored in the repo.
Nothing in this runbook is to be executed without the owner's explicit approval for that step.

**Status legend used below:** **[BUILT]** built and tested in the repository; **[FUTURE]** requires future
implementation; **[OWNER]** requires owner approval or a decision; **[VERIFY]** requires production verification
(nothing here has been deployed or run against production).

## 0. Roles and approvals
- Owner approves: committing/pushing, production migration, flag changes, production settings changes.
- The person who has Render/Vercel/GitHub/database access performs the production steps; credentials are never pasted into
  chat, tickets or documents.

## 1. Gates before any deployment
1. **Work is committed and reviewed.** The release branch is `integration/friend-approved-release`. **State when this was
   last updated (20 Nov 2026): its HEAD `c93536f` is identical to `origin/main`, i.e. 0 commits ahead.** HEAD already holds
   Redemption (Phases 1-4 and Phase 5 packages 1-9), Leave Phases 1-4 and the Portfolio redesign (all flags off). The
   following exist **only in the working tree, uncommitted and never run by CI**: Insurance, the Insurance / Insurance Manager /
   Loan roles, the Insurance Manager role-grant workflow, Daily KRA Progress, the Priority SLA 2/4/8/24-hour policy, the
   `cfs_precheck` additions, and 17 new migrations (insurance 0001-0013, accounts 0023 and 0024, notifications 0010,
   performance 0019). Committing is not deployment: production contains none of it. It needs the owner's review of the whole
   release, a pushed branch with green CI, and a tagged commit (the tag name is **TO CONFIRM**). Whether the branch is merged
   to `main`, and which branch Render deploys from, are **TO CONFIRM**. CI also runs `ruff check` and `ruff format --check`
   repo-wide. A verified backup copy of the working tree (`CFS-SAFE-BACKUP-...` on the owner's machine) exists; keep it until
   the release is tagged.
2. **CI green**: backend `ruff check`, `ruff format --check`, `makemigrations --check`, OpenAPI validation, pytest; frontend
   lint, typecheck, vitest, build. (Status of the style steps: see `docs/RELEASE-NOTES-2026-11.md`.)
3. **Database backup taken and restore-tested** on a scratch database (never on production). A verified backup is
   **REQUIRED** before `migrate` (section 4.1). TO CONFIRM: Render managed backup / point-in-time settings and the date of
   the last restore test.
4. **Migration rehearsal** on a restored copy of the production backup: run `cfs_precheck`, then `migrate`, then
   `cfs_precheck` again, then the smoke tests in section 5. Do this on the copy, never on production first. Every command
   in this runbook (web, worker, Beat, `migrate`, `cfs_precheck`, the SLA commands, `capture_daily_progress`) must run with
   `DJANGO_SETTINGS_MODULE=config.settings.prod` (section 3.1).
5. **Owner decisions recorded** (see section 7).

## 2. Read-only pre-check (production, owner-approved, by the person with access)
```
DJANGO_SETTINGS_MODULE=config.settings.prod python manage.py cfs_precheck
```
`manage.py` and Celery default to the **dev** settings (`config/settings/dev`), so the production settings module must be
set explicitly for every command below. `cfs_precheck` is run **twice**: BEFORE `migrate` (structural and read-only; it
lists every pending migration) and AFTER `migrate` (section 3 step 6; everything `applied`). A third, strict mode is run
only after the Priority SLA configuration step (section 12):
```
python manage.py cfs_precheck --require-sla
```
`--require-sla` is **implemented** in this release (`cfs_precheck.py`, `check_priority_sla`); `cfs_precheck --help` lists it.
It verifies that the four Priority SLA mappings exist and point at the new rules (URGENT to `PRIORITY_CRITICAL_2H` 120 minutes,
HIGH `PRIORITY_HIGH_4H` 240, MEDIUM `PRIORITY_MEDIUM_8H` 480, LOW `PRIORITY_LOW_24H` 1440). Run before the SLA step, or on a
database that has not yet been migrated to `accounts` 0024, it is **expected to report NOT READY**; that describes the
database, not the code.
The default mode runs inside a READ ONLY transaction and rolls back. Read, in this order:
- `== Migrations`: every `pending` line is a migration this deployment will apply; `required before … MISSING` must not appear.
- `== Migration history`: "applied but not in this code" and "baseline gap" must both say `none`; anything else means the
  database and the code disagree — stop and investigate.
- `== N3 constraint pre-check`: both counts must be `0` (otherwise crm 0003 / clients 0004 refuse to run and change nothing).
- `performance 0013 data check`: must report that no override breaks the governance rules while 0013 is pending.
- `== Release readiness`: confirm the flags (`ACTION_CENTER_ENABLED`, `KYC_GATE_STAGES`, `IAP_R12_COUNTING`, and the Redemption,
  Leave and Portfolio flags of section 3.1) are what you intend (every feature flag stays OFF at release; Insurance has no flag, see section 13) and
  that every verification category has at least one eligible verifier (`eligible verifiers now`), especially Operations
  (SIP, LUMPSUM, NONE, KYC).
- `== Schema`: baseline triggers missing must be `none`.
`python manage.py schema_audit` (models vs real tables, read-only) can be run the same way.

## 3. Deployment sequence (TO CONFIRM the exact Render/Vercel mechanics)
1. Announce a short maintenance window; stop or pause background workers (Celery worker and beat) if the platform allows.
2. **Backup (REQUIRED):** take a fresh backup immediately before migrating, verify it can be restored (section 4.1), and note
   its identifier. Do not run `migrate` without it.
3. Deploy the backend code from the release tag (section 3.1 lists the environment variable names).
4. **Pre-migration check:** `python manage.py cfs_precheck` (structural, read-only, section 2). Every `pending` line must be
   expected (section 11); stop on any disagreement.
5. Run `python manage.py migrate` once (migration list and order: section 11). Migrations are additive; several create
   append-only database triggers. A forward data check that fails stops with a message and changes nothing — fix the data
   (owner decision) and re-run.
6. Run `python manage.py check` and `python manage.py cfs_precheck` again: all migrations `applied`, no baseline gap,
   `triggers of applied newer migrations missing: none`.
7. **Start order: web, then the Celery worker, then exactly ONE Celery Beat process** (never two Beat processes: each scheduled
   entry would fire twice). All three use `config.settings.prod`. The scheduled jobs are listed in section 15; after
   starting, **[VERIFY]** that Beat loaded every entry and that the heartbeats of section 5.1 appear.
8. **Priority SLA configuration** (section 12; separately approved steps), then `cfs_precheck --require-sla`.
9. **Roles:** the Insurance, Insurance Manager and Loan groups now exist with no members; assignment is section 13.
10. Deploy the frontend (Vercel) **manually, to Production only**, from the same tag (section 17). `frontend/vercel.json`
    proxies `/api/*` to the Render service and serves the SPA for everything else. `VITE_ACTION_CENTER` stays unset.
11. Run the smoke tests (section 5).

### 3.1 Environment variable names (names only; values live in the hosting settings, never in this repository or in chat)
Verified against `backend/config/settings/base.py` and `prod.py`. Set the same values for the web, worker and Beat processes
unless noted.
| Name | Purpose / release state |
|---|---|
| `DJANGO_SETTINGS_MODULE` | **must be `config.settings.prod`** for web, worker, Beat, `migrate`, `cfs_precheck` and every management command. `manage.py` and `config/celery.py` default to `config.settings.dev`; only `wsgi.py` / `asgi.py` default to prod. |
| `DJANGO_SECRET_KEY` | required |
| `DJANGO_DEBUG` | must be false |
| `DATABASE_URL` | required (PostgreSQL) |
| `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `CORS_ALLOWED_ORIGINS` | required; lists. `DJANGO_ALLOWED_HOSTS` must also include the host the browser page is served from (section 10.4). |
| `CELERY_BROKER_URL` | Redis broker for worker and Beat |
| `CHANNEL_REDIS_URL` | Channels layer; the same Redis for web and worker (section 10.4) |
| `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `DEFAULT_FROM_EMAIL` | outgoing e-mail (**TO CONFIRM** which are set in production) |
| `MEDIA_ROOT` | upload location (**TO CONFIRM** persistent storage on Render) |
| `TRUSTED_PROXY_COUNT` | number of trusted proxies for client-IP handling (default 0) |
| `SLA_BOSS_RESOLVER`, `LOGIN_THROTTLE_IP_RATE`, `LOGIN_THROTTLE_EMAIL_RATE` | operational tuning; code defaults apply when unset |
| `ACTION_CENTER_ENABLED` | feature flag, leave unset/false at release |
| `REDEMPTIONS_ENABLED` | feature flag, leave unset/false at release |
| `LEAVE_REQUESTS_ENABLED` | feature flag (Leave Phase 4 requests), default off, fails closed; leave unset/false at release |
| `PORTFOLIO_BASELINE_ENABLED`, `PORTFOLIO_CHANGES_ENABLED`, `PORTFOLIO_REVIEW_TRACKER_ENABLED` | Portfolio feature flags, default off, fail closed; leave unset/false at release; activation order in section 16 |
| `REDEMPTION_PORTFOLIO_REMINDER_DAYS`, `REDEMPTION_PORTFOLIO_ESCALATION_DAYS`, `REDEMPTION_PORTFOLIO_ESCALATION_REPEAT_DAYS`, `REDEMPTION_PORTFOLIO_OPS_MANAGER_EMAIL`, `REDEMPTION_PORTFOLIO_UNABLE_MAX_DAYS` | Redemption Phase 5 settings of section 9.5 (safe defaults) |
| `VITE_ACTION_CENTER`, `VITE_REALTIME_URL` | frontend **build** variables (Vercel); the first stays unset, the second see section 10.4 |
Insurance and Daily KRA Progress have **no feature flag and no environment variable**: Insurance is live on deploy and is
gated only by the roles of section 13; Daily KRA Progress is live on deploy and runs from the Beat job of section 15.

## 4. Backup, rollback and recovery
### 4.1 Backup (REQUIRED before migrating)
- A **verified** backup of the production database is required before `migrate` (section 3 step 2). "Verified" means it was
  restored into a scratch/new database and `cfs_precheck` and a few row counts were checked there. TO CONFIRM how Render
  takes and restores backups.
### 4.2 Rollback
- Do **not** try to reverse migrations on production. Several reverse operations refuse by design once data exists
  (verification rules changes, HR decisions, field-presence history, portfolio proposals/decisions, target-override
  decisions, scheduled IAPs) so history is never lost.
- **WARNING: the Insurance migrations (`insurance` 0001 and 0004-0013) and `performance` 0019 DELETE DATA when reversed
  after use.** Their reverse operations drop tables (for `performance` 0019 that includes the append-only Daily Progress
  snapshots); never reverse them, and never run `migrate <app> <earlier migration>`, over live data.
- **Rollback after any data has been created** (Insurance records, Daily Progress snapshots, Leave or Redemption
  entries, SLA clocks created under the new mappings): restore the verified backup **to a new database**, point the
  services at it, and redeploy the **previous release tag**. Everything entered after the backup is lost, so decide quickly
  and record what was lost.
- Failure **before** `migrate` finished or immediately after: stop traffic, restore the backup taken in step 3.2 to a new
  database, point the service at it, redeploy the previous release. TO CONFIRM how Render performs a restore.
- Failure after real use: prefer a forward fix (new migration/code) over restoring, because a restore loses data entered
  since the backup.
- Feature flags are the fast switch: `ACTION_CENTER_ENABLED` off hides the Action Center without a deploy; the Redemption,
  Leave and Portfolio flags work the same way. Insurance and Daily KRA have no flag: the quick containment is to remove
  members from the Insurance groups (section 13) or pause Beat.
- Keep the previous release tag and the pre-release backup until the release has run cleanly through one month-close.

## 5. Smoke tests after deployment (production, read-mostly)
Insurance, the Loan role, the Insurance Manager grant workflow and Daily KRA Progress have **no browser end-to-end test**
(accepted limitation, section 18); they are covered by backend and component tests only, so the checklists in 5.2 are the
only end-to-end acceptance evidence for them. Use a test user, not a real employee's account.
### 5.1 Health and heartbeats
- `GET /api/v1/health/` answers.
- Command Center job heartbeats: every job of section 15 reports a fresh success. The heartbeat names are
  `recurring.generate_recurring_tasks`, `sla.evaluate_sla_clocks`, `leads.notify_due_followups`,
  `performance.daily_kra_calculation`, `performance.kra_month_close`, `redemptions.portfolio_update_reminders`,
  `leave.consume_ended_days`, `leave.pending_reminders`, `leave.escalation_sweep`, `portfolio_review_kra.quarter_job`,
  `insurance.run_renewal_schedule` and `performance.daily_progress_day_close`. A job that finished but failed for some items
  (for example the Daily Progress close for one employee) shows a partial failure and must not be read as a clean success.
### 5.2 Functional checks
- Sign in as Admin; open Users, Audit log, Verification rules (the six core categories, DEPARTMENT mode unless configured; REDEMPTION is hidden while its flag is off; whether the PORTFOLIO category is listed is **TO CONFIRM**).
- Operations user: Business transactions list, Clients (KYC) visible; HR user: IAP verification page.
- RM user: My dashboard, My schedule, Clients, Business transactions (own only); a client profile opens with context and
  history panels.
- Admin: Portfolio reviews queue opens; KRA configuration and month governance pages open.
- Leave, CRM and Portfolio screens load (Portfolio screens show the flag-off state; nothing is activated).
- Flow Report responds (`/api/v1/crm/flows/`) and, while `REDEMPTIONS_ENABLED` is off, shows outflows as "not recorded"
  with the unchanged inflow figures. After the redemption flag is turned on, see section 9.6.
- **Insurance** (as an Admin with `accounts.manage_users`, create a test user, link an active employee, assign the Insurance
  role): the user sees an Insurance client **assigned to them**; another user's Insurance client answers **404**; as an
  Insurance Manager (separate test user, section 13) the unassigned queue is visible and an assignment can be made; create a
  renewal case; log a call; record a receipt. Remove the test role assignments afterwards.
- **Insurance Manager grant workflow**: as Admin A, request Insurance Manager access for a test Insurance user (nothing is
  granted); confirm Admin A sees no approve or reject buttons; as Admin B approve it, then execute; confirm the test user now
  holds the role and the audit trail shows request, approval and execution; confirm adding the role directly in the user form
  is not offered. Remove the test role afterwards.
- **Loan** role: a test Loan user sees own tasks and own responsibilities and nothing else.
- **Daily KRA Progress**: an employee's own page opens; HR team view opens and the department filter works; save a remark on
  a KPI line; after the first 15-minute Beat run the closed snapshot of a past day shows and `closed_snapshot.differs` is
  reported only where figures really differ (section 14).
- **Responsibilities** page: the department filter works.
- Notifications inbox loads, realtime connects (only if section 10.5 is resolved), and a scheduled job has logged a heartbeat in
  the command centre.
- No error spike in the logs; the audit log shows only expected entries.

## 6. After release
- Record the release tag, deployment time, backup identifier and the `cfs_precheck` output (no secrets in it) with the release.
- Calendar items: R12 shadow review due **2026-11-30**; first KRA month close on 1 Dec 2026 (watch the job).
- Confirm the Beat process count is exactly one and that the Daily Progress job has closed the first working day after deployment.

## 7. Owner decisions that still gate parts of the release
| Topic | Current state in code | Decision needed |
|---|---|---|
| R12 counting mode | `EXCLUDE_REJECTED` (interim), `VERIFIED_ONLY` shadow shown | review after November data; a mode change needs Admin/Boss approval recorded in `IAP_R12_MODE_APPROVAL` |
| KYC gate | submit + verify gated; portfolio-review submit not gated | confirm whether `PORTFOLIO_REVIEW_SUBMIT` should be gated |
| Action Center | built, off | go-live date and audience; reminders are not approved |
| Security hardening | secure cookies + SSL redirect only | requirement list (for example HSTS, header policy) and approval to change production settings |
| Priority SLA | production holds the older 8/24/48/72-hour mappings; the 2/4/8/24-hour policy is built | owner review of the dry run, then separate approval of `--force` (section 12) |
| Insurance Manager visibility | the role adds renewal management only and never widens the Insurance scope | the owner decision on team-wide visibility is still open (comment in `apps/accounts/roles.py`) |
| Portfolio flags | built, all three OFF | one-at-a-time activation approvals (section 16) |
| Daily KRA Progress | live on deploy, no flag; the approved calculation and closing policy (section 14) is not redesigned here | still open: DK-1 (a per-working-day target versus the Leave module), DK-3, DK-4 (snapshot timing) and DK-11 (whether team visibility equals organisation visibility). No new business rule is assumed |
| Insurance audit visibility | an Insurance Manager sees audit rows of records in their own scope; `insurer` and `option` rows are not shown to managers | owner decision |
| Insurance go-live | Insurance has no flag and is live on deploy, gated only by the three roles, which start with no members | owner confirms this is acceptable |
| Custom KPI Line | **not part of this release**; nothing for it is in the working tree | none while it stays excluded |
| Vercel Preview | prohibited while `frontend/vercel.json` rewrites `/api` to the production Render API (section 17) | none; a staging backend would be needed first |
| Redemption module | Phases 1-4 and Phase 5 packages 1-7 (including the request/execution API and screens) are committed behind `REDEMPTIONS_ENABLED` (off); not deployed, not activated | activation date and audience; see section 9 |

## 8. What this runbook does not cover
Render/Vercel/GitHub configuration (service start commands, auto-deploy and Git-connection settings are **TO CONFIRM** by the account holder; section 17 states the approved position), DNS/TLS, monitoring and alerting setup, and the restore procedure of the hosting
provider. Obtain those facts from the account holder and add them here.

## 9. Redemption module, Phase 5 (committed on `integration/friend-approved-release`; not deployed)
Everything in this section is **[BUILT]** (committed and tested) unless marked otherwise, and has been exercised only
on throwaway test databases. **Not done:** no deployment, no production or staging migration, no backfill, no flag
activation, and no backup or restore rehearsal. Committed code is not deployed code.

### 9.1 What Phase 5 provides (packages 1-9)
- Packages 1-2: a portfolio-update **obligation** per client (kind `REDEMPTION_UPDATE`, or `CORRECTION`) holding one
  **item** per verified redemption execution (`PENDING`, `COVERED`, `VOIDED`); RM declarations per review revision with
  evidence; Admin approval of the review.
- Package 3: in-app notification to the responsible RM, reminders and escalations, the "Unable to Assess" state, the
  Action Center card and the API for them.
- Package 4: the **outflow ledger** (derived from VERIFIED executions) and **Net Flow** in the Flow Report.
- Package 7: the operational API (`/api/v1/redemptions/...`) and the Redemptions screens: create, list and view
  requests; approve, return, reject, resubmit, cancel and close; record executions; verify, reject and void them. Operations
  handlers act; the request's initiating RM and frozen RM see their own; holders of `clients.view_all_clients` (Admin,
  Boss, MIS) have read-only access. All of it answers 404 while `REDEMPTIONS_ENABLED` is off.
- Package 8: the RM declares redemption items in the existing portfolio-review form (with an evidence reference for each),
  and has screens for portfolio updates (`/portfolio-updates`: list, detail, Unable to Assess, Resume) and an Action Center
  card. A declaration never covers an item: only an Admin's approval of a round submitted after the redemption does.
- Package 9: lifecycle notifications and realtime signals (section 10). Realtime is built and tested but its production
  topology is **not confirmed** and it must not be relied on until it is.
- Regression evidence: `apps/redemptions/tests/test_lifecycle_regression.py` replays the whole lifecycle (verification,
  one obligation and item, return/revise/resubmit, fresh declaration, voids, reassignment, Unable to Assess, reminders,
  outflow as-of history, Net Flow, PortfolioValue).

### 9.2 Obligation and correction lifecycle
- A VERIFIED execution of a category in `REDEMPTION_PORTFOLIO_UPDATE_CATEGORIES` (default `LUMPSUM_MF`, `PMS`, `AIF`,
  `BONDS`; a code setting) opens one obligation per client (further executions join it) and notifies the responsible RM.
  Other categories count as outflow only.
- An item is covered only by an **APPROVED** review whose latest submitted revision declares that item and was submitted
  after the item's `basis_at`. A returned and re-submitted review without a fresh declaration covers nothing.
- A redemption never changes `PortfolioValue`/AUM. Values change only through an RM-proposed, Admin-approved review.
- Voiding an execution before coverage voids its pending item (the obligation resolves when nothing is pending). Voiding
  after coverage leaves the approved review, its values and the covered item untouched and opens a `CORRECTION`
  obligation.
- Reassigning the client moves *responsibility* to the new RM; the frozen RM on the item and request is not changed.
- Unable to Assess keeps the obligation active (status `UNABLE`) until the chosen follow-up date; the RM may reassess or
  resume. It is never a review.

### 9.3 Reminder task and schedule
- Celery task `redemptions.portfolio_update_reminders`, Beat entry `portfolio-update-reminders`, `crontab(minute=10)`
  (hourly, expires after 3300 s). It is idempotent per obligation and stage; stages are `fu:<date>`, `rm:<n>:<date>`,
  `esc:<n>:<date>`; a missed stage is recorded as `pu.stage_skipped` and only the highest due stage is sent.
- Business days follow the company calendar (Sunday off; Saturdays working only on the 1st and 3rd). In-app only, no e-mail.
- **[VERIFY]** after deploying, confirm the Beat process loaded the new entry.

### 9.4 Monitoring
- The command-centre heartbeat tracks the job `redemptions.portfolio_update_reminders` (twelve scheduled jobs in total now; section 15). **[VERIFY]**
  it is fresh after the first hourly run.
- A stage with no eligible recipient records a `pu.no_recipient` event instead of a notification, and the Action Center
  card counts it (`no_recipient`). Review it regularly; the usual cause is no designated Operations Manager and no
  reporting manager, or a recipient who cannot open the obligation. Nothing is sent to anyone else silently.

### 9.5 Settings (names and purpose; values are the owner's)
| Name | Purpose | Code default |
|---|---|---|
| `REDEMPTIONS_ENABLED` | module switch; off hides the module and leaves the Flow Report payload unchanged | off |
| `ACTION_CENTER_ENABLED` | Action Center switch (also needed to see the portfolio-update card) | off |
| `REDEMPTION_PORTFOLIO_REMINDER_DAYS` | business days before the first RM reminder after a follow-up date | 3 |
| `REDEMPTION_PORTFOLIO_ESCALATION_DAYS` | business days before the first escalation | 7 |
| `REDEMPTION_PORTFOLIO_ESCALATION_REPEAT_DAYS` | business days between repeated escalations | 7 |
| `REDEMPTION_PORTFOLIO_OPS_MANAGER_EMAIL` | designated Operations Manager (active employee e-mail); empty falls back to the reporting manager | empty |
| `REDEMPTION_PORTFOLIO_UNABLE_MAX_DAYS` | furthest Unable to Assess follow-up, calendar days | 30 |
| `REDEMPTION_PORTFOLIO_ESCALATION_RESOLVER` | dotted path of the escalation-recipient function | built-in resolver |
| `OUTFLOW_RECORDING_START` | first date outflows are recorded; a code-level override, not read from the environment | 6 Nov 2026 |

**[OWNER]** The production values, above all the Operations Manager e-mail.

### 9.6 Outflow and Net Flow semantics
- Outflow = VERIFIED executions only, by `execution_date` (IST). A period ending before 6 Nov 2026 is `NOT_RECORDED`,
  one straddling it is `PARTIAL` (only recorded days counted, nothing invented), later periods are `RECORDED`.
- "As of" history uses the verification and void times, so a later void does not rewrite an earlier as-of view.
- Net Flow = eligible investment inflows minus outflow of the same categories; its status follows the outflow coverage.
- While `REDEMPTIONS_ENABLED` is off the payload keeps its previous constants.

### 9.7 Migration dependencies and order
- `redemptions` 0001-0004 (0004 adds the obligation tables and triggers; depends on `clients` 0007, `crm` 0005, `org` 0006).
- `notifications` 0007 (adds the `PORTFOLIO_UPDATE` kind; follows 0006) and 0008 (adds the `REDEMPTION` kind; choices only,
  no table change). Django orders these by dependency, so one
  `migrate` suffices. Run `cfs_precheck` first and confirm no baseline gap. **[VERIFY]** on a restored copy before production.
- No backfill is needed: obligations arise only from future verified executions.

### 9.8 Safe activation sequence **[OWNER]**
1. Deploy with both flags off; run `cfs_precheck`, `migrate`, `check`, `cfs_precheck`; start web, the Celery worker, then the single Beat.
2. **[VERIFY]** the heartbeat shows the new job; the Flow Report shows the unchanged inflow figures.
3. Set the Operations Manager e-mail and confirm that person is an active employee.
4. Turn on `ACTION_CENTER_ENABLED`, then `REDEMPTIONS_ENABLED`, one at a time, each with owner approval and a smoke test.
5. Turning a flag off again reverses the behaviour without a deploy; data already recorded stays.

### 9.9 Known limitations
- The redemption *request/execution* API and screens are implemented (Package 7) but, like the rest of the module, are
  switched off (`REDEMPTIONS_ENABLED` off) and not deployed. Until the owner approves deployment and activation, users
  cannot create or record redemptions and no real obligation arises.
- By design nothing deducts from `PortfolioValue`/AUM, and no approved review is ever rewritten.

### 9.10 Backup, restore and rollback prerequisites
- Take and restore-test a backup first (section 1 gate 3 and section 3 step 2). Rollback after the Phase 5 migrations follows section 4:
  forward fix, or restore to a new database; do not reverse the migrations on production (the new tables hold history).
- **[OWNER]** Obtain from the account holder: Render service and database names and backup settings, the Vercel project and
  API host in `frontend/vercel.json`, and the production values of the settings above.

## 10. Redemption notifications and realtime (Package 9; built and tested, not deployed, not activated)
Everything here is **[BUILT]** unless marked. Nothing has been deployed or switched on, and realtime delivery is **blocked on
the topology questions in 10.5**.

### 10.1 Persisted in-app notifications (always the fallback)
New notification kind `REDEMPTION` (in-app only; no e-mail) plus the existing `PORTFOLIO_UPDATE`. All are off while
`REDEMPTIONS_ENABLED` is off. The acting user is never notified of their own action, recipients are de-duplicated, only
active users are notified, and each notification is written in the same transaction as the change (a rolled-back change leaves
none) with a unique key per event and person (a retry or a second worker cannot duplicate it).
| Event | Who is notified |
|---|---|
| Request submitted | the eligible Operations handlers; the frozen RM when Operations raised it |
| Request resubmitted | the handlers |
| Request approved | the initiator, the frozen RM, the handlers (an execution can be recorded) |
| Request returned / rejected | the initiator, the frozen RM |
| Request cancelled / closed | the initiator, the frozen RM, the handlers |
| Execution recorded | the handlers (to verify) |
| Execution verified | the recorder, the initiator, the frozen RM - but not the responsible RM, who gets the package-3 portfolio-update notice |
| Execution rejected | the recorder, the initiator, the frozen RM |
| Execution voided | the recorder, the verifier, the initiator, the frozen RM |
| Portfolio update: item covered or not covered; resolved; closed (voided before coverage) | the responsible RM |
| Portfolio update: unable to assess; resumed | the RM's reporting manager (only if they may open it) |
| Client reassigned | the previous RM ("no longer yours"); the new RM already gets the package-3 notice |
| Declaration / withdrawal | nobody (realtime signal only) |
Opening, adding an item, opening a correction, reminders and escalations remain the package-3 notifications and are not
duplicated. Texts are short and contain no reason, evidence reference, exception detail or user id.

### 10.2 Realtime signals (ids only)
Published through the existing `apps.realtime` publisher to the existing per-user groups, **after the commit**
(`transaction.on_commit`), so a rolled-back change sends nothing. Two event families: `redemption.changed`
(`{"request": id, "execution": id or null}`) and `portfolio_update.changed` (`{"obligation": id}`). Never published: names,
amounts, client data, reasons, evidence, event details. The server chooses every recipient (the people above plus the current
handlers for requests and executions; the responsible RM, their reporting manager and a previous RM for portfolio updates);
clients cannot choose groups. A failed publication is logged as a warning (`apps.redemptions.lifecycle`) and never undoes the
committed change. The screens refetch over REST on a signal, so a signal is never a substitute for a permission check.

### 10.3 Frontend behaviour and fallback
One socket per session (the existing `RealtimeProvider`). Signals invalidate the redemption, portfolio-update, Action Center
card, Client Context / Flow Report and bell queries; bursts are coalesced; after a lost connection comes back everything is
refreshed once (events sent while down are lost). With no socket the screens work as before and the bell keeps polling every
60 s. The socket reconnects with capped backoff and stops after 10 failures.

### 10.4 Requirements to run realtime (all **[OWNER]**/**[VERIFY]**)
- The backend must run as **ASGI** (for example `daphne -b 0.0.0.0 -p $PORT config.asgi:application`). The repository's
  production requirements list `gunicorn` (a WSGI server) and the README describes gunicorn behind Nginx, which does not
  serve WebSockets. How Render starts the service is not in the repository (**TO CONFIRM**).
- `CHANNEL_REDIS_URL` must point at the **same Redis for the web service and the Celery worker**, because the reminder job
  publishes from the worker. Exactly one Beat process.
- `DJANGO_ALLOWED_HOSTS` must include the host the browser's page is served from, because the socket's origin check uses it.
- `VITE_REALTIME_URL` (a build variable, for example `wss://<api host>/ws/events/`) must be set when the page host does not
  forward `/ws/`.

### 10.5 Production topology: blocked until confirmed
- `frontend/vercel.json` rewrites only `/api/*` to the Render host and serves `index.html` for every other path; Vercel
  rewrites do not proxy WebSocket upgrades. The socket therefore cannot use the page's own host there.
- Session cookies are host-only (`SameSite=Lax`, no `SESSION_COOKIE_DOMAIN`). Because the browser reaches the API through
  the Vercel host, the session cookie belongs to the Vercel host and is **not sent** to a different Render host, so a socket
  pointed directly at Render would be refused (unauthenticated). CORS does not change this.
- Minimum safe changes, to be chosen and approved by the owner: (a) a same-site custom domain, for example the app on
  `app.<domain>` and the API on `api.<domain>`, with the session cookie scoped to the parent domain over HTTPS and the
  login done against the API host; or (b) a separately reviewed short-lived, single-use WebSocket ticket design. Do not pass
  long-lived credentials in the URL and do not relax the origin check.
- Until then: leave realtime unconfirmed. Everything still works through REST and the bell's polling.

## 11. Migrations required by this release, and their order
Source: `NEW_MIGRATIONS` in `backend/apps/core/management/commands/cfs_precheck.py` and the migrations directories, read on
the release branch. `cfs_precheck` before `migrate` prints each as `applied` or `pending`; **which of them production has
already applied is TO CONFIRM from that output** (nothing in the repository says). A single `python manage.py migrate` applies
every pending one; Django orders them by dependency, so the list is a check, not a sequence to run by hand. The integration
release itself (Insurance, the three roles, the insurance notification kinds and Daily Progress) is:

| Order | Migration | Depends on (verified in the files) |
|---|---|---|
| 1 | `insurance` 0001_initial | `org` 0005_seed_digital_marketing_department, the user model |
| 2 | `insurance` 0002_seed_other_options, 0003_integrity_triggers | the previous `insurance` migration |
| 3 | `insurance` 0004_add_insurance_contact, 0005_insurancefollowup, 0006_insurancesecurityapproval | the previous `insurance` migration (0004 also the user model) |
| 4 | `insurance` 0007_insuranceclient_insuranceclientevent_and_more | 0006, `org` 0006_employee_date_of_leaving |
| 5 | `insurance` 0008_client_policy_guards, 0009_business_receipt_and_type_details, 0010_seed_life_motor_fire_types, 0011_client_event_append_only_guard | the previous `insurance` migration |
| 6 | `insurance` 0012_renewal_cases | 0011, `org` 0006, `tasks` 0016_history_append_only |
| 7 | `insurance` 0013_insurance_client_call | 0012 |
| 8 | `accounts` 0023_insurance_and_loan_roles | `accounts` 0022, `insurance` 0013, `tasks` 0014_view_own_tasks_permission, `recurring` 0006_view_own_responsibilities_permission |
| 9 | `notifications` 0010_insurance_renewal_kinds | `notifications` 0009_leave_requests |
| 10 | `performance` 0019_daily_progress | `performance` 0018_target_override_end_request_guards, `org` 0006 |
| 11 | `accounts` 0024_role_grant_requests | `accounts` 0023 (one new table, `accounts_rolegrantrequest`; reversing it deletes the role-grant request history, the audit rows stay) |

In the migration files read (insurance 0001, 0004, 0007, 0012, 0013) the Insurance migrations declare dependencies only on
`org`, `tasks` and the user model, not on `crm` or `clients`. `accounts` 0023 is the one that ties the roles to the Insurance
tables and to the task / responsibility permissions.

The same `NEW_MIGRATIONS` list also contains every earlier migration of this release train that production may lack. By app,
in the file's own order: accounts 0014-0022; leads 0005-0006; tasks 0015-0016; performance 0007-0018; calendars 0003; clients
0001-0008; crm 0001-0005; incentives 0001-0003; verification 0001-0003; org 0006; redemptions 0001-0004; notifications
0007-0009; leave 0001-0007; portfolio_changes 0001-0011; portfolio_holdings 0001-0010; portfolio_review_kra 0001-0003. Use
the `cfs_precheck` output, not this paragraph, as the authority for what is actually pending. `performance` 0013 and
`crm` 0003 / `clients` 0004 carry the data checks described in section 2. Reversal is never an option once data exists
(section 4.2).

## 12. Priority SLA configuration (separate, approved steps after migration)
Policy (calendar time, per the docstring of `backend/apps/sla/management/commands/configure_priority_sla.py`): **Critical
(stored as URGENT) 2 hours, High 4 hours, Medium 8 hours, Low 24 hours** (rule codes `PRIORITY_CRITICAL_2H`,
`PRIORITY_HIGH_4H`, `PRIORITY_MEDIUM_8H`, `PRIORITY_LOW_24H`). Production currently holds the older 8/24/48/72-hour
mappings (`PRIORITY_URGENT_8H`, `PRIORITY_HIGH_24H`, `PRIORITY_MEDIUM_48H`, `PRIORITY_LOW_72H`).

Sequence, each step by the person with access, only after `migrate` and the second `cfs_precheck`:
1. `python manage.py configure_priority_sla --dry-run` - reports what it would create or replace and persists nothing.
2. **Owner review** of the dry-run output.
3. A **separately approved** `python manage.py configure_priority_sla --force`. **`--force` is REQUIRED**: without it an
   existing mapping is kept ("kept existing ... use --force to replace it") and the new durations never take effect.
   `--force` replaces only the four priority **mappings**; it never changes or deletes a rule (the old rules stay), and it
   never touches existing task clocks - clocks already running keep their rule snapshot; only tasks raised afterwards use the
   new mapping. The command is idempotent and runs as the system identity `scheduler@cfs.system` (it stops with an error if
   that user does not exist).
4. `python manage.py cfs_precheck --require-sla` - the strict check that the four mappings are in place. It is run only
   after step 3.

## 13. Roles: Insurance, Insurance Manager, Loan
Created by `accounts` 0023 (additive; no existing role, grant or membership is touched). All three groups start with **no
members**. Grants (from `backend/apps/accounts/roles.py` and the migration):
| Role | Grants |
|---|---|
| Insurance | `insurance.access_prospects`, `tasks.view_own_tasks`, `recurring.view_own_responsibilities`, `tasks.create_task`, `tasks.assign` |
| Insurance Manager | `insurance.manage_renewals` only (renewal management; effective only together with the Insurance role; never widens the Insurance scope) |
| Loan | `tasks.view_own_tasks`, `recurring.view_own_responsibilities`, `tasks.create_task`, `tasks.assign` (nothing else) |
- **Insurance has NO feature flag.** Its endpoints are live as soon as the code is deployed and are gated only by the role
  and by object-level scope: a user also needs an active login, an active linked employee, and sees only the Insurance
  records **assigned** to them. Admin and Boss do not imply any of the three roles.
- An authorized Admin (permission `accounts.manage_users`) assigns the roles on the Users screen, and never to themselves
  (own-role changes are refused).
- **Insurance Manager is granted only through the in-app maker-checker workflow** (Users screen, tab "Insurance Manager access
  requests"; `accounts` 0024). One Admin requests it for an eligible user (active login, active employee, already holding the
  Insurance role, not Admin or Boss) with a business reason; a **different** Admin approves or rejects (rejection needs a reason);
  an authorized Admin other than the target then executes the grant. The target cannot decide or execute; submitting and
  approving grant nothing; only execution adds the one role. Directly adding Insurance Manager through the user form or API is
  refused. Removing the role stays a single-Admin action. There is no expiry state: a request stays pending until decided. Record
  the request number in the release record.
- Nobody is assigned a role by the release itself. Record who was assigned which role, and by whom, in the release record.

## 14. Daily KRA Progress (live on deploy; no flag)
Owner decisions, stated as the procedure:
- Working-day weight 1; an approved half-day 0.5; an approved full-day leave, weekend or holiday 0; a pending or rejected
  leave request does not reduce the day. **The Leave module's records are the source of truth** (approved days).
- The closing time is read from the **COMPANY calendar `work_end`** (seeded 18:30 IST; Admin can edit it). It is not hard-coded
  in the job.
- Celery Beat job `performance.daily_progress_day_close` polls **every 15 minutes** and closes each working day once the
  closing time has passed, with a **7-day catch-up** for days it missed.
- **First deploy backfills revision 1 for the last 7 working days, using current data** (not data as it stood then); the first
  Beat runs write them. **[VERIFY]** the count after the first run.
- A closed snapshot is append-only (database trigger: no update, no delete). Late verified activity or retroactive leave does
  **not** rewrite it: the live view flags `closed_snapshot.differs`. A change requires an **explicit, audited correction by a
  named, authorized human** with a reason, using
  `python manage.py capture_daily_progress --date YYYY-MM-DD --correct --employee <id> --reason "<why>" --operator <email>`,
  which appends the next revision. `--operator` is required and must be an active user holding
  `performance.manage_performance` or `performance.finalize_performance` (HR and Boss under the current role grants; the
  system user is refused). The audit row records that person, the reason and both revisions. Corrections are refused for a
  **finalized month**. A manual close of a missed date is
  `python manage.py capture_daily_progress --date YYYY-MM-DD`.
- The close is isolated per employee: one failure is logged and counted. **The job heartbeat / Command Center shows partial
  close failures**; check it daily during the first week.

## 15. Celery Beat schedule (verified against `CELERY_BEAT_SCHEDULE`, `backend/config/settings/base.py`)
Timezone `Asia/Kolkata`. There are **12 entries** (the earlier "six" was stale). Run **exactly one Beat process**. Start order:
web, worker, one Beat.
| Beat entry | Task name | Schedule | Notes |
|---|---|---|---|
| `generate-recurring-tasks` | `recurring.generate_recurring_tasks` | every 60 s | expires 55 s |
| `evaluate-sla-clocks` | `sla.evaluate_sla_clocks` | every 60 s | expires 55 s |
| `notify-lead-followups-due` | `leads.notify_due_followups` | every 60 s | expires 55 s |
| `portfolio-update-reminders` | `redemptions.portfolio_update_reminders` | `crontab(minute=10)`, hourly at :10 | expires 3300 s |
| `leave-consume-ended-days` | `leave.consume_ended_days` | `crontab(minute=5)`, hourly at :05 | expires 3300 s; no-op while `LEAVE_REQUESTS_ENABLED` is off |
| `daily-progress-day-close` | `performance.daily_progress_day_close` | `crontab(minute="*/15")`, every 15 min | expires 800 s; closing time from the company calendar |
| `leave-pending-reminders` | `leave.pending_reminders` | `crontab(minute="*/15")`, every 15 min | expires 800 s; sends once per IST day from 10:00 IST; no-op while the Leave flag is off |
| `leave-escalation-sweep` | `leave.escalation_sweep` | `crontab(minute=20)`, hourly at :20 | expires 3300 s; no-op while the Leave flag is off |
| `kra-daily-calculation` | `performance.daily_kra_calculation` | `crontab(minute=0, hour=1)`, daily 01:00 | |
| `kra-month-close` | `performance.kra_month_close` | `crontab(minute=0, hour=2, day_of_month=1)`, 02:00 on the 1st | |
| `portfolio-review-quarter-job` | `portfolio_review_kra.quarter_job` | `crontab(minute=30, hour=0)`, daily 00:30 | no-op while `PORTFOLIO_REVIEW_TRACKER_ENABLED` is off |
| `insurance-renewal-schedule` | `insurance.run_renewal_schedule` | every 300 s (5 min) | expires 290 s; renewal cases at 30 days, reminders 60/30/15/7/1/0 days before expiry, overdue flags |

All twelve have a heartbeat name in `apps/command_center/heartbeat.py` (the task name). The stale-after margins used by the
Command Center are derived from these schedules in that file.

## 16. Portfolio feature flags: activation order
`PORTFOLIO_BASELINE_ENABLED`, `PORTFOLIO_CHANGES_ENABLED` and `PORTFOLIO_REVIEW_TRACKER_ENABLED` all default to OFF and fail
closed (only a real true switches one on; this release changes no default). They **stay OFF at release** and are activated
**one at a time, each only after separate owner approval, with the checks of section 5 and the heartbeat between steps**.
Dependency order, from `backend/config/settings/base.py` and `apps/portfolio_changes/flags.py`:
1. `PORTFOLIO_BASELINE_ENABLED` first: baseline management (Product Master, baseline snapshots, verification).
2. `PORTFOLIO_CHANGES_ENABLED` second, only after the baseline flag: RM proposals, Admin decisions and Operations
   instructions need **both** flags (`switching_enabled`); changes ON with the baseline OFF is an unsupported combination
   (switching stays closed and `cfs_precheck` reports it).
3. `PORTFOLIO_REVIEW_TRACKER_ENABLED`: in the code read it does not depend on the other two (report only; it gates its read
   API, screens and `portfolio_review_kra.quarter_job`). Whether the owner wants it only after the first two is a decision
   (**TO CONFIRM**); it is listed last here.
Turning a flag off again reverses the behaviour without a deploy; data already recorded stays. All Portfolio migrations are
required whether the flags are on or off (section 11).

## 17. Frontend hosting and deployment position
- Render **Auto-Deploy stays OFF**. The Vercel **Git connection stays removed**. **Railway is excluded** from the workflow.
  (Each is the approved position; the current setting on the provider is **TO CONFIRM** by the account holder.)
- **NEVER create a Vercel Preview deployment while `frontend/vercel.json` rewrites `/api/(.*)` to the production Render API
  (`https://cfs-automation.onrender.com/api/$1`).** A preview would point at **production data**.
- The approved procedure is therefore a **MANUAL PRODUCTION deployment only**, from the release tag, until a staging backend
  exists. No environment-specific rewrite has been designed; do not invent one.

## 18. Known limitations of this release
- **Browser E2E covers only 7 Playwright tests: one login test (Admin creates an Employee) and the Redemption journeys A, B, C,
  D, E and G.** There is **no** browser E2E for Insurance, the Loan role, the Insurance Manager grant workflow, Daily KRA Progress,
  Leave, the Portfolio Product Master or the Responsibilities department filter; section 5.2 is the manual substitute. The
  last local E2E run (20 Nov 2026, 7 passed) used a database at `accounts` 0023, before 0024 existed; CI's e2e job migrates a
  fresh database.
- Frontend suite reliability: on the 4-core, 8 GB development machine full one-worker Vitest runs produced a different set of
  `Test timed out` failures each time (10, then 6 tests), all passing when rerun alone; one deterministic case (Product Master
  duplicate code) was fixed in the test. A single clean full run has **not yet** been recorded: use CI as the evidence.
- The Daily KRA and Insurance TypeScript types are hand-written (not generated from the OpenAPI schema).
- The Daily KRA team endpoint is unpaginated.
- The realtime / WebSocket topology is unconfirmed (section 10.5); REST and bell polling are the working path.
- The Insurance Manager role-grant workflow has no automated browser (E2E) test; smoke-test it once after deployment (section 5.2).
- Items marked **TO CONFIRM** elsewhere (Render and Vercel settings, backups and restore, start commands, tag name, the
  migrations production already holds) remain open until the account holder supplies them.
- `cfs_precheck --require-sla`, the Daily Progress 7-day catch-up and the first-deploy backfill are implemented in this
  release (`cfs_precheck.py`, `daily_close_schedule.py`); **[VERIFY]** the first-deploy backfill count after the first Beat run.
