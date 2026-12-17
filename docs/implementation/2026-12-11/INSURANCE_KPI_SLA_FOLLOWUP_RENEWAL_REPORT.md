# CFS-Automation: Insurance KPI/KRA, Lead SLA, Follow-up, Renewal and Responsibility Mapping (11 Dec 2026)

Source of truth: `cfsss-029.zip`. Work was done on a copy; nothing was committed, pushed or deployed; no `.env`, Neon or production database was touched.

## 1. Modified files
Backend: `insurance/api/serializers.py`, `insurance/api/views.py`, `insurance/client_policy_services.py`, `insurance/followup_overview.py`, `insurance/kpi_metrics.py`, `sourcing/models.py`, `sourcing/sla_services.py`, `sourcing/workflow_services.py`, `sourcing/rm_flow.py`, `sourcing/api/{lead_serializers,lead_views,urls}.py`.
Frontend: `insurance/InsuranceFollowUpsPage.tsx`, `leadHub/{AdminLeadReportsPage,LeadWorkspacePage,OverdueReasonForm,SlaClockChip}.tsx`, `leadHub/leadHubApi.ts`.
Docs: `docs/implementation/2026-12-05/INSURANCE_KPI_MATRIX.md`.
Existing tests changed (documented, none weakened or skipped): `insurance/tests/client_policy/{conftest,test_kpi_matrix,test_renewal_date,test_insurance_policies,test_insurance_module_corrections,test_insurance_types_and_rm_onboarding}.py`, `insurance/tests/{cov_a_support,test_assigned_scope,test_cov_a_policy_services,test_cov_b_renewal_cases}.py`, `frontend/.../InsuranceFollowUps.test.tsx`.
 - `test_kpi_matrix.py`: the Insurance carry-forward test was replaced by the new quarterly-cumulative tests (the old rule is what was changed on purpose); a new test proves other roles keep the old rule.
 - Policy-creation payloads in the other files gained `renewal_date` (it is now mandatory for a NEW recurring policy entered by hand). Renew payloads were left unchanged. Three tests that prove the legacy "no renewal date" behaviour now create the legacy record with `legacy_no_renewal_date=True` in the shared fixture.

## 2. New files
`sourcing/migrations/0011_sla_stop_and_overdue_review.py`; `sourcing/management/commands/set_insurance_common_targets.py` (+ package inits); tests `sourcing/tests/{test_sla_stop_and_overdue_review,test_insurance_i04,test_insurance_lead_followup_link}.py`, `insurance/tests/client_policy/test_renewal_schedule_anchor.py`, `recurring/tests/test_multi_owner_independence.py`, `frontend/.../leadHub/overdueReview.test.tsx`, this report.

## 3. Migration 0011 (additive, reversible)
Adds `stopped_at / stop_reason / stopped_by` to `LeadStageSla`; new event kinds `SLA_STOPPED`, `OVERDUE_REVIEW`; new tables `sourcing_sla_review` (one per overdue reason) and `sourcing_sla_review_log` (append-only trigger). Replaces the `sourcing_sla_guard` trigger function so a clock can be stopped once, a stopped clock cannot be completed or un-stopped, and the overdue fact still cannot be erased; the reverse restores the migration-0006 function. Backfills one PENDING_REVIEW row for every existing overdue reason. No deletions. It does NOT change any target (see 4).

## 4. I04 and I15-I18
- **I04** (rewritten, Insurance only): eligible = Insurance CFS Leads assigned to the employee in the month (`SourcingAssignment`, PROCESSING), any source. Clock starts at the assignment, not lead creation. Stops at the first CALL / WHATSAPP / EMAIL log (`SourcingContact`, or `InsuranceContact` on the linked prospect); a status change is not a contact. Working hours via `calendars.working_seconds_between`. Late-uncontacted stays in the denominator; window still open = pending (not counted); Not Interested before the window elapsed = excluded; no eligible lead = **N/A (engine rescales the KPI weight)**. Finding: the old I04 read `InsuranceContact`, which the lead hub never writes, so it could not see CFS Lead calls.
- **I15-I18** (Insurance only, `in_quarter=True`): calendar quarter containing the month, cumulative to the cutoff, no monthly reset, achievement retained, fresh next quarter, capped at 100% for credit; evidence shows `actual_amount` and `actual_pct_uncapped`. Reversed/unverified credits never count. Default behaviour for Decision Maker, HR, Loan and Operations is unchanged (proved by a test).
- **Targets**: `CommonTarget` is shared by those other roles, so it was NOT changed silently. The repo still holds ₹30,000 / ₹30,000 / 1 case ₹20 L / ₹3,00,000. Apply your final ₹10,000 / ₹10,000 / 1 case ₹20 L / ₹1,00,000 with `python manage.py set_insurance_common_targets --admin <email> --effective 2027-01-01 --apply` (dry run without `--apply`; Admin-only audited `set_target`; new version; finalized quarters protected). An earlier effective quarter is your call.

## 5. Renewals
Audit: `renewal_dates.py` already anchors every cycle on the original day (31 Jan -> 28 Feb -> 31 Mar -> 30 Apr -> 31 May; leap years; 15th anchors never drift; SINGLE has no cycle), renewing rolls from the schedule not the payment date, and each cycle is its own term/case. New tests prove the sequences. Added: a NEW monthly/quarterly/half-yearly/annual policy entered through the policy form must carry `renewal_date` (single premium exempt). Legacy records and policies converted from prospects/business records are never given a guessed date. NOT changed/verified: how a frequency change affects already-generated future cases was audited by reading only; no new test.

## 6. Follow-up sync
Linked view, no duplicate record: Insurance Follow-ups now has a source **CFS Lead** that reads `SourcingFollowUp` of Insurance leads assigned to the viewer, shows pending/overdue/done/cancelled, carries the lead reference and links to the lead workspace. Completing/rescheduling/cancelling in the lead workspace shows at once in the Insurance view and vice versa (the one record is acted on in the lead workspace; Insurance-side action buttons for these rows are intentionally off). Authorization: Insurance access + assigned employee only. Limitation: Insurance-native follow-ups (`InsuranceFollowUp`) are a separate table and are not shown inside the lead workspace.

## 7. Not Interested stops the SLA
`mark_not_interested` (and the RM-first parent close) now call `stop_open_clocks`: running clocks get `stopped_at/stop_reason/stopped_by`, `flag_overdue` ignores them, state `STOPPED`; an overdue fact that already exists is kept (`STOPPED_OVERDUE`). Reason was already mandatory in the backend (re-tested: blank/whitespace refused, nothing changes). Lead, history, follow-up cancellation and audit preserved; not a conversion, no credit.

## 8. Overdue reason and Admin review
Submitting a reason creates exactly one `SlaOverdueReview` (PENDING_REVIEW) and an append-only log. Admin Accept / Reject / Request clarification (comment required for the last two), employee response returns the case to Pending Review; Accepted is final. Reviews never touch deadline, overdue event or completion time (tested). Endpoints: `lead-management/sla/<id>/case|review|respond/`; the existing Admin "Overdue stages" tab was extended (status, original deadline, reviewer panel, trail); the employee sees the response form in the lead workspace.

## 9. KRA target editing (Phase 7) - audit result
The workflow already exists: draft plan line -> target edit -> audit (`line_updated` old/new), versioning/clone, target history, validation by KPI fit (`test_kra_target_governance.py`, `test_kra_percent_targets.py`). Gap NOT implemented: `target_basis` supports only PER_MONTH / PER_WORKING_DAY, so a **quarterly non-RM line target cannot be edited in the KPI line**; quarterly common targets live in `CommonTarget`. A design decision is needed (add PER_QUARTER, or keep them in CommonTarget).

## 10. Responsibility mapping and multi-owner (Phase 8) - audit result
One responsibility has exactly one open owner (DB constraint `recurring_one_open_owner`); the same duty for several employees is one responsibility per employee, each with its own schedule/task. New test proves two employees get independent tasks, a second generation run creates no duplicates, one cannot complete the other's, and the other stays open. Existing suites cover verification policy, owner changes, department moves and inactive owners. Not re-audited line by line: HR exceptions and period attribution beyond those suites.

## 11. Other matrices unchanged
The shared `_percent_of_target` default and `role_kpi_metrics.py` (DM/HR/Loan/Ops) are untouched; a test pins the old behaviour. RM monthly targets/attribution, Ops/Loan formulas, finalized scorecards, financial history and attachments were not edited; full sourcing/performance/crm/recurring suites showed no failure.

## 12. Tests run (this sandbox)
Backend (Postgres 16, pytest, shimmed time_machine): run 1 over insurance+sourcing+performance+crm+recurring: 3025 passed, 33 failed, 49 errors, all in insurance and all caused by the new mandatory renewal date in existing test payloads; fixed as described; run 2 over insurance + new sourcing/recurring tests: 1106 passed, 1 failed (my multi-owner test used the wrong ownership model), corrected and re-run: 1 passed. `manage.py check`: clean. `makemigrations --check --dry-run`: no changes. Frontend (Bun+jsdom shim, NOT official Vitest): `tsc --noEmit` clean; new `overdueReview.test.tsx` 4/4, `InsuranceFollowUps.test.tsx` 10/10, `leadHub.test.tsx` 9/9; broader shim run over leadHub, sourcing, overdue, insurance, kraconfig and rmWorkspace (37 files): 445 passed, 28 failed. All 28 fail identically on the UNMODIFIED source (businessLeads 2, RmWorkspace 1, WorkspaceV3 16, overdue realtimeRefresh 9: shim limitations), so none is a regression. Official `npm test` / `npm run build` could not run (missing rollup native module, installs disabled). Windows Application Control: not applicable here (Linux sandbox); not tested on Windows.

## 13. Unresolved approvals / blockers
1. Seven parent KRA weights: the repo has 3.00/1.50/1.50/1.00/1.00/1.00/1.00 (migration 0016 refuses anything else); your list (3.20/1.60/1.60/1.05/1.25/0.80/0.50) is NOT activated. Create it as a Draft in KRA Config for approval.
2. I17 assessment months (guide: Feb/May/Aug/Nov with carry-forward vs repo doc: quarter-end months): not implemented as a special rule.
3. Shared `CommonTarget` impact and effective quarter of the new targets.
4. PER_QUARTER line basis for non-RM draft targets (item 9).
5. No explicit invalid/test flag on leads; native Insurance prospects without a CFS Lead have no assignment timestamp and are not in I04.
6. Provisional dagger targets in the existing plan remain provisional.

## 14. Local run (Windows PowerShell)
```
cd backend
python manage.py migrate sourcing
python manage.py makemigrations --check --dry-run
python manage.py runserver
# optional, Admin-approved:
python manage.py set_insurance_common_targets --admin you@example.com --effective 2027-01-01
python manage.py set_insurance_common_targets --admin you@example.com --effective 2027-01-01 --apply
```
Apply the patch ZIP over the repo root (same folder structure).
