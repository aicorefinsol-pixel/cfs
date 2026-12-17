# Common Business Sourcing Flow (Insurance, Loan, SIP, Lumpsum)

App: `apps/sourcing`. API prefix `/api/.../sourcing/`. UI: **Business sourcing** (`/sourcing`).

## Flow
1. **Submit** – any employee submits a prospect (product, name, mobile, details, optional value). **Insurance** also needs an **Insurance type** (dropdown from the Insurance option list; `insurance_type_details` is required when that option requires details). Server validation errors are shown against the field. The submitter becomes the **permanent source employee**.
2. **Route to department queue** – INSURANCE→Insurance (INS), LOAN→Loan (LOAN), **SIP→Operations (OPS), LUMPSUM→Operations (OPS)**. SIP and Lumpsum are not routed to RM (owner instruction, 5 Dec 2026); the department follows the CRM verification authority, where Operations already verifies the SIP / Lumpsum bucket. Insurance submissions also create an unassigned `insurance.Prospect` (source category OTHER, source employee set).
3. **Assign / claim** – a processing-department employee claims it, or Insurance Manager / Admin assigns. Processing employee is separate from the source. Hand-over is written to the stage history and audit.
4. **Work** – stage changes (IN_PROGRESS, FAILED, CANCELLED), call/note log. `COMPLETED` can **never** be set by hand.
5. **Verified completion → credit** (idempotent, one per prospect):
   - Insurance: policy issued via prospect conversion (`convert_prospect`: one transaction creates client + policy + `ProspectConversion`).
   - Loan / SIP / Lumpsum: the processing employee (or Admin) **links the existing CRM `BusinessTransaction`** in the UI (Details → Link transaction; search by client name, client code or reference). No transaction is ever created by linking. The product bucket must match, rejected/reversed transactions and ones already linked to another prospect are refused (409), and the credit is given to the source employee only when that transaction is VERIFIED (immediately if it already is).
6. **Reversal / correction** – a reversed transaction reverses the credit; a later re-verification reinstates it; Admin can correct amounts with a reason. All audited.

## What the source employee sees
Current processing stage (Insurance stage, CRM transaction status, or sourcing status, whichever applies), the responsible employee, the linked transaction and its verification status, and one merged history: sourcing events, Insurance stage changes and the Insurance call log (marked by origin). No completion event is invented: only stages that already exist are shown.

## Visibility
Source sees own submissions with progress and history; processing dept sees its queue and assigned cases; Admin sees all. Out-of-scope ids return 404.

## Duplicate protection
DB partial unique index `src_p_open_unique` on (product, name key, mobile) for open statuses; unique credit per prospect and (product, completion_ref).

## Integrity
Append-only event table, immutable source/product/credit columns and no-delete triggers (migration `sourcing/0002`). Targets are versioned; finalized quarters cannot be changed.

## Endpoints
`prospects/` (GET list with `view=mine|queue|assigned|all`, POST submit), `prospects/<id>/`, `/events/` (merged timeline), `/transaction-candidates/?q=`, `/assign/`, `/status/`, `/activity/`, `/link-transaction/`; `insurance-types/`; `targets/` (GET, Admin POST; value and I17 minimum ticket only, the 0.125 weight is fixed and rejected if sent); `quarters/finalize/`; `credits/<id>/correct/`.

## Known limits
- Insurance prospects created directly (not via sourcing) get a shadow sourcing record on conversion; if there is no source employee the credit is skipped and audited.
- SIP "first instalment cleared" and "loan disbursed" rely on the CRM transaction verification being the system of record; no external bank/AMC feed is integrated.
