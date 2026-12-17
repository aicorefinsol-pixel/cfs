# Insurance KPI Matrix I01–I18 (CFS ONE)

Source: Insurance Manager Role Guide. Implemented as a NEW **DRAFT** plan version (migration `insurance/0016_seed_kpi_matrix_plan.py`), cloned from the latest `INS_KRA` version, effective 2027-01-01. The existing active plan is untouched.

## 1. Structure
The engine's top level stays at **seven parent KPI lines** (weights 3.00, 1.50, 1.50, 1.00, 1.00, 1.00, 1.00 = 10). I01–I18 are **children (KPIComponents)**. A child's credit is averaged into its parent by the PROPORTIONAL parent rule, so a child can never exceed its parent's share.

Child credit uses the guide's band rule (achievement vs target): 100%+ → full; 85–99% → 80%; 70–84% → 60%; 50–69% → 40%; below 50% → 10%. (Rule `INS_BENCHMARK`.) For "lower is better" lines (I13) the direction is inverted.

## 2. Registry
| ID | Parent line | Measure | Target | Dir | Guide share | Source |
|---|---|---|---|---|---|---|
| I01† | Renewals (3.00) | Renewals closed before due date (%) | 95 | Higher | 2.10 | **System** `INS_I01` |
| I02 | Renewals | Forward renewal tracker refreshed (weeks of 4) | 4 | Higher | 0.55 | MIS evidence |
| I03 | Renewals | Renewal contact ≥10 days before due (%) | 95 | Higher | 0.55 | **System** `INS_I03` |
| I04 | Lead handling (1.50) | First contact within 2 working hours (%) | 95 | Higher | 0.80 | **System** `INS_I04` |
| I05 | Lead handling | Weekly follow-up sheet (weeks of 4) | 4 | Higher | 0.80 | MIS evidence |
| I06 | Compliance (1.50) | Reconciliations on time (of 2) | 2 | Higher | 0.55 | MIS evidence |
| I07† | Compliance | Portal / policy data accuracy (%) | 98 | Higher | 0.55 | MIS evidence |
| I08† | Compliance | Documentation audit-ready (%) | 98 | Higher | 0.50 | MIS evidence |
| I09 | Sales coordination (1.00) | Joint client meetings with RMs | 8 | Higher | 0.75 | MIS evidence |
| I10 | Sales coordination | Weekly pipeline reviews (of 4) | 4 | Higher | 0.30 | MIS evidence |
| I11† | Client servicing (1.00) | Servicing/claims within standard (%) | 95 | Higher | 0.75 | MIS evidence |
| I12 | Client servicing | Queries answered in 1 working day (%) | 95 | Higher | 0.25 | MIS evidence |
| I13† | Client servicing | Valid client escalations | 0 | **Lower** | 0.25 | MIS evidence |
| I14 | Capability (1.00) | Training sessions delivered | 2 | Higher | 0.80 | MIS evidence |
| I15 | Revenue (1.00) | First-year premium sourced vs quarterly target | 100 % | Higher | 0.125 | **System** `INS_I15` |
| I16 | Revenue | New SIP instalment value vs target | 100 % | Higher | 0.125 | **System** `INS_I16` |
| I17 | Revenue | Loan case(s) with average ticket ≥ minimum | 100 % | Higher | 0.125 | **System** `INS_I17` |
| I18 | Revenue | Lump sum vs target | 100 % | Higher | 0.125 | **System** `INS_I18` |

† Dagger lines carry a **placeholder flag**: the guide marks their measure/threshold as needing owner confirmation. Placeholder flags **block plan activation** until Admin confirms them.

## 3. Formulas (system-measured)
- **I01** = renewals closed (RENEWED, DECLINED or LOST) on or before due date ÷ cases whose due date has arrived by cut-off × 100. Owner = `outcome_owner`, else `assigned_to`. NOT_APPLICABLE and CANCELLED excluded. Evidence detail `missed` (count) feeds the renewal deduction.
- **I03** = cases with the first CONTACT_RECORDED event (server time) at or before due − 10 days ÷ eligible cases × 100.
- **I04** (rewritten 11 Dec 2026) = Insurance CFS Leads **assigned to the employee in the month, from any source** (RM, Operations, Loan, HR, Management, direct, other) that were contacted within 2 *working* hours (10:00–18:00, working days; `calendars.working_seconds_between`) ÷ eligible leads × 100. The clock starts at the actual assignment to the employee (`SourcingAssignment`, kind PROCESSING), not at lead creation, and stops at the first real CALL / WHATSAPP / EMAIL log (`SourcingContact`, or an `InsuranceContact` on the linked prospect): a status change is not a contact. Assigned and not contacted after the window = late (stays in the denominator); window still open at the cutoff = pending (not counted yet); closed Not Interested before the window elapsed = excluded; **no eligible lead = N/A (never 0%)** and the engine rescales the month over the applicable KPIs. There is no explicit "invalid / test / duplicate" flag on a lead: duplicates are refused at creation and cancelled leads are excluded. Leads that exist only as a native Insurance prospect (no CFS Lead) have no assignment timestamp and are not measured.
- **I15–I18** (quarterly, 11 Dec 2026) = verified `SourcingCredit` of the calendar quarter **to date** ÷ the versioned `CommonTarget` × 100, capped at 100% for score credit while the actual amount and the uncapped % are shown in the evidence. Quarters: Jan–Mar, Apr–Jun, Jul–Sep, Oct–Dec; cumulative across the quarter with no monthly reset; credit already earned is retained; the next quarter starts fresh (no carry-over); reversed / unverified credits never count. I17 = min(cases/target,1) × min(avg ticket/min ticket,1) × 100.
  Final targets (business decision 11 Dec 2026): I15 ₹10,000 first-year premium; I16 ₹10,000 new SIP (first instalment cleared); I17 1 case, average ticket ₹20,00,000; I18 ₹1,00,000 lump sum credited. They are stored in the **shared** `CommonTarget` table (also read by Decision Maker, HR, Loan and Operations roles) and are added as a NEW audited version by an Admin: `python manage.py set_insurance_common_targets --admin <email> --effective 2027-01-01 [--apply]` (dry run by default). The repository still carries the original v1 seeds (₹30,000 / ₹30,000 / 1 case ₹20 L / ₹3,00,000).
  Weight 0.125 each. Admin-editable, versioned, audited; finalized quarters protected.
- **Quarter handling:** Insurance I15–I18 are measured on the quarter that contains the month, to the cutoff. Other roles that reuse the same helper keep the earlier behaviour (scored at quarter-end months, other months carry the last completed quarter). N/A before 2026-10-01. **Open conflict:** the role guide says I17 is assessed in Feb/May/Aug/Nov with carry-forward; this implementation measures I17 like the other three and the Feb/May/Aug/Nov rule is NOT implemented pending approval.

## 4. Deductions (monthly cap 50%, most severe tier in a group wins)
| Code | Trigger | Deduction |
|---|---|---|
| D_RENEWAL | I01 missed renewals >0 / >2 | 30% / 50% |
| D_RECON | I06 < 2 | 25% |
| D_LEADGAP | I04 < 90 / < 75 | 10% / 30% |
| D_DATA | I07 < 95 / < 90 | 20% / 40% |
| D_RMMEET | I09 short by 1…5 vs 8 | 10…50% |
| D_TRAIN | I14 < 2 / < 1 | 20% / 40% |
| D_ESC | I13 > 0 / > 1 | 20% / 50% |

"Per shortfall" deductions are emulated by tiers inside one trigger group (the engine has no multiplier).

## 5. Weight reconciliation
Guide group points vs engine parent weights (parents kept as instructed):

| Parent | Guide pts | Engine weight |
|---|---|---|
| Renewals | 3.20 | 3.00 |
| Lead handling | 1.60 | 1.50 |
| Compliance | 1.60 | 1.50 |
| Sales coordination | 1.05 | 1.00 |
| Client servicing | 1.25 | 1.00 |
| Capability | 0.80 | 1.00 |
| Revenue | 0.50 | 1.00 |

Child share = guide weight, so effective child points = parent weight × share ÷ Σ shares in that parent. **Owner decision needed:** Revenue is 1.00 here vs 0.5 in the guide; Capability 1.00 vs 0.8.

## 6. Automated vs evidence-based
System-measured: I01, I03, I04, I15–I18. The other 11 use the existing MIS actual-entry workflow with evidence (`KpiActualEntry`). I07/I08/I11 etc. are not auto-derivable from current data.

## 7. Limitations
- Component **target, direction and benchmark are now editable** in the existing KRA configuration (plan editor → component dialog, DRAFT plans only, audited). Deduction trigger fields (trigger component / detail key) are still set by migration and cloned, not edited in the UI.
- Legacy manual `CONVERTED` prospect status is not a verified conversion; `ProspectConversion` is authoritative.
- Plan v2 is a DRAFT; it is not active until Admin resolves placeholders and activates it.

## 8. Share normalisation, weights and placeholders (P6)
- **Parent weights are fixed** (3.00 / 1.50 / 1.50 / 1.00 / 1.00 / 1.00 / 1.00 = 10.00) and are not changed by editing children.
- **Child share is relative.** Effective child points = parent weight x child share / sum of the parent's shares. For Revenue: 1.00 x 0.125 / 0.500 = **0.25 points each for I15, I16, I17, I18** (the guide's 0.125 is a share, not points). Editing a child's share changes its slice of its own parent only.
- **I15-I18 common targets** are versioned per quarter (`CommonTarget`, effective from a quarter start; finalized quarters locked). The `weight` stored on a common target is the fixed 0.125 and **has no effect on scoring and is no longer editable** (the API rejects it). Scoring weight comes only from the approved plan above. Tests: `test_kpi_configuration.py`.
- **Placeholders:** a parent line flagged as placeholder (I01, I07, I08, I11, I13 on the seeded plan) blocks activation. Clearing it needs a business-owner approval reference (min length enforced) which is stored in the audit trail. Editing a child's target does not clear it.
- **Component target rules:** target must be positive (max 4 decimals); direction blank = higher is better; a benchmark needs a target; all-blank = judged against the line target (unchanged RM behaviour). Band steps themselves are edited under Scoring rules.
