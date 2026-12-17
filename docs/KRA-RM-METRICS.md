# KRA / RM metrics — rules of record

Implemented 23 Oct 2026 (items A–M of the approved KRA/RM metrics design). This file describes the behaviour of the code. If the code and this file disagree, treat it as a defect.

**What this file is not.** Nothing here activates `RM_KRA` and nothing invents an approval. Policy numbers (targets, weights and bands) stay in KRA configuration and are not set in code.

## 1. Time semantics per metric (item J)

| Metric | Fact | Time used | Window |
|---|---|---|---|
| R01–R04 | VERIFIED business: CFS Lead business verified by Operations / Loan / Insurance (11 Dec 2026), plus direct CRM transactions that belong to no lead | lead: verified evidence date (`event_date` / policy issue date); direct: `transaction_date` | month start ≤ date ≤ month end |
| R05 | Verified closures (client × product category) / counted meetings | closures: `transaction_date`; meetings: `RmActivity.occurred_at` (event) | closures: month start ≤ date ≤ month end; meetings: IST month |
| R06 | Stale open opportunities (snapshot) | `opened_at`; latest linked `RmActivity.logged_at` before the cutoff; lead `LeadCall.logged_at` (server). Not `last_activity_at`, which later activity overwrites (section 10c) | at the cutoff |
| R07 | First verified booking + KYC complete | `transaction_date`, `kyc_completed_on` | month |
| R08 | Outbound calls | `logged_at` (server) | IST month |
| R09 | Daily follow-up of digital leads | `LeadCall.logged_at` (server); assignment `assigned_at` | whole IST working days of the assignment, up to the cutoff |
| R10 | First response within 2 working hours | `assigned_at` and `LeadCall.logged_at` (both server) | assignments made in the month |
| R11 | Meetings (one per client per day) | `occurred_at` (event) | IST month |
| R12 | IAP sessions | `held_on` (event) and `filed_at` (server; filed by the cutoff) | month |
| R13 | Portfolio reviews due vs approved | `review_date`; the client's RM and active status at the cutoff (`ClientAssignment`, `ClientEvent`) | month; attribution at the cutoff |
| R14 | Cross-sell | `transaction_date` | month |
| R15 | Same-day CRM update | event (`occurred_at` / `called_at`) compared with server `logged_at`, on the IST date | event in month |
| R16 | Client data completeness (snapshot) | `onboarded_at`; the client's RM and active status at the cutoff. Field presence: at the cutoff, from the append-only field-presence history (29 Oct 2026) | at the cutoff (clients audited and field presence) |

The services bound every event time: it can never be in the future, it can be at most 24 h back for lead calls, and at most 7 days back for client activities. Server times are never accepted from the client.

**Cutoff.** The cutoff is `min(now, month end)`. A month that is still running is provisional.

## 2. R10 — per-assignment SLA (item B)

Each `LeadAssignment` is judged on its own. The deadline is `assigned_at + 2 working hours` on the company calendar. Working hours skip holidays and the non-working hours of the daily window. Only calls on that assignment count, which means calls logged by its RM; voided duplicate calls are excluded. The judgement uses server time.

| Outcome | Rule | Counted |
|---|---|---|
| ON_TIME | First valid call ≤ deadline | numerator + denominator |
| RELEASED | Assignment ended **before** the deadline with no call before it ended. Only a **reassignment** ends an assignment; converting or closing the lead does not, so a lead converted or closed before its deadline with no logged call is MISSED (deep audit 24 Oct: business decision pending) | neither (not a miss for the previous RM) |
| PENDING | Deadline still in the future at evaluation time | neither; **blocks finalization** (`METRIC_PENDING`) |
| MISSED | Deadline passed with no call by then (including a reassignment after the deadline) | denominator |

- **Ownership.** The month of `assigned_at` owns the result. An assignment at 17:30 on the 30th whose deadline falls in the next month stays in the earlier month. It is PENDING until the deadline passes. HR then returns the month for recalculation, and the outcome is judged. Nothing is lost or counted twice.
- **A→B→A.** Each assignment is a separate case for its own RM.
- **Evaluation time.** Evaluation uses `MetricContext.evaluated_at` (now), so a recalculation after the deadline judges the case. The result is deterministic for a given set of records and time.
- **No metric when nothing can be judged.** If there are no on-time or missed cases, R10 is N/A (`NO_ASSIGNMENTS`).
- **Evidence.** The detail lists the ids for on-time, missed, pending and released.

## 3. R14 — reversals (item H)

- A booking counts for the month only if it is **currently VERIFIED**. A booking reversed later loses its credit on any recalculation of a month that is not yet finalized.
- "Booked before" means any earlier transaction in that client and category that was verified, **including ones reversed later**.
- So a reversed earlier booking never makes a later booking of the same category a cross-sell.
- SUBMITTED and REJECTED transactions are ignored.
- Each client-category pair counts **once** per month, however many bookings of that new category the client made (deep audit 24 Oct fixed a double count).

## 4. R16 — `CLIENT_REQUIRED_FIELDS` (item C)

- **Allowed keys:** `name`, `mobile`, `pan`, `email`, `city`, `client_type`, `potential`, `kyc_status`.
- **Rejected values:**
  - a string (it would be split into characters);
  - anything that is not a list or tuple;
  - an empty list;
  - unknown or non-text names;
  - duplicates.
- **Detection:**
  - `manage.py check` reports `performance.E001`;
  - at run time R16 is N/A `CONFIG_INVALID`, the error is logged, and finalization is blocked (`METRIC_CONFIG_INVALID`).
- An invalid value never produces a silent 0%.

## 5. Targets (items D, F, G)

**Formula.** `effective target = target value × (PER_WORKING_DAY ? eligible working days : 1)`.

The target value comes from one of two places, in order of precedence:
1. the employee's own target for the KPI (`EmployeeTargetOverride`), when one is in effect on the month's last day;
2. otherwise the plan line's `target_value`.

**Eligible working days** are company-calendar working days from `max(month start, date_of_joining)` to `min(month end, date_of_leaving)`.
- While the month is running, only completed days count: the last day is capped at the day before the cutoff's IST date.
- If the count is 0, the line is N/A `NO_ELIGIBLE_WORKING_DAYS`. It is never a division by zero and never a 0% score.
- An employee who left before the month started is not calculated for that month.

**Monthly lines.** `PER_MONTH` lines are **not** pro-rated, as approved. A joiner or leaver on a monthly target is a policy item.

**Stored evidence.** Each KPI's detail stores `target_info`, which holds:
- the source (PLAN or OVERRIDE) and the override id;
- the value and the basis;
- the eligible days and the eligible from/to dates.

**Per-employee overrides (G).**
- The reason is mandatory.
- The value must be ≥ 0, and > 0 for higher-is-better KPIs.
- The KPI must be a measured line (METRIC or MANUAL_ACTUAL) of the employee's plan or department plan family.
- Periods may not overlap.
- A period that covers a FINALIZED month is refused. A month under review keeps its stored figures; it only picks up the new target if HR returns it for recalculation.
- Nobody can set or end their own override.
- Department authority is enforced. HR-department employees can only be overridden by the Boss.
- Rows are never deleted. They can only be ended: `effective_to` moves earlier, recording who ended it and when. A database trigger enforces this, and the action is audited.

**Separation (F).** Daily operational targets, such as the RM Command Center daily counts, are **not** KRA targets and are not read by the KRA engine. A KRA target lives only on the plan line or in an employee override.

## 6. Duplicate lead calls (item I)

- The RM who logged a call can mark it as a duplicate of an earlier call they logged on the same lead.
- A reason of at least 10 characters is required.
- The correction is append-only (`leads_call_correction`, with a trigger). The call stays in the history, shown as a voided duplicate.
- A voided call never counts for R06, R08, R09, R10 or R15, for the next follow-up, or for current-assignment calls.
- **Refused cases:**
  - correcting another person's call;
  - correcting a call that is already voided;
  - correcting a call in a month whose KRA is UNDER_REVIEW or FINALIZED.
- The correction is audited (`lead.call_voided`) and recorded as a lead event.

## 7. History (item E)

- Finalized months are immutable, as before (database triggers from 0010).
- Snapshot metrics (R06, R07, R13, R14, R16) store the ids they counted. R10 stores its case ids. R05 stores its closures (with transaction ids) and meeting keys (section 10b). Since Batch 1 the count-only metrics also store their ids (section 10c), so every RM metric's detail lists the records it counted.
- Target information is stored per KPI.
- The stored snapshot is reused for display, and nothing is re-measured for a finalized month.

## 8. Future month (item K)

The RM dashboard and overview for a month that has not started return `200` with `period_state: "FUTURE"` and no metrics. Before this change they returned a `400` from the calendar. A running month is `CURRENT`; a past month is `CLOSED`. The frontend:
- defaults to the current IST month;
- limits the month picker to the current month;
- shows a friendly message for a future month.

## 9. HR re-score of PROPORTIONAL lines (item L)

An HR re-score uses the same scoring function as the engine (`kra_engine.score_pct`). PROPORTIONAL lines therefore score `achievement × weight`, not a benchmark step.

## 10. Acknowledgement lifecycle (item M)

- Each finalization is a round, where round = `reopen_count`.
- The employee acknowledges the **current** round. Each acknowledgement is an append-only row (`performance_month_acknowledgement`), unique per round, that records the final total and band acknowledged.
- After a reopen and re-finalization, the month shows as **not acknowledged** until the employee acknowledges again. Earlier acknowledgements stay in the history.
- The legacy `employee_acknowledged_at` keeps the first acknowledgement, as the 0010 trigger requires. Before this change, an acknowledgement given only there counts for round 0, or for the current round if it was given after the latest finalization.

## 10a. Deep audit (24 Oct 2026)

The full R01–R16 findings table is in `CFS-RM-KRA-METRICS-DEEP-AUDIT-2026-10-24.md` (project documents). Two defects were fixed:
- R14 double-counted a client-category pair booked twice in the month.
- The daily tracker showed a plan line's target next to a system actual even when the KRA measures that line without a system metric (task, HR or MIS-entered only). A target is now attached to a metric only through a METRIC component, exactly as the KRA engine reads it.

## 10b. R05 meeting-to-closure: verified closures (26 Oct 2026)

**Status of the definition.** This is the implementation direction **selected by the user on 26 Oct 2026** for open decision M-11 ("R05 closure = opportunity WON?"). No formal policy-owner approval is recorded in the project's approval workflow, and RM policy v3 itself is unchanged. The analysis is in `CFS-R05-MEETING-TO-CLOSURE-POLICY-AUDIT-2026-10-25.md` (project documents).

**Formula** (policy v3: "Closures ÷ meetings held"): R05 = closures in the month ÷ counted meetings in the month × 100.
- **Not capped.** An actual above 100 % is valid (2 closures from 1 meeting = 200 %). The benchmark steps already limit the credit to the line's weight: achievement = actual ÷ target, and 100 % achievement or more earns 100 % credit.
- **Zero counted meetings scores 0** (D-08), not N/A, even when closures exist.

**Closure** (`rm.R05_CLOSURE_RULE`, `_r05_closures`):
- A closure is a distinct (client, product category) pair with at least one transaction that is:
  - **VERIFIED** (so not SUBMITTED, REJECTED or REVERSED);
  - of this RM (`BusinessTransaction.rm`);
  - dated in the period by `transaction_date`, inclusive dates.
- These are the R01–R04 transaction rules, taken from the shared `_verified_bookings`.
- Repeated bookings of one client and category in the month are **one** closure. Different categories for the same client are separate closures.
- A **reversal** moves a transaction to REVERSED, so it drops on the next recalculation of a month that is not finalized. Finalized months are frozen.
- A **WON opportunity on its own is not a closure.** Neither is a lead opportunity: a prospect's win counts through the converted client's verified booking.
- All product categories count, including `OTHER` (KPI bucket NONE): the selected definition does not restrict the category. Whether `OTHER` should count is noted for the owner.

**Meetings (denominator, unchanged).** These are `_meetings`, shared with R11: meeting kinds, in person or video, not corrected, and at most one per client per IST day.

**Evidence** (policy §11), in `MonthlyComponentResult.metric_detail`:
- `numerator`;
- `denominator`;
- `zero_when_empty` (only when there are no meetings);
- `closure_rule`;
- `closures`: `[{client_id, product_category_id, transaction_ids}]`, ascending by client then category, with every qualifying transaction id in ascending order. **The pair counts once**, whatever the number of ids.
- `meetings`: `[[client_id, "YYYY-MM-DD" (IST)]]`, ascending.
- The engine adds `actual_fraction` and `target_info`.
- The detail holds ids and dates only, no names or contact data.
- A finalized month keeps this snapshot, because finalized results are never recalculated. An auditor can therefore trace each counted closure to its transactions, and each meeting to the client's activities on that IST date.

**Target.** The seeded 25 % stays an **unapproved placeholder** (`target_is_placeholder`), which blocks activation as before.
- It is to be reviewed after two to three shadow months under this definition.
- A business owner with authority then confirms or replaces it (M-1, M-26).
- Nothing in this change edits targets, placeholder flags, plan states, effective dates, defaults or overrides.

**Daily tracker.** R05 stays month to date only ("A monthly ratio (verified closures / meetings).").

## 10c. Batch 1: measured as of the cutoff, and evidence (26 Oct 2026)

**R06.**
- The last follow-up of an open opportunity is the latest **linked** client activity logged (server time) **before the cutoff**, the lead's valid calls before the cutoff, or the opening.
- An activity logged after the cutoff no longer refreshes a past month. Before this change, the opportunity's `last_activity_at` (a display field, still kept) was used, so a recalculation after the month end could hide that month's stale opportunities and their deductions.
- **Corrections:** an activity corrected by a correction logged **before** the cutoff was already superseded and does not count (the correction is its own row, counted if linked). A correction logged **after** the cutoff does not change what was known at the cutoff.

**R13 and R16: whose clients.**
- The clients measured are those the RM **held**, and that were **active**, at the cutoff:
  - `ClientAssignment` (written at conversion and on every reassignment);
  - the latest `client.deactivated` / `client.reactivated` client event before the cutoff.
- A reassignment or deactivation after the month no longer moves the month to another RM.
- A client with no assignment history (not created by conversion) falls back to its current owner and status.
- R13 still counts a review dated in the month when its approval came later.

**R16: field values (superseded on 29 Oct 2026, see section 10d).**
- Until 29 Oct 2026, field completeness used the values **current at calculation**, so a field completed after the cutoff improved a month that was recalculated later.
- A **finalized** month keeps its stored result; it changes only through an authorised reopen and recalculation (`review_services.reopen` → `return_for_recalculation`).

## 10d. R16 field-presence history and R13 review-date safeguards (29 Oct 2026)

**R16 — what is recorded.**
- `clients.ClientFieldPresence` (`clients_field_presence`, append-only by database trigger): client, field key (`name`, `mobile`, `pan`, `email`, `city`, `client_type`, `potential`, `kyc_status`), **present / missing**, the state the writer saw just before (`was_present`), source, actor and the **server** time `recorded_at`.
- **Never the value.** No PAN, mobile, e-mail or name is copied into the history.
- Written by: conversion (every field, once); `update_client` and `set_kyc` (only fields whose presence changed, in the same transaction as the client row; nothing for a no-op). Reassignment and (de)activation do not change field presence; R13/R16 attribution still comes from assignment and activation history.
- Presence has exactly the old R16 meaning: a non-empty value; client type / potential set; KYC status anything but `UNKNOWN` (PENDING counts).
- `CLIENT_REQUIRED_FIELDS` still chooses which tracked fields R16 requires (validated as in section 4).

**R16 — how a month is measured.**
- Clients audited: unchanged (held by the RM and active at the cutoff, onboarded before it).
- Each required field: the latest history row **strictly before** the exclusive cutoff (the convention of `_clients_held_at`); ties resolved by time, then id.
- A client is **incomplete** if a required field is known to be missing, **complete** if all are known to be present.
- **Unknown is never guessed.** A state is unknown when there is no row before the cutoff, or when the history shows a change it did not record (the next row's `was_present` disagrees, or no later row exists and the client's current presence disagrees — a write that bypassed the services). If any audited client's answer depends on an unknown state, R16 is N/A **`FIELD_HISTORY_UNAVAILABLE`** (detail: ids and reason counts only) and finalization is blocked (**`METRIC_EVIDENCE_UNAVAILABLE`**). `NO_CLIENTS` is unchanged.

**Migration baseline (clients `0005_client_field_presence`).**
- One `BASELINE` row per field per existing client, recorded at the **migration time** (not at onboarding). It records only what was observable then.
- Months whose cutoff is **before** the baseline cannot be measured (R16 N/A `FIELD_HISTORY_UNAVAILABLE`); they are never back-filled from today's values. RM_KRA starts 1 Dec 2026, so applying the migration before 31 Dec 2026 keeps December measurable.
- Reverse: refused once any non-baseline history exists (that history would be lost); restore a backup instead.

**R13 — review-date safeguards.**
- A new review is dated today or at most `PORTFOLIO_REVIEW_MAX_BACKDATE_DAYS` (default 7) calendar days back, never in the future, never before the client's onboarding date and never before the latest **APPROVED** review (equal is allowed; DRAFT / SUBMITTED / REJECTED reviews do not set the bound).
- A review dated in a month whose KRA record is **FINALIZED** (KRA points, with R13) for the RM who held the client, active, at that record's cutoff is refused (409 `review_month_finalized`). This is checked again at approval; rejection is never blocked by it.
- A review dated in a month that is not finalized still counts when it is approved after the month end (unchanged policy).
- The detail says so (`field_basis`).

**Evidence.** Sorted ids and keys, ids and dates only, with every existing key kept:

| Metric | Detail keys added |
|---|---|
| R01–R04 | `transaction_ids` |
| R08 | `lead_call_ids`, `client_activity_ids` |
| R09 | `due_lead_days`, `covered_lead_days` as `[lead id, IST date]` |
| R11 | `meetings` as `[client id, IST date]` (the same keys as the R05 denominator) |
| R12 | `session_ids`, `counted_session_ids` |
| R15 | `same_day`, `not_same_day` as `["activity" \| "lead_call", id]` |
| R13, R16 | `attribution` |

- The RM dashboard API already returns these details; the frontend does not render them.
- No evidence API, reviewer screen or permission was added (separate design).

**Unchanged:**
- R05 (verified client × category closures, including `OTHER`; meeting denominator; zero meetings = 0; uncapped);
- R14 pairs;
- every other formula.

## 11. Open policy items (not decided by this change)

1. Pro-rating of `PER_MONTH` targets for joiners and leavers.
2. Who may void another person's duplicate call. Today only the logger can.
3. Confirmation of the R14 reading by the policy owner.
4. Whether an acknowledgement should be required before incentives are paid.
5. HR must record `date_of_leaving` for leavers; without it, a leaver's per-day target is not pro-rated.
6. A store for daily operational targets, if one is wanted.
7. `RM_KRA` activation and its approval.
8. R05 (section 10b): formal policy-owner confirmation of the closure definition and the target after the shadow months (M-1, M-11, M-26). `OTHER`-category bookings count under the approved definition.
9. The nine placeholder targets (M-1) and who may confirm them: today any `configure_kpis` holder (HR, Admin, Boss) can clear an RM placeholder; activation needs `approve_kpi_config` (Admin, Boss) (M-26).
10. The policy § 7 values seeded in the DRAFT plan: deduction triggers and effects, the 50 % month cap, 10 % credit below 50 % achievement (M-12). Readiness does not check them.
11. The effective date. Plans resolve on the month's last day, so a mid-month date scores the whole month. A first-of-month date is recommended (D-06); the plan, RM_BENCHMARK and KRA_BANDS must each be activated before their effective date. KRA_BANDS is shared by five plan families.
12. M-11 interpretations:
    - R01 evidence of a "new SIP / first instalment";
    - R02 BONDS as lumpsum;
    - R03 annualised vs issued premium;
    - R09 digital source list and whether the assignment day is due;
    - R16 required fields.
13. M-13: calls under 10 s (no duration data).
14. M-14:
    - an "appointment fixed" lead state (none exists);
    - prospect (lead) meetings for R11, which would also change the R05 denominator (schema design).
15. M-17, client reassignment:
    - open opportunities stay with their creator for R06, linking and closing;
    - R13 / R16 now follow the RM at the cutoff;
    - whether opportunities follow the client, and the stale clock after a reassignment.
16. M-20: verification or reversal after finalization. It is ignored; finalized months are frozen. A visible flag needs a design.
17. M-22: the IAP 48 h window runs from the end of the session day; `IapSession` has no session time.
18. M-27: back-dating bounds (client activities 7 days, lead calls 24 h).
19. M-33 and D-R15: R15 time base (lead calls use the RM-stated `called_at`) and corrections (judged by their own `logged_at`).
20. D-R07: KYC completed after the first-booking month is never counted.
21. D-R10:
    - a lead converted or closed before its deadline with no call is MISSED;
    - "contacted" includes every logged outcome (NO_ANSWER, WRONG_NUMBER, SWITCHED_OFF).
22. R16 field history: implemented on 29 Oct 2026 (section 10d). Open: the route for a month whose field evidence is unavailable (before tracking started, or an unrecorded change).
23. Coverage: clients are created only by lead conversion; there is no import of an existing client book.


## R01–R04 source (11 Dec 2026): verified CFS Lead business

`apps/sourcing/rm_attribution.py` reads, never writes: the live (un-voided) `SourcingEvidence` of a COMPLETED lead
(Insurance: the issued policy's first-year premium; a linked CRM transaction must still be VERIFIED). Only the verified
amount counts: never the estimated value, quotation, proposal, interest or an unverified application. A reversal voids
the evidence, so reversed business drops out. A lead counts once per RM: for the client's RM (linked CRM transaction RM,
client owner, existing client's RM; the assigned RM only when none of those exists) and for the original creator
(`COUNT_ORIGINAL_CREATOR`, the common source contribution). Direct CRM transactions that belong to no lead keep the former
rule; a CRM transaction that belongs to a lead is counted through the lead only. R05, R07, R14 and every non-RM metric are unchanged.
Evidence keys added: `lead_ids`, `lead_total`, `direct_total`, `attribution`, `source`.
