# RM Daily KPI Tracker and Home widget — design

Written 24 Oct 2026. It builds on top of the KRA/RM items A–M (`docs/KRA-RM-METRICS.md`). The design is additive: it adds no migration, no new permission and no new background job, and it does not change any existing response.

## 1. Gap (verified in the code)

- **My dashboard** (`/crm/my-dashboard`, `GET /crm/dashboard/me/?year&month`):
  - shows the month's measured actuals for R01–R16;
  - has no day view;
  - shows no target, no remaining amount and no progress.
- **Home** (`pages/HomePage.tsx`) shows a welcome, the role chips and `MyPerformance`. It has nothing for RMs.
- **Targets:**
  - Targets exist only on KRA plan lines (`KPIWeight.target_value`, `target_basis`).
  - Since A–M, an employee override (`EmployeeTargetOverride`) can take precedence.
  - The plan is resolved by `config_services.resolve_plan` on the month's last day (D9). Only ACTIVE versions apply, or RETIRED versions still inside their own period.
  - `RM_KRA` v1 is a DRAFT with placeholders, so today an RM normally has **no applicable target**.
- **Follow-ups:**
  - A follow-up is `LeadCall.next_followup_at` on the latest valid call under the current assignment (`leads.selectors.with_open_followup`).
  - **Completion is not modelled.** A later call proves only that a call was logged; nothing marks a follow-up as "done".
- **Call duration:**
  - not recorded for lead calls;
  - optional on client activities (`RmActivity.duration_seconds`);
  - R08 does not apply the "< 10 s" rule.
  - The tracker therefore shows **no** duration-based measure.

## 2. API

`GET /api/v1/crm/dashboard/me/day/?date=YYYY-MM-DD`. The date is optional and defaults to today in IST.

**Permission and errors:**
- Permission: `crm.work_own_activities`, the same as `/crm/dashboard/me/`.
- The employee is always `request.user.employee`. No employee parameter exists.
- With no linked employee the answer is `404 no_employee_record`.
- An invalid date, or a date before 2020, is `400`.
- A misconfigured calendar returns the existing `409 calendar_misconfigured`.

**Response:**

```
{ date, today, timezone: "Asia/Kolkata", period_state: "FUTURE"|"TODAY"|"PAST",
  is_working_day, employed_on_date, generated_at,
  month: { year, month, working_days, eligible_working_days, eligible_working_days_to_date },
  plan: { state: "ACTIVE"|"NO_PLAN"|"AMBIGUOUS_ROLE"|"NOT_KRA", name, version, reason },
  metrics: [ { code, label, unit, direction,
               day: { measurable, reason, actual, na_reason, target, remaining, progress_pct, status },
               month_to_date: { actual, na_reason, target_to_date, monthly_target, remaining,
                                progress_pct, status, pending },
               target: { state, source, override_id, basis, value, note } } ],
  activity: { lead_calls: { total, distinct_leads, connected, by_outcome: [{outcome,label,count}] },
              client_activities: { total, calls, meetings_logged, qualifying_meetings,
                                   by_kind: [{kind,label,count}] },
              transactions: { SUBMITTED, VERIFIED, REJECTED, REVERSED } } | null,
  follow_ups: { open_at_start: { due_on_day, overdue }, action_recorded_on_day: { due_on_day, overdue },
                completion_tracked: false, queue: { overdue, today, upcoming } | null } | null }
```

**Field conventions:**
- Decimals are returned as strings.
- `progress_pct` can exceed 100; the UI caps the bar, not the number.
- `status` values are documented strings (one of the statuses in section 5), not an OpenAPI enum: the schema already has a `status` enum, and a second one would need a settings change.
- `queue` is the existing follow-up queue (`leads.selectors.followup_queue`), and is present only when the date is today.
- For a **FUTURE** date the response has `metrics: []`, `activity: null` and `follow_ups: null`. Nothing is invented.

## 3. Day and month-to-date windows

The existing metric functions are reused unchanged. Only the context window differs:

| Window | Context |
|---|---|
| Day | `period_start = period_end = date`, `start` = 00:00 IST, `end` = next 00:00 IST, `cutoff = min(now, end)` |
| Month to date | `period_start` = 1st of the month, `period_end = date`, `start` = 1st 00:00 IST, `end` = the day after `date` 00:00 IST, `cutoff = min(now, end)` |

Every metric keeps its own time semantics (item J). For example, R08 counts by the server `logged_at`, and R11 counts by the event `occurred_at`.

**Which metrics are measured for a single day:**

| Measured for a day | Not measured for a day (month to date only), and why |
|---|---|
| R01–R04 (verified business by `transaction_date`) | R05 meeting-to-closure: a monthly ratio (verified closures ÷ meetings) |
| R08 outbound calls | R06 stale pipeline: a snapshot, not a day activity |
| R09 daily digital follow-up. Lead-days are per day; today is provisional until the day ends. | R07 new clients: the first verified booking in the month, plus KYC |
| R11 qualifying meetings | R10 first response: a deadline can cross days, so cases stay pending |
| R12 IAP sessions (`held_on`, filed by the cutoff) | R13 portfolio reviews due: due dates are monthly |
| R15 same-day update (activities whose event falls on the day) | R14 cross-sell: "onboarded before the month" |
| | R16 data completeness: a snapshot |

**Limitations of month to date:**
- For R07 and R13, month to date uses the selected date as the period end: "KYC by" and "due by" mean by that date.
- The existing full-month table, with its own month picker, is kept unchanged for the whole-month view.

## 4. Target resolution (backend only; `performance/target_resolution.py`)

1. **Plan.** `resolve_plan(employee, last day of the month)` (D9).
   - If the state is not RESOLVED, or the model is not `KRA_POINTS`, every metric has `target.state = NO_ACTIVE_PLAN`.
2. **Line.** The plan line that has a METRIC component for the metric code (the component's `metric_code`, else the KPI's `metric_code`, as the KRA engine reads it). A line without a METRIC component is not system-measured and never maps to a metric (deep audit 24 Oct).
   - None: `NOT_IN_PLAN`.
3. **Value.** `kra_engine.target_override_for(employee, kpi, month end)` first (item G), then `line.target_value`.
   - A plan target flagged `target_is_placeholder`: `PLACEHOLDER` (never used as a live target).
   - No value: `NO_TARGET_VALUE`.
   - Otherwise `CONFIGURED`, with source `OVERRIDE` or `PLAN`.
4. **Daily target.** Only for a `PER_WORKING_DAY` basis **and** a metric measured for a day.
   - The daily target is the per-day value when the date is a company working day **and** the employee is employed that day (joining and leaving dates).
   - Otherwise status `NOT_A_WORKING_DAY` or `NOT_EMPLOYED`.
   - A `PER_MONTH` basis has no daily target: day status `MONTHLY_TARGET_ONLY`.
5. **Month targets.**
   - `monthly_target`:
     - `PER_WORKING_DAY`: the value × `eligible_working_days(employee, month, cutoff = month end)`, the same function the KRA engine uses;
     - `PER_MONTH`: the value.
   - `target_to_date`:
     - `PER_WORKING_DAY`: the value × eligible working days from the 1st **up to and including** the selected date;
     - `PER_MONTH`: not pro-rated (none), and progress is measured against the full-month target, labelled as such.
   - The KRA engine's provisional score counts only completed days. The tracker includes the selected day, so that "remaining today" is meaningful. This is a presentation choice; KRA scoring is unchanged.
   - Zero eligible days: status `NO_ELIGIBLE_WORKING_DAYS`.

## 5. Status and progress (backend only)

| Unit / direction | Remaining | Progress | Status |
|---|---|---|---|
| COUNT or INR, HIGHER | `max(target − actual, 0)` | `actual ÷ target × 100` | NOT_STARTED (0), IN_PROGRESS, ACHIEVED |
| PERCENT, HIGHER | none | none | ACHIEVED / BELOW_TARGET |
| any, LOWER (e.g. R06) | none | none | WITHIN_TARGET / ABOVE_TARGET |

**Other states:**
- **No configured target:** `TARGET_NOT_CONFIGURED`. The actual is still shown, and the status is never green.
- **Not applicable:** the metric's `na_reason` gives `NOT_APPLICABLE`.
- **Not measured for a day:** `NOT_MEASURED_FOR_DAY`.
- **Target of 0 on a HIGHER count:** `TARGET_NOT_CONFIGURED`. The engine also gives no achievement for it.

## 6. Follow-ups (honest semantics)

The tracker reports which follow-ups were open at the start of the day and whether a call was logged on them during the day. It never reports a follow-up as completed (`completion_tracked: false`).

**Per assignment of this RM that was current at the start of the day** (excluding leads converted or closed before the day, using the same events as R09):

- **Open follow-up at the start of the day.** This is the latest valid call logged before 00:00 IST under that assignment.
  - If its `next_followup_at` falls on the day, it counts as **due on the day**.
  - If it falls before the day, it counts as **overdue at the start**.
- **Action recorded on the day.** A valid call logged by this RM on the same assignment during the day.
- **Voided calls** (item I) never count.
- **Today only:** the existing live queue counts (overdue, today, upcoming) are added unchanged.

## 7. Frontend

**My dashboard** (existing route `/crm/my-dashboard`):
- A new **Daily tracker** section at the top contains:
  - a date picker (default today in IST, max today; future dates show a friendly state);
  - "Today" or "Selected date" chips;
  - KPI cards for the day-measured metrics that have a daily target, or are counts (Actual / Target / Remaining / Progress);
  - a "Daily work" block (calls, meetings, client activities, business and follow-ups);
  - a **KPI progress** table covering all 16 metrics, grouped (Business, Daily activity, Pipeline, Client service and CRM discipline), with: day actual, month to date, target to date, monthly target, remaining, progress and status, with help tooltips.
- The existing full-month table is kept below it, unchanged.

**Home:**
- `RmDailySummary` is shown only when the user holds `crm.work_own_activities` (the RM). Other roles' Home renders exactly as before.
- It shows today's call and meeting cards and the follow-ups, with a link to My dashboard.
- It handles loading, error, no-employee, no-active-plan and empty states.
- The widget and the dashboard share the query key `["rm-dashboard-day", date]`, so they never fetch the same data twice.

**Labels** come from the backend (the metric label) plus a code → short-name map for the cards. No target value exists in the frontend.

## 8. Permissions

Existing permissions only. An RM sees only their own figures, and the Boss/Admin overview is unchanged.

**What other roles get from the day endpoint:**
- DME, HR, Admin and Employee get 403 (they lack `work_own_activities`).
- Anonymous users get 401 or 403, depending on the auth setting.

## 9. Tests

**Backend** (`crm/tests/test_rm_daily_tracker.py`, `performance/tests/test_target_resolution.py`):
- schema and fields;
- own scope; another RM's data never counted; 403 for other roles; 404 when no employee is linked;
- invalid date gives 400; a future date gives FUTURE with no metrics;
- IST midnight boundaries;
- a holiday or a Sunday gives `NOT_A_WORKING_DAY`;
- before joining or after leaving;
- no active plan; placeholder; plan target; override precedence and effective dates;
- PER_MONTH versus PER_WORKING_DAY;
- remaining and progress only for HIGHER counts; ratios; lower-is-better;
- a metric not measured for a day;
- voided calls excluded;
- follow-ups: due versus action recorded, overdue, superseded, converted lead;
- the calendar 409;
- the existing monthly contract unchanged.

**Frontend:**
- the Home widget is shown only to the RM; other roles' Home is unchanged;
- states (loading, error, no employee, no plan, future, empty);
- the dashboard's date selection drives the query;
- labels and units;
- no invented values;
- the link to the dashboard.

## 10. Not available (labelled in the UI)

- **Follow-up completion:** not modelled; shown as "follow-up calls logged".
- **Call duration and "< 10 s" calls:** not recorded for lead calls.
- **Daily targets while `RM_KRA` is DRAFT:** shown as "No active target configured".
- **Daily values for R05, R06, R07, R10, R13, R14 and R16:** month to date only.
