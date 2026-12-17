# CFS ONE: Implementation Report (5 Dec 2026, updated after the corrections round)

Scope: the full "Complete implementation and gap-fix instruction", driven by the Insurance Manager Role Guide. Work was done on a copy of the uploaded snapshot (original kept untouched). No production database, secret, deployment or git state was touched; nothing was committed or pushed.

## 1. Gap matrix (requirement → status)
| # | Requirement | Status | Where |
|---|---|---|---|
| 1 | Prospect → client only after policy issued; transactional, concurrency-safe, duplicate-blocking, who/when, source kept, in lists/reports/KPIs | **Done** (backend + UI) | `insurance/conversion_services.py`, `ProspectConversion` (+ DB triggers), `POST insurance/prospects/<id>/convert/`, `ConvertProspectDialog.tsx` |
| 2 | Separate Renewal Date on the policy term; drives scheduler, reminders, tracker, Renewal Sheet; safe backfill, roll-forward, gap report | **Done** | `renewal_dates.py`, migrations 0014/0015, `renewal_services.py`, gap list endpoint, policy form/detail UI |
| 3 | Common business sourcing (Insurance, Loan, SIP, Lumpsum) with permanent source, department queue, history, call log, duplicate protection, verified-completion credit, reversals | **Done; corrected in this round (section 6)** | new `apps/sourcing`; see `COMMON_BUSINESS_SOURCING_FLOW.md` |
| 4 | Quarterly targets I15–I18, Admin-adjustable, versioned, finalized quarters protected, audited | **Done** | `CommonTarget`, `set_target`, `finalize_quarter`, Admin editor in `SourcingPage.tsx` |
| 5 | KPI matrix I01–I18 under the seven parent lines, band credit, deductions/caps, weight reconciliation | **Done as a DRAFT plan** (needs owner activation) | `insurance/0016`, `kpi_metrics.py`, engine extensions; see `INSURANCE_KPI_MATRIX.md` |
| 6 | Admin-only soft Responsibility delete + confirm dialog, 403 for non-admin | **Done** | `recurring` migration 0007, service, API, `ResponsibilitiesPage.tsx` |
| 7 | Responsibility name filter with pagination and other filters | **Done** | `selectors.filter_responsibilities`, UI search box |
| 8 | Tests for everything and honest reporting | **Done**; see `TEST_REPORT.md` |  |

## 2. Key design decisions
- **Conversion is a verified event.** Legacy manual `CONVERTED` status is not a conversion; `ProspectConversion` (unique per prospect, append-only) is authoritative. A converted prospect's status is locked.
- **Policy number** is not duplicated onto the conversion; it is read through the term (the existing guard that only the client-policy service writes policy numbers is untouched).
- **Renewal date** never replaces start or expiry. Effective renewal date = `Coalesce(renewal_date, expiry_date)` (DB generated column `renewal_due`). Backfill copies expiry with basis `BACKFILL_EXPIRY` and invents nothing; roll-forward is month-end and leap-year safe (anchor day kept).
- **Credit** only on verified completion; idempotent, reversible, correctable by Admin with reason.
- **KPI engine extended minimally**: per-component target/direction/band rule and component-level deduction triggers, because the engine had one target per line. Parent weights and the 10-point total are unchanged.
- **Quarter-end assessment** for I15–I18 replaces the guide's monthly targets by your quarterly ones.

## 3. Decisions for the owner (flagged, not silently decided)
1. **Activate the new KPI plan** (it is a DRAFT, effective 2027-01-01). Dagger lines I01, I07, I08, I11, I13 carry placeholder flags that block activation until you confirm them.
2. **Revenue parent weight 1.00 vs the guide's 0.5** (Capability 1.00 vs 0.8): kept at 1.00 as instructed; the parent split is in `INSURANCE_KPI_MATRIX.md`.
3. I17 "average ticket ≥ ₹20 lakh" is stored as `min_average_ticket` on target I17.

## 4. Incomplete or limited (plainly)
- **vitest and the production build (`vite build`) could not run here** (no Linux rollup/vite binary). `tsc --noEmit` (strict) is clean; the frontend tests were run under Bun + jsdom (not vitest); see `TEST_REPORT.md`. Please run `npm test` and `npm run build` on your machine before go-live.
- Test environment on Linux used borrowed pure-Python packages and a `time_machine` shim; run on your Windows machine with the project's own venv to confirm.
- Component **target, direction and benchmark are now editable** in the KRA configuration (section 6). Deduction trigger fields (trigger component / detail key) are still set by migration and cloned, not editable in the UI.
- I04 measures only referrals made through the sourcing module.
- 10 of the 18 children (I02, I05–I14 less the automated ones) use the MIS evidence workflow, not automatic measurement.
- No external feed (bank/AMC/insurer) exists: "loan disbursed", "SIP first instalment cleared" rely on CRM transaction verification.
- Pre-existing test failures unrelated to this work exist in the snapshot (see `TEST_REPORT.md`): many tests use fixed 2026 dates and fail on today's date (5 Dec 2026). They fail identically on the untouched original.

## 5. Regressions found and fixed during the work
Comparing the full suite against the untouched original showed 24 new failures caused by this work; all fixed without weakening any assertion:
- Metric catalogue needs a description per metric → added.
- performance 0008 reverse-guard tests: the new later INS_KRA draft must be reversed first (as a real migration reverse does) → test fixture reverses insurance 0016 first.
- Migration 0016 reverse used ORM relations on stale historical models in long rollbacks → raw id-based deletes (the pattern 0008 uses).
- Deployment precheck registry (`cfs_precheck.py`) now registers insurance 0014–0016, the new table, constraints, functions and triggers; its inventory tests were updated for the new counts (assertions about content unchanged).
- OpenAPI schema warnings in sourcing serializers → type hints.

## 6. Corrections round (your 5 Dec 2026 instruction)
| # | Correction | Result |
|---|---|---|
| P1 | SIP and Lumpsum to Operations | **Done.** `PROCESSING_DEPARTMENT`: Insurance to INS, Loan to LOAN, **SIP to OPS, Lumpsum to OPS**. Queue visibility, claim and assignment follow it (only OPS staff can claim or be assigned SIP/Lumpsum; RM and LOAN cannot see them). This matches the existing CRM verification authority (Operations verifies the SIP / Lumpsum bucket; nobody verifies business they originated). Tests: routing, queue, claim, assignment. |
| P2 | Insurance type in the form | **Done.** Choosing Insurance shows a required *Insurance type* dropdown (new `GET sourcing/insurance-types/`, readable by any employee because the Insurance module's own options endpoint is Insurance-role only; it reads the same `selectors.option_lists()` list). Details field appears when the option `requires_details`. Server field errors display against the field. |
| P3 | Transaction linking UI | **Done** for Loan, SIP, Lumpsum: Details, then *Link transaction*, with search over **existing** CRM transactions (`transaction-candidates`: same product bucket, not rejected/reversed, not linked elsewhere, scoped to what the user may see). Duplicate link refused (409); only the assigned employee or Admin can link; the linked transaction and its verification status are shown. **No CRM transaction is created.** Credit goes to the original source employee only at the VERIFIED event (immediately if already verified); reversal reverses it (tested end to end). |
| P4 | Employee shape | **Done.** `{id, full_name}` everywhere; names display. |
| P5 | Stage and activity visibility | **Done.** The source sees the current stage (Insurance stage, CRM status or sourcing status), responsible employee, linked-transaction status, and one merged history (sourcing events, Insurance stage changes, Insurance call log). Only existing states are shown; no completion event was invented. |
| P6 | KPI configuration | **Done as follows.** Component target, direction and benchmark are editable through the existing KRA plan editor and API (DRAFT plans, audited, validated). Parent weights untouched. Placeholders: the existing rule applies, the parent line stays a placeholder (blocking activation) until Admin clears it with an approval reference stored in the audit log; nothing activates without it. **I15-I18 weight:** the editable `CommonTarget.weight` had no effect on scoring, so it is now **fixed** (0.125, API rejects it, service has no parameter). Real scoring weight = parent 1.00 x share 0.125 / 0.500 = **0.25 points each**. Quarterly target periods are versioned from a quarter start and finalized quarters are locked (existing test). Details: `INSURANCE_KPI_MATRIX.md` section 8. |
| P7 | Tests and delivery | See `TEST_REPORT.md`. |

Decision still yours: the 0.25 points per common line (not 0.125) follows from keeping the Revenue parent at 1.00 with four equal shares; if you want 0.125 points each, set the Revenue parent to 0.50 (as in the guide), which also changes the 10-point total.

Found and fixed while verifying: two repo-wide guard tests in `backend/tests/` that my first delivery tripped (explicit `permission_classes` on four sourcing views; the performance migration inventory). Also updated five existing frontend exact-menu/payload tests for the new menu item and the `renewal_date` field.

## 7. Not done / still needs you
- vitest, `vite build`, ESLint were not run here (blocker in `TEST_REPORT.md`).
- A child's target edited **after** a placeholder was cleared does not re-open the placeholder; the approval covers the line as it was when approved. If you want re-approval on change, that is a small follow-up.
- Deduction trigger fields still not editable in the UI.
