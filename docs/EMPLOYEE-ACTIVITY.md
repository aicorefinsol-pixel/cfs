# Employee Activity (CFS Monitor, Admin only)

Read-only. It sits below the daily responsibilities in the CFS Monitor (`/admin/operations`); an
employee opens at `/admin/operations/activity/<id>`. There is no table, migration, role grant or
navigation entry for it, and nothing on it can be approved or changed.

Access: `tasks.manage_all_tasks`, then `AggregateAccess` (an Admin who also has Digital Marketing
access gets the generic `summary_unavailable` answer, as on the other CFS Monitor endpoints).

API: `GET /api/v1/operations/employee-activity/` (`date_from`, `date_to`, `department`, `employee`),
then `<id>/`, `<id>/calls|meetings|follow-ups|pipeline|clients|reviews/` (paginated) and
`<id>/export/excel/`. Dates are IST business dates, inclusive, default today, at most 93 days.

The detail answer also has `insights`: the figures at the top of each tab, over every row of the tab
and not one page of it. `outcome_code` on a call is set only when the outcome was chosen from a list;
client-call outcomes are typed in words, so they are shown as written and are not coloured.

Screen code: `frontend/src/features/operations/employeeActivity/`. `ui.tsx` holds the look (cards,
status pills, table, empty, error and loading states) on the app's own theme; `tabs.tsx` holds the
six tabs. The team target in the overview is shown only when every listed employee has a target.
Icons are from `lucide-react`.

## Where each figure comes from

| Screen | Source |
| --- | --- |
| Lead calls | `leads.LeadCall` made by the employee's login, not voided |
| Existing client calls | `crm.RmActivity` with a call kind, not corrected |
| Business Lead calls | `sourcing.SourcingContact`, mode CALL, RM-first; a client call when raised for an existing client |
| Meetings | `crm.RmActivity` with a meeting kind; bookings from `crm.RmAppointment`; Business Lead meetings from `sourcing.SourcingContact` |
| Follow-ups | `next_followup_at` of calls, activities and `crm.OpportunityProposal`; `crm.OpportunityEvent` FOLLOWUP_SET; `sourcing.SourcingFollowUp` |
| Pipeline | `leads.Lead`, `crm.Opportunity`, `sourcing.SourcedProspect` (RM-first) |
| Clients, reviews | `clients.Client.assigned_rm`, `clients.PortfolioReview`, `selectors.review_schedule` |
| Targets | `performance.target_resolution` for RM_R08 (calls) and RM_R11 (meetings) |
| Responsibilities | SCHEDULED `tasks.Task` of the date, cancelled excluded |

## How things are counted

- **Calls** follow KRA R08: by the time they were logged, linked duplicates once. The call time the
  employee entered is shown next to it.
- **Meetings** follow KRA R11: in person or video, one per client per day. Telephone meetings,
  repeats, bookings and Business Lead meetings are listed and marked as not counted.
- **Follow-ups** are filtered by due date, not by the date they were set, and are never calls.
- **Targets**: the daily target times the working days of the range up to today. No target, or a
  month in the range without one, gives null, shown as a dash.
- **Portfolio reviews**: only APPROVED ones are completed (R13).

## Date basis

| Follows the chosen dates | Does not: always the position now |
| --- | --- |
| Calls (time logged), meetings (day held or booked for), follow-ups (due date), responsibilities, portfolio reviews (review date), pipeline items converted or closed | Open pipeline and its stages, assigned clients and their review position, overdue / due today / upcoming totals |

The second group is marked "Now" on the screen and "(now)" in the export. The status of a follow-up
due in a past range is also its status now.

## Targets

R08 and R11 come from `target_resolution`, which the KRA engine's own rules decide: the plan that
applies on the month's last day, then the employee's own APPROVED override in effect on that day,
else the plan's target. So a change in the middle of a month applies to that whole month. A proposed
or rejected override is never used. The daily target counts only on company working days between the
joining and leaving dates, up to today.

## Known gaps in the recorded data

1. Lead and client follow-ups have no "completed" field. When the employee logged a later contact
   with the same lead or client the status is "Contacted later (inferred)" (`COMPLETED_INFERRED`),
   with the time of that contact. It is counted on its own and never as Completed. Completed is used
   only when it is stored: Business Lead follow-ups, and pipeline follow-ups whose booked meeting was
   marked held. "Overdue" likewise means that no later contact is recorded.
2. Meetings have no separate "next action" field, only the next follow-up date.
3. A meeting with a lead can only be booked. A booking stores no outcome (shown as "Not recorded"
   once held); its cancel reason is shown as that, and its notes are those of the booking.
4. Call duration is not recorded, so very short calls cannot be left out.
5. Past client lists and past pipeline stages are not stored, so they cannot be shown for a past date.
