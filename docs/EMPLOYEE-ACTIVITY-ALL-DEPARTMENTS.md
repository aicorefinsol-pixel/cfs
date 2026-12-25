# Employee Activity for every department: source mapping and data gaps

Extends the RM-only screen described in [EMPLOYEE-ACTIVITY.md](EMPLOYEE-ACTIVITY.md). Read-only,
Admin only, no new table and no migration. Every figure is read from the records the departments
already create.

## Which layout an employee gets

1. The login does RM work (`crm.work_own_activities`, not a superuser): **RM**, the existing rule.
2. Otherwise the employee's department: `HR`, `LOAN`, `INS`, `DM`, `OPS`.
3. Otherwise the role group (HR, Loan, Insurance, Digital Marketing Executive, Operations Manager).
4. Otherwise **General**: duties, pending items and KRA only.

Every active employee has one row, including people without a login.

## Common to everyone

| Screen part | Source | Date rule |
| --- | --- | --- |
| Duties | `tasks.Task` SCHEDULED (same rule as Daily Responsibilities, cancelled excluded) | `occurrence_date` |
| Assigned tasks | `tasks.Task` MANUAL | assigned by the end of the range, and completed in it or still open |
| Work reports | `tasks.TaskComment` (WORK_RESPONSE) and its `TaskWorkReport` | the comment's own time, by its **author** |
| Files | `tasks.TaskAttachment` and the evidence tables below | with their record, naming `uploaded_by` |
| Deadline, overdue | the SLA engine through `tasks.monitoring` | as recorded |
| First login | `org.EmployeeDailyLogin` | `work_date` |
| Pending | open tasks plus the open records of the role | **now**, never the date range |
| KRA | `target_resolution`, `kra_preview.month_preview`, `MonthlyPerformance` | the month of the To date, measured up to the engine's cut-off |

## Department tabs

"Actor" is the field that decides whose work it is.

| Department | Tab / view | Source | Actor | Date |
| --- | --- | --- | --- | --- |
| HR | Hiring | `hr_hiring.Requirement`, `StageRecord`, `Closure`, `Evidence` | `hr_owner` / `completed_by` / `recorded_by` | open now, or worked in the range |
| HR | IAPs: events | `hr_iap.HrIapEvent`, `IapEvidence` | `hr_owner` | planned or actual date |
| HR | IAPs: outreach calls | `hr_iap.PreIapCall` | `created_by` | `called_at` |
| HR | IAPs: monthly submission | `hr_performance.IapEntry`, `Evidence` (of the IAP, or of the whole submission) | the month's employee | `held_on` |
| HR | Login / Attendance | `org.EmployeeDailyLogin`, company calendar, approved leave | employee | each day |
| Loan | Loan Leads | `sourcing.SourcedProspect` LOAN, `SourcingAssignment` | `processing_employee` | open now, or assigned / closed in the range |
| Loan | Cases | `sourcing.LoanCase`, `LeadStageSla` | the lead's `processing_employee` | same as leads |
| Loan | Communications | `LoanContactLog`, `SourcingContact` | `actor` / `caller` | `occurred_at` / `contacted_at` |
| Loan | Reviews | `LoanReview`, `LoanReviewLine` | `held_by` | `held_at` |
| Insurance | Insurance Leads | `SourcedProspect` INSURANCE | `processing_employee` | open now, or assigned / closed in the range |
| Insurance | Quotations | `InsuranceQuotation`, `QuotationAttachment` | `prepared_by` | `prepared_at` |
| Insurance | Renewals | `tasks.Task` of category `INSURANCE_RENEWAL` | `assigned_to` | completed in the range, or open now |
| Insurance | Contacts | `SourcingContact` | `caller` | `contacted_at` |
| Digital Marketing | Content Work | work responses, and tasks completed without one | the response's author / `completed_by` | completion or report time |
| Digital Marketing | Campaign Leads | `leads.Lead`, `LeadOriginalSource` | `created_by` | `created_at` |
| Digital Marketing | Lead Handover | `leads.LeadAssignment`, first `LeadCall` | `assigned_by` | `assigned_at` |
| Operations | Service Requests | `SourcedProspect` processed by Operations | `processing_employee` | open now, or assigned / closed in the range |
| Operations | Transactions | `crm.BusinessTransaction` | `verified_by` / `reversed_by`, only where that person was authorized (below) | `verified_at` / `reversed_at` |
| Operations | Documents | `SourcingDocument`, `RmDocumentRequest`, KYC answer on the request | `uploaded_by` / `requested_by` / `kyc_recorded_by` | the recorded time |

The person who **sourced** a lead and the person who **processed** it are separate columns.
A booked meeting (`RmAppointment`) is never counted as held.

## Insurance confidentiality

`apps/insurance/access.py` is an owner decision: nobody without the Insurance role, Admin included,
may open the Insurance module. This feature reads **nothing** from it: no prospect, prospect contact
or follow-up, client, policy, renewal case or RM business item, not even as a masked row or a count.
A masked row would still say how much private work exists and when.

What an Insurance employee shows here is what Admin can already open:

- the shared lead (`sourcing`): its assignment, contacts, follow-ups and quotations;
- ordinary tasks. The renewal run opens one per case; its title has the case number and expiry date,
  never the client.

Follow-ups: the open status of both `SourcingFollowUp` (shared leads) and `InsuranceFollowUp`
(the closed module) is `PENDING`. Only the first is read. Pending = open now; overdue = open and
its time has passed; completed, cancelled and rescheduled ones are neither.

## Who gets the credit

- **Work reports** belong to the author of the response, not to the task's present assignee. A task
  that is reassigned after a rejected check keeps the earlier report with the person who wrote it.
  Responses from before the three-field report exist only as a comment; they are included and marked
  "Comment". Ordinary comments are not work reports. A completion that names nobody goes to the
  assignee, unless somebody else wrote the response.
- **Files** name `uploaded_by`, or "Not recorded". It is never guessed from the assignee.
- **Transaction and redemption decisions** count when `apps.verification.rules` made that category the
  employee's to verify: `ineligibility()` (department, active login, separation of duties), then the
  category's mode at the moment of the decision, taken from the audit trail and the assignment dates.
  One's own submission or one's own business never counts. Department, role and login status are
  today's: the audit log records department changes, but this view does not read them, so decisions
  made before a transfer to another department stop counting. For decisions recorded through the
  application's normal, validated workflows this can only miss credit, not add it, because the CRM
  refuses an unauthorized decision when it is made. Rows written directly to the database, or by any
  other bypass of that authorization, are outside this guarantee.

## KRA dates

The KRA month is the month of the To date. Its actuals run to the engine's cut-off: now for the
current month, the last day for a past one. They do **not** stop at the To date. The screen and the
Excel sheet both print "Actuals calculated through"; the calculation itself is unchanged.

## Excel

Every sheet starts with employee, department, selected dates and generation time. The KRA sheet adds
the plan, status, official total and cut-off. The RM sheets come from the existing RM export, which
is unchanged; the heading is added above them.

## Data gaps (shown as a dash or "Not recorded", never estimated)

| Gap | What the screen does |
| --- | --- |
| Logout / punch-out time and hours worked | Only the first login is stored; says so |
| Publishing of posts, reach, engagement | Uses task work reports and files; says so |
| Structured content type (reel, carousel, blog) | Task title and category only |
| Meetings an Insurance employee held together with an RM | Not stored. Contacts on shared leads are listed instead |
| Work kept only in the Insurance module | Not shown and not counted; the page says so |
| Uploader of an old file | "Not recorded" |
| Next action of some contacts | Dash when it was not recorded |
| Past state of stage, documents outstanding, owner | Only the current value is stored, marked "Now" |
| KRA lines scored from tasks, HR or MIS entries before the month is calculated | Dash with the reason |
| Employee with no KRA plan | Says no plan applies; no target is assumed |
