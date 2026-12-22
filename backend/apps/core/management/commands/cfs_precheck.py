"""READ-ONLY pre-check before applying the 18 Oct migrations to a real database.

    python manage.py cfs_precheck [--boss-email admin@example.com]

Runs inside a READ ONLY transaction (PostgreSQL refuses any write), then rolls back. It reports:
- which of the 18 Oct migrations are applied / pending;
- the Boss candidate account (exactly one, active, holds Admin) - nothing is assigned;
- users holding role pairs that the exclusivity rule forbids (Boss / MIS pairs included);
- lead phones shared by several leads (they matter for the client mobile uniqueness);
- KRA plan versions and their status, and months still CALCULATED (not finalized);
- the company calendar and whether a working window is already configured.
It prints facts only; it never fixes anything.

Round 3 (19 Oct) additions, all read-only:
- prerequisites org 0005 and recurring 0006, and the Round 3 migrations;
- migration-history drift: applied project migrations that are not in the code, and baseline
  migrations of the code that are not applied (expected: none besides the pending list);
- objects that would make performance 0008 refuse to seed (code collisions, missing departments,
  missing KRA_BANDS v1) - only while 0008 is pending;
- members of the Boss and MIS Executive groups, and group permissions that accounts 0014 would
  remove (grants added outside migrations) - only while 0014 is pending;
- the database triggers of the baseline, and new table names that already exist;
- PostgreSQL version, row counts of the large tables, closure requests by status.

Refresh (2 Nov 2026), all read-only:
- every migration added since the 18 Oct release (accounts 0015-0020, clients 0004-0007, crm
  0003-0005, leads 0006, org 0006, performance 0011-0013, verification 0001) is listed as
  applied / pending with its batch label, and the apps `verification` and `action_center` are
  part of the migration-history comparison;
- tables and database guards (triggers) of those migrations: tables that already exist, and
  guards missing for migrations that are already applied;
- a release-readiness section: the feature flags and rule settings that change behaviour
  (counts and codes only, no secrets), the verification rules with the number of eligible
  verifiers per category, and the performance 0013 data check while that migration is pending.
Treat "pending" and "baseline gap" lines as facts about THIS code base only; the command never
decides whether a database may be migrated.

Release readiness (Package 0, Release A, Release B), read-only. The migrations performance
0014-0018 and clients 0008 are listed like the others, and a "Required protections" section checks
that each APPLIED one left its database objects in place (columns, tables, permission row,
functions, triggers, indexes - names and index definitions taken from those migrations). A missing
required migration, or a missing object of an applied one, is printed with its application and
object name and makes the command exit with an error ("NOT READY") AFTER everything is printed.
Leave Management Phase 1 (leave 0001-0004) is covered the same way: its five tables, key columns,
six permission rows, seven guard functions, ten triggers (enabled, with their function and event
type), the CHECK / UNIQUE constraints that carry the rules, the two partial unique indexes and the
four seeded leave types. Leave 0004 (the LWP carry-forward guard) is a required migration, and the
live leave_policy_version_guard() must be the version it installs (its source carries the LWP
check), so an applied 0003 without 0004 - or a migration record without the function - is NOT READY.
A migration record alone is never accepted as proof. Every required trigger (row guards and
TRUNCATE guards alike) must exist, be ENABLED (pg_trigger.tgenabled) and still be the trigger the
migration created (its function and event type); missing, disabled and changed triggers are
reported separately. Nothing is ever changed.
Leave Management Phase 2 (leave 0005, employee entitlements) is a required migration too: its table,
three permission rows, the guard function and its two triggers (enabled), the seven CHECK
constraints and the three partial unique indexes.
Leave Management Phase 3 (leave 0006, the append-only balance ledger) is a required migration
too: its table, two permission rows, the guard function and its two triggers (enabled), the ten
CHECK / UNIQUE constraints and the two partial unique indexes. A read-only RECONCILIATION check
also reports every current verified annual or manual entitlement that still has no ledger
credit (monthly entitlements are excluded until Phase 6 and are never reported); nothing is
written.
Leave Management Phase 4 (leave 0007 and notifications 0009, leave requests) is required too: its
five tables, nine permission rows (granted to nobody), two guard functions and seven triggers
(enabled), the CHECK / UNIQUE constraints and two partial unique indexes. Read-only
REQUEST-INTEGRITY checks make the run NOT READY for: a charged approved day without its
reservation, a taken charged day without its consumption, a leave-request ledger entry that no
approved request day refers to, a reserved day whose IST day has ended, a taken day whose IST day
has not ended, and a request whose status disagrees with its days. Printed as facts only: open
escalations, HR department/role mismatches, how many users hold the escalation permissions
(zero is an operational condition, a problem only while an escalation is open) and who holds
the nine new permissions (expected: nobody until the separately approved grant).
Integration release (Nov 2026) is required too: the app `insurance` (0001-0013: prospects, clients,
policies and terms, business receipts, renewal cases, client calls; the append-only / no-delete
guards on the shared insurance_block_mutation() function and the prospect protection function),
accounts 0023 (the Insurance, Insurance Manager and Loan role groups; the two insurance permissions
it grants must exist), notifications 0010 (the renewal notification kinds: a choices-only change,
the migration record is its whole evidence) and performance 0019 (Daily Progress: the remark and
the append-only day-close record with its guard and TRUNCATE guard). Same rules as above: tables,
columns, permissions, functions, enabled triggers, CHECK / UNIQUE constraints and the partial
unique index. insurance 0011 is not a trigger inventory entry: it only re-creates 0008's client
event guard when that one has been dropped by hand.
Beyond existence, the integration release is checked for MEANING (see check_integration_release):
the insurance and Daily Progress guard functions must still enforce their rules (a no-op body is
NOT READY), the Insurance / Insurance Manager / Loan groups must exist and carry every grant of
accounts 0023 (an extra grant is only reported), the insurance option seeds, the
INSURANCE_RENEWAL task category and the insurance notification kinds must be present, and the
PORTFOLIO verification rule must exist with the approved scope (Operations only).
`cfs_precheck --require-sla` (opt-in, never on by default) additionally FAILS unless the four
priority -> SLA rule mappings of configure_priority_sla (Critical 2h, High 4h, Medium 8h, Low 24h)
exist and resolve to the expected rule codes and durations. Without it the SLA state is only
printed, so the structural precheck stays usable on a database that still has the older mappings.
"""

import importlib

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

NEW_MIGRATIONS = [
    ("accounts", "0014_boss_mis_roles_and_grants"),
    ("leads", "0005_source_campaign_closure_evidence"),
    ("tasks", "0015_work_report_completion_review"),
    ("performance", "0007_policy_attributes"),
    ("performance", "0008_policy_plans_seed"),
    ("calendars", "0003_working_hours"),
    ("clients", "0001_initial"),
    ("clients", "0002_seed_client_choices"),
    ("crm", "0001_initial"),
    ("crm", "0002_seed_options"),
    ("incentives", "0001_initial"),
    ("incentives", "0002_seed_rm_incentive_draft"),
    # Round 2 (19 Oct)
    ("incentives", "0003_freeze_values_outside_draft"),
    ("performance", "0009_r08_evidence_label"),
    # Round 3 (19 Oct)
    ("tasks", "0016_history_append_only"),
    ("performance", "0010_integrity_guards"),
    ("clients", "0003_review_decision_guard"),
    # N3 (27 Oct 2026)
    ("crm", "0003_rejection_reason_constraint"),
    ("clients", "0004_rejection_reason_constraint"),
    # N5 (27 Oct 2026)
    ("crm", "0004_iap_session_decisions"),
    ("accounts", "0015_hr_iap_verification"),
    # Added since (27 Oct - 30 Oct 2026), in dependency order
    ("verification", "0001_initial"),
    ("accounts", "0016_mis_department_bound_verification"),
    ("accounts", "0017_admin_verification_rules"),
    ("accounts", "0018_admin_kyc_by_operations_only"),
    ("org", "0006_employee_date_of_leaving"),
    ("leads", "0006_lead_call_correction"),
    ("clients", "0005_client_field_presence"),
    ("crm", "0005_rm_schedule"),
    ("performance", "0011_target_override_and_acknowledgements"),
    ("performance", "0012_target_override_approval"),
    ("performance", "0013_target_override_guard_hardening"),
    ("clients", "0006_portfolio_review_workflow"),
    ("clients", "0007_admin_only_portfolio_review"),
    ("accounts", "0019_portfolio_recommend_authority"),
    ("accounts", "0020_admin_only_portfolio_review"),
    ("verification", "0002_redemption_category"),
    ("redemptions", "0001_initial"),
    ("redemptions", "0002_integrity_triggers"),
    ("redemptions", "0003_execution_integrity"),
    ("redemptions", "0004_portfolio_update_obligation"),
    ("notifications", "0007_portfolio_update_kind"),
    ("notifications", "0008_redemption_kind"),
    # Package 0, Release A and Release B (Nov 2026)
    ("performance", "0014_plan_params_digest_columns"),
    ("performance", "0015_record_kpi_business_decision_permission"),
    ("performance", "0016_plan_config_trigger_guards"),
    ("performance", "0017_target_override_end_requests"),
    ("performance", "0018_target_override_end_request_guards"),
    ("clients", "0008_one_terminal_decision_per_review"),
    # Leave Management phase 1 (Nov 2026)
    ("leave", "0001_initial"),
    ("leave", "0002_seed_leave_types"),
    ("leave", "0003_integrity_guards"),
    ("leave", "0004_lwp_carry_forward_guard"),
    # Leave Management phase 2 (Nov 2026): employee entitlements
    ("leave", "0005_employee_entitlements"),
    # Leave Management phase 3 (Nov 2026): the append-only balance ledger
    ("leave", "0006_leave_ledger"),
    # Leave Management phase 4 (Nov 2026): leave requests (+ the notification link)
    ("leave", "0007_leave_requests"),
    ("notifications", "0009_leave_requests"),
    # Portfolio redesign phase 1 (Nov 2026): the Product Master. REQUIRED like Leave (see
    # REQUIRED_MIGRATIONS): a database without them is NOT READY even while both flags are OFF.
    ("portfolio_changes", "0001_initial"),
    ("portfolio_changes", "0002_integrity_triggers"),
    ("verification", "0003_portfolio_category"),
    ("accounts", "0021_manage_products_permission"),
    # Portfolio holdings baseline, Phase 2A (Nov 2026): the snapshot foundation. REQUIRED, flags
    # OFF or not.
    ("portfolio_holdings", "0001_initial"),
    ("portfolio_holdings", "0002_integrity_triggers"),
    ("accounts", "0022_portfolio_holdings_permissions"),
    # Portfolio Phase 1 + 2A completion batch (Nov 2026): forward migrations of the two apps, in the
    # frozen graph order. REQUIRED like the others.
    ("portfolio_changes", "0003_product_admin_only_guard"),
    ("portfolio_changes", "0004_product_category_active_guard"),
    ("portfolio_holdings", "0003_baseline_without_pilot_requirement"),
    ("portfolio_holdings", "0004_snapshot_digest_versioning"),
    ("portfolio_holdings", "0005_authorship_independence_mandate_ownership"),
    # Portfolio Package 2 (Nov 2026): verified holdings, the opening ledger, the SIP mandate master,
    # verified zero and the atomic posting. REQUIRED like the others.
    ("portfolio_holdings", "0006_positions_ledger"),
    ("portfolio_holdings", "0007_sip_mandate_master"),
    ("portfolio_holdings", "0008_verified_zero_and_atomic_posting"),
    # Portfolio Package 3 (Nov 2026): execution ledger entries, the review sections, Operations
    # tasks, independent review, escalation, mandate tasks and their database rules. REQUIRED.
    ("portfolio_holdings", "0009_execution_ledger_entries"),
    ("portfolio_changes", "0005_product_change_models"),
    ("portfolio_changes", "0006_product_change_guards"),
    # Package 3 follow-up (Nov 2026): a sanctioned loan is its own value kind; a SIP posts no
    # holding
    ("portfolio_holdings", "0010_loan_sanctioned_value_kind"),
    ("portfolio_changes", "0007_sip_and_sanction_posting"),
    # Package 3 follow-up: redemption / exit and SIP stop as actions of the review
    ("portfolio_changes", "0008_redemption_and_sip_stop_actions"),
    # Package 3: a rebaseline waits for pending Operations tasks; Accept All checks the baseline
    ("portfolio_changes", "0009_rebaseline_safeguard"),
    # Package 3: cancellation and retry of Operations tasks, strictly positive amounts
    ("portfolio_changes", "0010_cancellation_retry_and_positive_amounts"),
    # Package 3: the NO_ELIGIBLE_EXECUTOR escalation of an approved task nobody can execute
    ("portfolio_changes", "0011_task_escalation_no_eligible_executor"),
    # Package 4 (Nov 2026): the quarterly Portfolio Review Completion (report only): the
    # quarter-start
    # assignment snapshot, its clients and the append-only result. REQUIRED like the others.
    ("portfolio_review_kra", "0001_quarterly_review_completion"),
    ("portfolio_review_kra", "0002_result_percentage_integrity"),
    ("portfolio_review_kra", "0003_evidence_resolution"),
    # Integration release (Nov 2026): Insurance (new app), the Insurance / Insurance Manager / Loan
    # roles, the insurance notification kinds and Daily Progress. REQUIRED like the others.
    ("insurance", "0001_initial"),
    ("insurance", "0002_seed_other_options"),
    ("insurance", "0003_integrity_triggers"),
    ("insurance", "0004_add_insurance_contact"),
    ("insurance", "0005_insurancefollowup"),
    ("insurance", "0006_insurancesecurityapproval"),
    ("insurance", "0007_insuranceclient_insuranceclientevent_and_more"),
    ("insurance", "0008_client_policy_guards"),
    ("insurance", "0009_business_receipt_and_type_details"),
    ("insurance", "0010_seed_life_motor_fire_types"),
    ("insurance", "0011_client_event_append_only_guard"),
    ("insurance", "0012_renewal_cases"),
    ("insurance", "0013_insurance_client_call"),
    ("accounts", "0023_insurance_and_loan_roles"),
    ("notifications", "0010_insurance_renewal_kinds"),
    ("performance", "0019_daily_progress"),
    # Insurance Manager role-grant maker-checker (accounts 0024, one new table). REQUIRED too.
    ("accounts", "0024_role_grant_requests"),
    # RM Add Client: wider lead source code, the intake / proof tables and their database rules,
    # and the one role grant. All three are REQUIRED too (the lead list and R10 read the tables).
    ("leads", "0007_internal_entry_source"),
    ("clients", "0009_client_intake"),
    ("accounts", "0025_rm_add_client_permission"),
    # CRM deferred-check intake (one new table and its guards). REQUIRED too.
    ("crm", "0006_transaction_intake"),
    # Insurance work and verified CRM identity links: two notification kinds, three new tables
    # with their guards, then the work items for existing business. REQUIRED too.
    ("notifications", "0011_insurance_work_kinds"),
    ("insurance", "0014_crm_identity_work"),
    ("insurance", "0015_crm_identity_work_backfill"),
    ("insurance", "0016_crm_link_reuse_and_access"),
    ("insurance", "0017_work_sweep_cursor"),
    # Role governance (HR / Admin grants, Boss retired): REQUIRED too, after the Insurance work.
    # The performance state change comes first: accounts 0030 depends on it.
    ("performance", "0020_hr_permission_descriptions"),
    ("accounts", "0030_role_governance_reconciliation"),
    ("accounts", "0031_retire_boss_legacy_grants"),
    # CFS ONE (Dec 2026): conversion log, separate renewal date, Insurance KPI matrix draft plan
    ("insurance", "0014_prospect_conversion_and_renewal_date"),
    ("insurance", "0015_term_renewal_due"),
    ("insurance", "0016_seed_kpi_matrix_plan"),
    # Joins the Insurance work chain (0014-0017) and CFS ONE (0014-0016): the insurance leaf.
    ("insurance", "0018_merge_20261215_0851"),
    # 19 Dec 2026: data-only; takes the retired "Work" insurance type out of the selectable options.
    ("insurance", "0019_insurance_type_set_health_general_life_other"),
]
ROUND_OF = {  # label printed next to each new migration
    ("incentives", "0003_freeze_values_outside_draft"): "Round 2",
    ("performance", "0009_r08_evidence_label"): "Round 2",
    ("tasks", "0016_history_append_only"): "Round 3",
    ("performance", "0010_integrity_guards"): "Round 3",
    ("clients", "0003_review_decision_guard"): "Round 3",
    ("crm", "0003_rejection_reason_constraint"): "N3",
    ("clients", "0004_rejection_reason_constraint"): "N3",
    ("crm", "0004_iap_session_decisions"): "N5",
    ("accounts", "0015_hr_iap_verification"): "N5",
    ("verification", "0001_initial"): "P2",
    ("accounts", "0016_mis_department_bound_verification"): "P1",
    ("accounts", "0017_admin_verification_rules"): "P2",
    ("accounts", "0018_admin_kyc_by_operations_only"): "K1",
    ("org", "0006_employee_date_of_leaving"): "Item D",
    ("leads", "0006_lead_call_correction"): "Item I",
    ("clients", "0005_client_field_presence"): "R16",
    ("crm", "0005_rm_schedule"): "P3/P4",
    ("performance", "0011_target_override_and_acknowledgements"): "KRA targets",
    ("performance", "0012_target_override_approval"): "KRA targets",
    ("performance", "0013_target_override_guard_hardening"): "Release A",
    ("clients", "0006_portfolio_review_workflow"): "Release B",
    ("clients", "0007_admin_only_portfolio_review"): "Release B",
    ("accounts", "0019_portfolio_recommend_authority"): "Release B",
    ("accounts", "0020_admin_only_portfolio_review"): "Release B",
    ("verification", "0002_redemption_category"): "Redemption",
    ("redemptions", "0001_initial"): "Redemption",
    ("redemptions", "0002_integrity_triggers"): "Redemption",
    ("redemptions", "0003_execution_integrity"): "Redemption",
    ("redemptions", "0004_portfolio_update_obligation"): "Redemption phase 5",
    ("notifications", "0007_portfolio_update_kind"): "Redemption phase 5",
    ("notifications", "0008_redemption_kind"): "Redemption phase 5",
    ("performance", "0014_plan_params_digest_columns"): "Package 0",
    ("performance", "0015_record_kpi_business_decision_permission"): "Package 0",
    ("performance", "0016_plan_config_trigger_guards"): "Package 0",
    ("performance", "0017_target_override_end_requests"): "Release A",
    ("performance", "0018_target_override_end_request_guards"): "Release A",
    ("clients", "0008_one_terminal_decision_per_review"): "Release B",
    ("leave", "0001_initial"): "Leave Phase 1",
    ("leave", "0002_seed_leave_types"): "Leave Phase 1",
    ("leave", "0003_integrity_guards"): "Leave Phase 1",
    ("leave", "0004_lwp_carry_forward_guard"): "Leave Phase 1",
    ("leave", "0005_employee_entitlements"): "Leave Phase 2",
    ("leave", "0006_leave_ledger"): "Leave Phase 3",
    ("leave", "0007_leave_requests"): "Leave Phase 4",
    ("notifications", "0009_leave_requests"): "Leave Phase 4",
    ("portfolio_changes", "0001_initial"): "Portfolio phase 1",
    ("portfolio_changes", "0002_integrity_triggers"): "Portfolio phase 1",
    ("verification", "0003_portfolio_category"): "Portfolio phase 1",
    ("accounts", "0021_manage_products_permission"): "Portfolio phase 1",
    ("portfolio_holdings", "0001_initial"): "Portfolio holdings 2A",
    ("portfolio_holdings", "0002_integrity_triggers"): "Portfolio holdings 2A",
    ("accounts", "0022_portfolio_holdings_permissions"): "Portfolio holdings 2A",
    ("portfolio_changes", "0003_product_admin_only_guard"): "Portfolio phase 1",
    ("portfolio_changes", "0004_product_category_active_guard"): "Portfolio phase 1",
    ("portfolio_holdings", "0003_baseline_without_pilot_requirement"): "Portfolio holdings 2A",
    ("portfolio_holdings", "0004_snapshot_digest_versioning"): "Portfolio holdings 2A",
    (
        "portfolio_holdings",
        "0005_authorship_independence_mandate_ownership",
    ): "Portfolio holdings 2A",
    ("portfolio_holdings", "0006_positions_ledger"): "Portfolio package 2",
    ("portfolio_holdings", "0007_sip_mandate_master"): "Portfolio package 2",
    ("portfolio_holdings", "0008_verified_zero_and_atomic_posting"): "Portfolio package 2",
    ("portfolio_holdings", "0009_execution_ledger_entries"): "Portfolio package 3",
    ("portfolio_changes", "0005_product_change_models"): "Portfolio package 3",
    ("portfolio_changes", "0006_product_change_guards"): "Portfolio package 3",
    ("portfolio_holdings", "0010_loan_sanctioned_value_kind"): "Portfolio package 3",
    ("portfolio_changes", "0007_sip_and_sanction_posting"): "Portfolio package 3",
    ("portfolio_changes", "0008_redemption_and_sip_stop_actions"): "Portfolio package 3",
    ("portfolio_changes", "0009_rebaseline_safeguard"): "Portfolio package 3",
    ("portfolio_changes", "0010_cancellation_retry_and_positive_amounts"): "Portfolio package 3",
    ("portfolio_changes", "0011_task_escalation_no_eligible_executor"): "Portfolio package 3",
    ("portfolio_review_kra", "0001_quarterly_review_completion"): "Portfolio package 4",
    ("portfolio_review_kra", "0002_result_percentage_integrity"): "Portfolio package 4",
    ("portfolio_review_kra", "0003_evidence_resolution"): "Portfolio package 4",
    ("insurance", "0001_initial"): "Insurance",
    ("insurance", "0002_seed_other_options"): "Insurance",
    ("insurance", "0003_integrity_triggers"): "Insurance",
    ("insurance", "0004_add_insurance_contact"): "Insurance",
    ("insurance", "0005_insurancefollowup"): "Insurance",
    ("insurance", "0006_insurancesecurityapproval"): "Insurance",
    ("insurance", "0007_insuranceclient_insuranceclientevent_and_more"): "Insurance",
    ("insurance", "0008_client_policy_guards"): "Insurance",
    ("insurance", "0009_business_receipt_and_type_details"): "Insurance",
    ("insurance", "0010_seed_life_motor_fire_types"): "Insurance",
    ("insurance", "0011_client_event_append_only_guard"): "Insurance",
    ("insurance", "0012_renewal_cases"): "Insurance",
    ("insurance", "0013_insurance_client_call"): "Insurance",
    ("accounts", "0023_insurance_and_loan_roles"): "Insurance",
    ("notifications", "0010_insurance_renewal_kinds"): "Insurance",
    ("performance", "0019_daily_progress"): "Daily Progress",
    ("insurance", "0014_prospect_conversion_and_renewal_date"): "Insurance",
    ("insurance", "0015_term_renewal_due"): "Insurance",
    ("insurance", "0016_seed_kpi_matrix_plan"): "Insurance",
    ("insurance", "0018_merge_20261215_0851"): "Insurance",
    ("insurance", "0019_insurance_type_set_health_general_life_other"): "Insurance types and grace",
    ("accounts", "0024_role_grant_requests"): "Insurance Manager approval",
    ("leads", "0007_internal_entry_source"): "RM Add Client",
    ("clients", "0009_client_intake"): "RM Add Client",
    ("accounts", "0025_rm_add_client_permission"): "RM Add Client",
    ("performance", "0020_hr_permission_descriptions"): "Role governance",
    ("accounts", "0030_role_governance_reconciliation"): "Role governance",
    ("accounts", "0031_retire_boss_legacy_grants"): "Role governance",
    ("crm", "0006_transaction_intake"): "CRM deferred-check intake",
    ("notifications", "0011_insurance_work_kinds"): "Insurance work",
    ("insurance", "0014_crm_identity_work"): "Insurance work",
    ("insurance", "0015_crm_identity_work_backfill"): "Insurance work",
    ("insurance", "0016_crm_link_reuse_and_access"): "Insurance work",
    ("insurance", "0017_work_sweep_cursor"): "Insurance work",
}
# N3 (27 Oct 2026): rows that would make a new CHECK constraint refuse to migrate (read-only).
N3_CONSTRAINT_PRECHECKS = (
    (
        "crm 0003: rejected transactions without a note",
        "SELECT count(*) FROM crm_business_transaction "
        "WHERE status = 'REJECTED' AND decision_note = ''",
    ),
    (
        "clients 0004: rejected portfolio reviews without remarks",
        "SELECT count(*) FROM clients_portfolio_review "
        "WHERE status = 'REJECTED' AND decision_remarks = ''",
    ),
)
PREVIOUS = [
    ("accounts", "0013_rm_dme_task_permissions"),
    ("leads", "0004_closure_request"),
    ("tasks", "0014_view_own_tasks_permission"),
    ("performance", "0006_kra_review_fields"),
    ("calendars", "0002_seed_company_calendar"),
    # Round 3: real dependencies of the new migrations that were missing from the list
    ("org", "0005_seed_digital_marketing_department"),
    ("recurring", "0006_view_own_responsibilities_permission"),
]
PROJECT_APPS = (
    "accounts",
    "action_center",
    "audit",
    "calendars",
    "clients",
    "command_center",
    "core",
    "crm",
    "incentives",
    "insurance",
    "leads",
    "leave",
    "notifications",
    "org",
    "overdue",
    "performance",
    "portfolio_changes",
    "portfolio_holdings",
    "portfolio_review_kra",
    "realtime",
    "recurring",
    "redemptions",
    "sla",
    "tasks",
    "verification",
)
BASELINE_TRIGGERS = (
    "audit_log_no_truncate",
    "audit_log_no_update_delete",
    "leads_call_append_only",
    "leads_closure_request_guard",
    "leads_closure_request_no_truncate",
    "leads_event_append_only",
    "leads_lead_protect",
    "leads_original_source_write_once",
)
NEW_TABLES = (
    "tasks_work_report",
    "tasks_completion_review",
    "performance_kpi_actual_entry",
    "performance_review_note",
    "performance_plan_family",
    "incentives_plan",
    "incentives_slab",
    "incentives_minimum",
    "incentives_statement",
    "incentives_payment",
    "clients_client",
    "clients_choice",
    "clients_assignment",
    "clients_conversion",
    "clients_event",
    "clients_portfolio_value",
    "clients_portfolio_change",
    "clients_portfolio_review",
    "clients_portfolio_snapshot_value",
    "clients_mobile_override",
    "clients_id_counter",
    "crm_activity",
    "crm_opportunity",
    "crm_opportunity_stage_change",
    "crm_opportunity_event",
    "crm_opportunity_proposal",
    "crm_call_link",
    "crm_iap_engagement",
    "crm_iap_step_change",
    "crm_iap_session",
    "crm_business_transaction",
    "crm_product_category",
    "crm_activity_kind",
    # added since the 18 Oct release
    "crm_iap_session_decision",
    "crm_appointment",
    "crm_iap_scheduled_session",
    "clients_field_presence",
    "clients_portfolio_review_revision",
    "clients_portfolio_proposal_line",
    "clients_portfolio_review_decision",
    "performance_target_override",
    "performance_month_acknowledgement",
    "leads_call_correction",
    "clients_intake",
    "clients_intake_proof",
    "crm_transaction_intake",
    "insurance_work_item",
    "insurance_crm_link",
    "insurance_work_event",
    "verification_rule",
    "verification_assignment",
    "redemptions_request",
    "redemptions_execution",
    "redemptions_request_event",
    "redemptions_execution_event",
    "redemptions_pu_obligation",
    "redemptions_pu_item",
    "redemptions_pu_declaration",
    "redemptions_pu_event",
    "portfolio_changes_product",
    "portfolio_changes_product_event",
    "portfolio_holdings_pilot_client",
    "portfolio_holdings_import_batch",
    "portfolio_holdings_snapshot",
    "portfolio_holdings_snapshot_line",
    "portfolio_holdings_snapshot_lot",
    "portfolio_holdings_snapshot_mandate",
    "portfolio_holdings_snapshot_evidence",
    "portfolio_holdings_snapshot_event",
    "portfolio_holdings_content_event",
    "portfolio_holdings_mandate_owner",
    "portfolio_holdings_legacy_provenance",
    "insurance_option",
    "insurance_prospect",
    "insurance_prospect_event",
    "insurance_contact",
    "insurance_follow_up",
    "insurance_security_approval",
    "insurance_company",
    "insurance_client",
    "insurance_client_event",
    "insurance_client_call",
    "insurance_prospect_conversion",
    "insurance_policy",
    "insurance_policy_term",
    "insurance_policy_event",
    "insurance_business_receipt",
    "insurance_renewal_case",
    "insurance_renewal_case_event",
    "insurance_renewal_follow_up",
    "insurance_renewal_reminder",
    "performance_daily_progress_record",
    "performance_daily_progress_remark",
    "accounts_role_grant_request",
)
# Database guards created by the newer migrations -> the migration that creates each. Reported as
# missing only once that migration is applied (most *_no_truncate guards are not listed: the test
# suite disables them on purpose and they add no information to a release check; the two Portfolio
# TRUNCATE guards are listed because their migration is required and protects an audit trail).
NEW_TRIGGERS = {
    "crm_iap_session_decision_no_change": ("crm", "0004_iap_session_decisions"),
    "clients_field_presence_no_change": ("clients", "0005_client_field_presence"),
    "clients_portfolio_revision_guard": ("clients", "0006_portfolio_review_workflow"),
    "clients_portfolio_proposal_line_guard": ("clients", "0006_portfolio_review_workflow"),
    "clients_portfolio_decision_guard": ("clients", "0006_portfolio_review_workflow"),
    "leads_call_correction_append_only": ("leads", "0006_lead_call_correction"),
    "performance_target_override_guard": (
        "performance",
        "0011_target_override_and_acknowledgements",
    ),
    "performance_month_ack_append_only": (
        "performance",
        "0011_target_override_and_acknowledgements",
    ),
    "verification_assignment_no_delete": ("verification", "0001_initial"),
    "redemptions_request_guard": ("redemptions", "0002_integrity_triggers"),
    "redemptions_execution_guard": ("redemptions", "0002_integrity_triggers"),
    "redemptions_request_event_no_change": ("redemptions", "0002_integrity_triggers"),
    "redemptions_execution_event_no_change": ("redemptions", "0002_integrity_triggers"),
    "redemptions_execution_event_link": ("redemptions", "0003_execution_integrity"),
    "redemptions_execution_independence": ("redemptions", "0003_execution_integrity"),
    "redemptions_request_independence": ("redemptions", "0003_execution_integrity"),
    "redemptions_pu_obligation_guard": ("redemptions", "0004_portfolio_update_obligation"),
    "redemptions_pu_item_guard": ("redemptions", "0004_portfolio_update_obligation"),
    "redemptions_pu_declaration_guard": ("redemptions", "0004_portfolio_update_obligation"),
    "redemptions_pu_event_no_change": ("redemptions", "0004_portfolio_update_obligation"),
    "portfolio_changes_product_guard": ("portfolio_changes", "0002_integrity_triggers"),
    "portfolio_changes_product_event_writer": ("portfolio_changes", "0002_integrity_triggers"),
    "portfolio_changes_product_event_guard": ("portfolio_changes", "0002_integrity_triggers"),
    "portfolio_changes_product_no_truncate": ("portfolio_changes", "0002_integrity_triggers"),
    "portfolio_changes_product_event_no_truncate": ("portfolio_changes", "0002_integrity_triggers"),
}

# --- Package 0 / Release A / Release B: required migrations and the objects they leave behind ---
# Every name below is taken from the migration that creates it (see the comment on each group).
# A group is checked only when its migration is APPLIED (a missing migration is reported on its
# own); an applied migration whose objects are absent is NOT ready.
P0_COLUMNS = "performance", "0014_plan_params_digest_columns"
P0_PERMISSION = "performance", "0015_record_kpi_business_decision_permission"
P0_TRIGGERS = "performance", "0016_plan_config_trigger_guards"
RA_TABLE = "performance", "0017_target_override_end_requests"
RA_GUARDS = "performance", "0018_target_override_end_request_guards"
RB_INDEX = "clients", "0008_one_terminal_decision_per_review"
# Earlier migrations of the same releases whose triggers are part of the protection. They are not
# separately REQUIRED (0017 / 0008 depend on them, so a database without them is NOT READY anyway,
# and a pending one keeps being reported as pending like before), but once APPLIED their triggers
# and functions must be in place.
RA_OVERRIDE = "performance", "0013_target_override_guard_hardening"
RB_WORKFLOW = "clients", "0006_portfolio_review_workflow"

LV_INITIAL = "leave", "0001_initial"
LV_SEED = "leave", "0002_seed_leave_types"
LV_GUARDS = "leave", "0003_integrity_guards"
LV_LWP = "leave", "0004_lwp_carry_forward_guard"
LV_ENT = "leave", "0005_employee_entitlements"
LV_LEDGER = "leave", "0006_leave_ledger"
LV_REQUEST = "leave", "0007_leave_requests"
NF_LEAVE = "notifications", "0009_leave_requests"
# Portfolio redesign phase 1: names taken from the migration files
PF_INITIAL = "portfolio_changes", "0001_initial"
PF_TRIGGERS = "portfolio_changes", "0002_integrity_triggers"
PF_CATEGORY = "verification", "0003_portfolio_category"
PF_PERMISSION = "accounts", "0021_manage_products_permission"
# Portfolio holdings baseline, Phase 2A: names taken from the migration files
PH_INITIAL = "portfolio_holdings", "0001_initial"
PH_TRIGGERS = "portfolio_holdings", "0002_integrity_triggers"
PH_PERMISSION = "accounts", "0022_portfolio_holdings_permissions"
# the completion batch (Nov 2026): names taken from the migration files
PF_ADMIN = "portfolio_changes", "0003_product_admin_only_guard"
PF_CATEGORY_GUARD = "portfolio_changes", "0004_product_category_active_guard"
PH_NO_PILOT = "portfolio_holdings", "0003_baseline_without_pilot_requirement"
PH_DIGEST = "portfolio_holdings", "0004_snapshot_digest_versioning"
PH_AUTHORSHIP = "portfolio_holdings", "0005_authorship_independence_mandate_ownership"
PH_AUTHORSHIP_TABLES = (
    "portfolio_holdings_content_event",
    "portfolio_holdings_mandate_owner",
    "portfolio_holdings_legacy_provenance",
)
# Package 2: names taken from the migration files
PH_LEDGER = "portfolio_holdings", "0006_positions_ledger"
PH_SIP = "portfolio_holdings", "0007_sip_mandate_master"
PH_POSTING = "portfolio_holdings", "0008_verified_zero_and_atomic_posting"
PH_LEDGER_TABLES = (
    "portfolio_holdings_position",
    "portfolio_holdings_ledger_entry",
    "portfolio_holdings_posting",
)
PH_SIP_TABLES = ("portfolio_holdings_sip_mandate", "portfolio_holdings_sip_movement")
# Package 3
PH_EXEC = "portfolio_holdings", "0009_execution_ledger_entries"
PC_MODELS = "portfolio_changes", "0005_product_change_models"
PC_GUARDS = "portfolio_changes", "0006_product_change_guards"
PH_SANCTION = "portfolio_holdings", "0010_loan_sanctioned_value_kind"
PC_SIP = "portfolio_changes", "0007_sip_and_sanction_posting"
PC_ACTIONS = "portfolio_changes", "0008_redemption_and_sip_stop_actions"
PC_REBASE = "portfolio_changes", "0009_rebaseline_safeguard"
PC_CANCEL = "portfolio_changes", "0010_cancellation_retry_and_positive_amounts"
PC_ESCALATE = "portfolio_changes", "0011_task_escalation_no_eligible_executor"
PR_KRA = "portfolio_review_kra", "0001_quarterly_review_completion"
PR_KRA_PERCENTAGE = "portfolio_review_kra", "0002_result_percentage_integrity"
PR_KRA_RESOLUTION = "portfolio_review_kra", "0003_evidence_resolution"
PR_KRA_TABLES = ("prkra_snapshot", "prkra_snapshot_client", "prkra_result")
# Integration release (Nov 2026): names taken from the migration files
INS_INITIAL = "insurance", "0001_initial"
INS_SEED = "insurance", "0002_seed_other_options"
INS_TRIGGERS = "insurance", "0003_integrity_triggers"
INS_CONTACT = "insurance", "0004_add_insurance_contact"
INS_FOLLOWUP = "insurance", "0005_insurancefollowup"
INS_APPROVAL = "insurance", "0006_insurancesecurityapproval"
INS_CLIENT = "insurance", "0007_insuranceclient_insuranceclientevent_and_more"
INS_GUARDS = "insurance", "0008_client_policy_guards"
INS_RECEIPT = "insurance", "0009_business_receipt_and_type_details"
INS_TYPES = "insurance", "0010_seed_life_motor_fire_types"
INS_EVENT_GUARD = "insurance", "0011_client_event_append_only_guard"
INS_RENEWAL = "insurance", "0012_renewal_cases"
INS_CALL = "insurance", "0013_insurance_client_call"
INS_CONVERSION = "insurance", "0014_prospect_conversion_and_renewal_date"
INS_RENEWAL_DUE = "insurance", "0015_term_renewal_due"
INS_KPI_PLAN = "insurance", "0016_seed_kpi_matrix_plan"
INS_MERGE = "insurance", "0018_merge_20261215_0851"
INS_NO_WORK = "insurance", "0019_insurance_type_set_health_general_life_other"
INS_ROLES = "accounts", "0023_insurance_and_loan_roles"
INS_NOTIFICATION = "notifications", "0010_insurance_renewal_kinds"
DAILY_PROGRESS = "performance", "0019_daily_progress"
# Recreates the two daily-progress guard functions (same bodies as 0019) where they were lost.
DAILY_REPAIR = "performance", "0022_repair_daily_progress_schema"
ROLE_GRANT = "accounts", "0024_role_grant_requests"
CI_SOURCE = "leads", "0007_internal_entry_source"
CI_INTAKE = "clients", "0009_client_intake"
CI_GRANT = "accounts", "0025_rm_add_client_permission"
RG_PERF = "performance", "0020_hr_permission_descriptions"
RG_GRANTS = "accounts", "0030_role_governance_reconciliation"
RG_BOSS = "accounts", "0031_retire_boss_legacy_grants"
CI_TABLES = ("clients_intake", "clients_intake_proof")
CRM_INTAKE = "crm", "0006_transaction_intake"
IW_NOTICE = "notifications", "0011_insurance_work_kinds"
IW_SCHEMA = "insurance", "0014_crm_identity_work"
IW_BACKFILL = "insurance", "0015_crm_identity_work_backfill"
IW_REUSE = "insurance", "0016_crm_link_reuse_and_access"
IW_CURSOR = "insurance", "0017_work_sweep_cursor"
IW_TABLES = ("insurance_work_item", "insurance_crm_link", "insurance_work_event")
PC_TABLES = (
    "portfolio_changes_line",
    "portfolio_changes_task",
    "portfolio_changes_event",
    "portfolio_changes_exec_review",
    "portfolio_changes_escalation",
    "portfolio_changes_mandate_task",
)
PH_TABLES = (
    "portfolio_holdings_pilot_client",
    "portfolio_holdings_import_batch",
    "portfolio_holdings_snapshot",
    "portfolio_holdings_snapshot_line",
    "portfolio_holdings_snapshot_lot",
    "portfolio_holdings_snapshot_mandate",
    "portfolio_holdings_snapshot_evidence",
    "portfolio_holdings_snapshot_event",
)
PH_GUARDS = (  # the non-TRUNCATE protection triggers of migration 0002
    "portfolio_holdings_snapshot_guard",
    "portfolio_holdings_snapshot_event_writer",
    "portfolio_holdings_snapshot_completeness",
    "portfolio_holdings_snapshot_event_guard",
    "portfolio_holdings_line_guard",
    "portfolio_holdings_lot_guard",
    "portfolio_holdings_mandate_guard",
    "portfolio_holdings_evidence_guard",
    "portfolio_holdings_pilot_guard",
    "portfolio_holdings_import_batch_no_delete",
)
# every protection trigger of the new tables, TRUNCATE guards included, is reported once its
# migration is applied
NEW_TRIGGERS.update(
    {
        **{name: PH_TRIGGERS for name in PH_GUARDS},
        **{f"{table}_no_truncate": PH_TRIGGERS for table in PH_TABLES},
        # the completion batch: the category INSERT guard, the two authorship / ownership guards
        # and their TRUNCATE guards
        "portfolio_changes_product_category_active": PF_CATEGORY_GUARD,
        "portfolio_holdings_content_event_guard": PH_AUTHORSHIP,
        "portfolio_holdings_mandate_owner_guard": PH_AUTHORSHIP,
        "portfolio_holdings_legacy_provenance_guard": PH_AUTHORSHIP,
        "portfolio_holdings_one_verified": PH_AUTHORSHIP,
        **{f"{table}_no_truncate": PH_AUTHORSHIP for table in PH_AUTHORSHIP_TABLES},
        # Package 2: the ledger, position, lot, posting and SIP guards, the atomic-posting triggers
        # and the TRUNCATE guards of the six new tables
        "portfolio_holdings_ledger_guard": PH_LEDGER,
        "portfolio_holdings_position_guard": PH_LEDGER,
        "portfolio_holdings_posting_guard": PH_LEDGER,
        **{f"{table}_no_truncate": PH_LEDGER for table in PH_LEDGER_TABLES},
        "portfolio_holdings_sip_movement_guard": PH_SIP,
        "portfolio_holdings_sip_mandate_guard": PH_SIP,
        **{f"{table}_no_truncate": PH_SIP for table in PH_SIP_TABLES},
        "portfolio_holdings_snapshot_post": PH_POSTING,
        "portfolio_holdings_posting_check": PH_POSTING,
        # Package 3: the product-change guards, the execution posting and the TRUNCATE guards
        "portfolio_changes_line_guard": PC_GUARDS,
        "portfolio_changes_task_guard": PC_GUARDS,
        "portfolio_changes_post_execution": PC_GUARDS,
        "portfolio_changes_task_review_check": PC_GUARDS,
        "portfolio_changes_review_guard": PC_GUARDS,
        "portfolio_changes_escalation_guard": PC_GUARDS,
        "portfolio_changes_mandate_guard": PC_GUARDS,
        "portfolio_changes_event_guard": PC_GUARDS,
        **{f"{table}_no_truncate": PC_GUARDS for table in PC_TABLES},
        "portfolio_changes_cancellation_guard": PC_CANCEL,
        "portfolio_changes_cancellation_no_truncate": PC_CANCEL,
        # Package 4: the quarterly completion snapshot / result guards and their TRUNCATE guards
        "prkra_snapshot_guard": PR_KRA,
        "prkra_snapshot_complete": PR_KRA,
        "prkra_snapshot_client_guard": PR_KRA,
        "prkra_result_guard": PR_KRA,
        **{f"{table}_no_truncate": PR_KRA for table in PR_KRA_TABLES},
        "prkra_resolution_guard": PR_KRA_RESOLUTION,
        "prkra_resolution_no_truncate": PR_KRA_RESOLUTION,
    }
)

REQUIRED_MIGRATIONS = (
    P0_COLUMNS,
    P0_PERMISSION,
    P0_TRIGGERS,
    RA_TABLE,
    RA_GUARDS,
    RB_INDEX,
    LV_INITIAL,
    LV_SEED,
    LV_GUARDS,
    LV_LWP,
    LV_ENT,
    LV_LEDGER,
    LV_REQUEST,
    NF_LEAVE,
    PF_INITIAL,
    PF_TRIGGERS,
    PF_CATEGORY,
    PF_PERMISSION,
    PH_INITIAL,
    PH_TRIGGERS,
    PH_PERMISSION,
    PF_ADMIN,
    PF_CATEGORY_GUARD,
    PH_NO_PILOT,
    PH_DIGEST,
    PH_AUTHORSHIP,
    PH_LEDGER,
    PH_SIP,
    PH_POSTING,
    PH_EXEC,
    PC_MODELS,
    PC_GUARDS,
    PH_SANCTION,
    PC_SIP,
    PC_ACTIONS,
    PC_REBASE,
    PC_CANCEL,
    PC_ESCALATE,
    PR_KRA,
    PR_KRA_PERCENTAGE,
    PR_KRA_RESOLUTION,
    INS_INITIAL,
    INS_SEED,
    INS_TRIGGERS,
    INS_CONTACT,
    INS_FOLLOWUP,
    INS_APPROVAL,
    INS_CLIENT,
    INS_GUARDS,
    INS_RECEIPT,
    INS_TYPES,
    INS_EVENT_GUARD,
    INS_RENEWAL,
    INS_CALL,
    INS_CONVERSION,
    INS_RENEWAL_DUE,
    INS_KPI_PLAN,
    INS_ROLES,
    INS_NOTIFICATION,
    DAILY_PROGRESS,
    ROLE_GRANT,
    CI_SOURCE,
    CI_INTAKE,
    CI_GRANT,
    CRM_INTAKE,
    IW_NOTICE,
    IW_SCHEMA,
    IW_BACKFILL,
    IW_REUSE,
    IW_CURSOR,
    RG_PERF,
    RG_GRANTS,
    RG_BOSS,
    INS_MERGE,
    INS_NO_WORK,
)
CHECKED_WHEN_APPLIED = (RA_OVERRIDE, RB_WORKFLOW, *REQUIRED_MIGRATIONS)

# (table, column) per migration. 0014: four additive columns; 0017: the override binding columns
# and the end-request columns the guards and the one-pending index rely on.
REQUIRED_COLUMNS = {
    P0_COLUMNS: (
        ("performance_weight_version", "params_digest"),
        ("performance_weight_version", "params_manifest"),
        ("performance_kpi_weight", "metric_params"),
        ("performance_kpi_weight", "params_digest"),
    ),
    RA_TABLE: (
        ("performance_target_override", "plan_version_id"),
        ("performance_target_override", "bound_target_basis"),
        ("performance_target_override_end_request", "override_id"),
        ("performance_target_override_end_request", "status"),
    ),
    # leave 0001: the columns the guards, the maker-checker rule and the snapshots rely on
    LV_INITIAL: (
        ("leave_type", "generates_balance"),
        ("leave_policy_version", "effective_from"),
        ("leave_policy_version", "editor_ids"),
        ("leave_policy_version", "activated_by_id"),
        ("leave_policy_version", "params_digest"),
        ("leave_year_config", "params_digest"),
        ("leave_calendar_snapshot", "digest"),
        ("leave_working_day_snapshot", "calendar_snapshot_id"),
        ("leave_working_day_snapshot", "supersedes_id"),
        ("leave_working_day_snapshot", "digest"),
    ),
}
REQUIRED_COLUMNS.update(
    {
        # leave 0007: the columns the request guards and the integrity checks rely on
        LV_REQUEST: (
            ("leave_request", "employee_id"),
            ("leave_request", "status"),
            ("leave_request", "version"),
            ("leave_request", "client_key"),
            ("leave_request", "decided_by_id"),
            ("leave_request", "applicant_category"),
            ("leave_request", "notice_policy_digest"),
            ("leave_request_day", "request_id"),
            ("leave_request_day", "employee_id"),
            ("leave_request_day", "leave_date"),
            ("leave_request_day", "slot"),
            ("leave_request_day", "charge_days"),
            ("leave_request_day", "status"),
            ("leave_request_day", "reserve_entry_id"),
            ("leave_request_day", "consume_entry_id"),
            ("leave_request_day", "release_entry_id"),
            ("leave_request_day", "policy_digest"),
            ("leave_request_event", "request_id"),
            ("leave_request_event", "event_key"),
            ("leave_escalation", "request_id"),
            ("leave_escalation", "status"),
            ("leave_request_settings", "reminder_mode"),
        ),
        NF_LEAVE: (("notification", "leave_request_id"),),
    }
)
REQUIRED_TABLES = {
    RA_TABLE: ("performance_target_override_end_request",),
    RB_INDEX: ("clients_portfolio_review_decision",),
    LV_INITIAL: (
        "leave_type",
        "leave_policy_version",
        "leave_year_config",
        "leave_calendar_snapshot",
        "leave_working_day_snapshot",
    ),
    LV_ENT: ("leave_entitlement",),
    LV_LEDGER: ("leave_ledger_entry",),
    LV_REQUEST: (
        "leave_request",
        "leave_request_day",
        "leave_request_event",
        "leave_escalation",
        "leave_request_settings",
    ),
    PF_INITIAL: ("portfolio_changes_product", "portfolio_changes_product_event"),
    PH_INITIAL: PH_TABLES,
}
# 0015 registers this permission row (state only; no role is granted it): (app_label, codename).
REQUEST_PERMISSION_CODES = (
    "submit_leave_request",
    "review_leave_request",
    "review_hr_leave_request",
    "review_admin_boss_leave_request",
    "view_leave_requests",
    "revoke_leave_request",
    "view_leave_escalations",
    "resolve_leave_escalations",
    "configure_leave_reminder_settings",
)
REQUIRED_PERMISSIONS = {
    P0_PERMISSION: (("performance", "record_kpi_business_decision"),),
    # registered by leave 0001 (model metadata); granted to no role by any migration
    LV_INITIAL: tuple(
        ("leave", code)
        for code in (
            "view_leave_configuration",
            "configure_leave_policy",
            "activate_leave_policy",
            "configure_leave_year",
            "activate_leave_year",
            "correct_working_day_snapshot",
        )
    ),
    # registered by leave 0005 (model metadata); granted to no role by any migration
    LV_ENT: tuple(
        ("leave", code)
        for code in (
            "view_employee_entitlement",
            "enter_employee_entitlement",
            "verify_employee_entitlement",
        )
    ),
    # registered by leave 0006 (model metadata); granted to no role by any migration
    LV_LEDGER: tuple(("leave", code) for code in ("view_leave_balance", "correct_consumed_leave")),
    # registered by leave 0007 (model metadata); granted to no role or user by any migration
    LV_REQUEST: tuple(("leave", code) for code in REQUEST_PERMISSION_CODES),
    # registered by the portfolio_changes model metadata (0001) and granted to the Admin role by
    # accounts 0021 (never to Boss as a separate grant; every server-side check also excludes Boss)
    PF_PERMISSION: (("portfolio_changes", "manage_products"),),
    # registered by the portfolio_holdings model metadata (0001) and granted to the Admin role by
    # accounts 0022; never a separate grant to Boss, and every check also refuses a Boss
    PH_PERMISSION: (
        ("portfolio_holdings", "approve_pilot_scope"),
        ("portfolio_holdings", "resolve_baseline_escalations"),
    ),
}
REQUIRED_FUNCTIONS = {
    LV_GUARDS: (
        "leave_policy_version_guard",
        "leave_year_config_guard",
        "leave_policy_overlap_guard",
        "leave_year_overlap_guard",
        "leave_append_only",
        "leave_working_day_snapshot_guard",
        "leave_no_truncate",
    ),
    LV_ENT: ("leave_entitlement_guard",),
    LV_LEDGER: ("leave_ledger_guard",),
    LV_REQUEST: ("leave_request_guard", "leave_request_day_guard"),
    PF_TRIGGERS: (
        "portfolio_changes_product_guard",
        "portfolio_changes_product_event_writer",
        "portfolio_changes_product_event_guard",
        "portfolio_changes_no_truncate",
    ),
    PH_TRIGGERS: (
        "portfolio_holdings_check_actor",
        "portfolio_holdings_take_context",
        "portfolio_holdings_snapshot_digest",
        "portfolio_holdings_snapshot_guard",
        "portfolio_holdings_snapshot_event_writer",
        "portfolio_holdings_snapshot_completeness",
        "portfolio_holdings_snapshot_event_guard",
        "portfolio_holdings_line_guard",
        "portfolio_holdings_lot_guard",
        "portfolio_holdings_mandate_guard",
        "portfolio_holdings_evidence_guard",
        "portfolio_holdings_pilot_guard",
        "portfolio_holdings_no_delete",
        "portfolio_holdings_no_truncate",
    ),
    RA_OVERRIDE: ("performance_target_override_guard", "performance_target_override_no_truncate"),
    RB_WORKFLOW: (
        "clients_portfolio_revision_guard",
        "clients_portfolio_proposal_line_guard",
        "clients_portfolio_decision_guard",
        "clients_portfolio_workflow_no_truncate",
    ),
    P0_TRIGGERS: (
        "performance_plan_locked",
        "performance_plan_version_guard",
        "performance_plan_child_guard",
        "performance_plan_config_no_truncate",
    ),
    RA_GUARDS: (
        "performance_target_override_end_request_guard",
        "performance_target_override_end_request_no_truncate",
        "performance_target_override_overlap_guard",
        "performance_target_override_guard",
    ),
}
# trigger name -> (table it must sit on, function it must run, pg_trigger.tgtype). The tgtype bits
# are ROW=1, BEFORE=2, INSERT=4, DELETE=8, UPDATE=16, TRUNCATE=32, so the numbers below say
# "BEFORE INSERT OR UPDATE OR DELETE ... FOR EACH ROW" (31), "BEFORE INSERT OR UPDATE ... FOR EACH
# ROW" (23), "BEFORE UPDATE OR DELETE ... FOR EACH ROW" (27) and "BEFORE TRUNCATE ... FOR EACH
# STATEMENT" (34). The tests re-derive every entry from the CREATE TRIGGER statements of the
# migrations, so a wrong entry cannot go unnoticed. Each trigger must exist, be ENABLED and still
# be the trigger the migration created.
# AFTER INSERT OR UPDATE ... FOR EACH ROW (no BEFORE bit): 1 + 4 + 16 = 21
# BEFORE DELETE ... FOR EACH ROW: 1 + 2 + 8 = 11
ROW_IUD, ROW_IU, ROW_UD, TRUNCATE_STATEMENT, ROW_AFTER_IU, ROW_D = 31, 23, 27, 34, 21, 11
REQUIRED_TRIGGERS = {
    # performance 0013 (Release A): the override guard and its TRUNCATE guard
    RA_OVERRIDE: {
        "performance_target_override_guard": (
            "performance_target_override",
            "performance_target_override_guard",
            ROW_IUD,
        ),
        "performance_target_override_no_truncate": (
            "performance_target_override",
            "performance_target_override_no_truncate",
            TRUNCATE_STATEMENT,
        ),
    },
    # performance 0016 (Package 0): version guard, three child guards, four TRUNCATE guards
    P0_TRIGGERS: {
        "performance_weight_version_guard": (
            "performance_weight_version",
            "performance_plan_version_guard",
            ROW_IUD,
        ),
        "performance_kpi_weight_plan_guard": (
            "performance_kpi_weight",
            "performance_plan_child_guard",
            ROW_IUD,
        ),
        "performance_kpi_component_plan_guard": (
            "performance_kpi_component",
            "performance_plan_child_guard",
            ROW_IUD,
        ),
        "performance_deduction_rule_plan_guard": (
            "performance_deduction_rule",
            "performance_plan_child_guard",
            ROW_IUD,
        ),
        "performance_weight_version_no_truncate": (
            "performance_weight_version",
            "performance_plan_config_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "performance_kpi_weight_no_truncate": (
            "performance_kpi_weight",
            "performance_plan_config_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "performance_kpi_component_no_truncate": (
            "performance_kpi_component",
            "performance_plan_config_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "performance_deduction_rule_no_truncate": (
            "performance_deduction_rule",
            "performance_plan_config_no_truncate",
            TRUNCATE_STATEMENT,
        ),
    },
    # performance 0018 (Release A): end-request guard + TRUNCATE guard, override overlap guard
    # (the override guard function itself is replaced by 0018; its trigger is the 0013 one above)
    RA_GUARDS: {
        "performance_target_override_end_request_guard": (
            "performance_target_override_end_request",
            "performance_target_override_end_request_guard",
            ROW_IUD,
        ),
        "performance_target_override_end_request_no_truncate": (
            "performance_target_override_end_request",
            "performance_target_override_end_request_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "performance_target_override_overlap_guard": (
            "performance_target_override",
            "performance_target_override_overlap_guard",
            ROW_IU,
        ),
    },
    # leave 0003: lifecycle + maker-checker + editor-history guards, the overlap guards, the
    # append-only snapshot guards and the four TRUNCATE guards
    LV_GUARDS: {
        "leave_policy_version_guard": (
            "leave_policy_version",
            "leave_policy_version_guard",
            ROW_IUD,
        ),
        "leave_policy_overlap_guard": (
            "leave_policy_version",
            "leave_policy_overlap_guard",
            ROW_IU,
        ),
        "leave_year_config_guard": ("leave_year_config", "leave_year_config_guard", ROW_IUD),
        "leave_year_overlap_guard": ("leave_year_config", "leave_year_overlap_guard", ROW_IU),
        "leave_calendar_snapshot_append_only": (
            "leave_calendar_snapshot",
            "leave_append_only",
            ROW_UD,
        ),
        "leave_working_day_snapshot_guard": (
            "leave_working_day_snapshot",
            "leave_working_day_snapshot_guard",
            ROW_IUD,
        ),
        "leave_policy_version_no_truncate": (
            "leave_policy_version",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "leave_year_config_no_truncate": (
            "leave_year_config",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "leave_calendar_snapshot_no_truncate": (
            "leave_calendar_snapshot",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "leave_working_day_snapshot_no_truncate": (
            "leave_working_day_snapshot",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
    },
    # leave 0005: the entitlement guard (maker-checker, LWP, policy binding, immutability) and
    # its TRUNCATE guard (the 0003 function)
    LV_ENT: {
        "leave_entitlement_guard": ("leave_entitlement", "leave_entitlement_guard", ROW_IUD),
        "leave_entitlement_no_truncate": (
            "leave_entitlement",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
    },
    # leave 0006: the ledger guard (append-only, accounting, LWP) and its TRUNCATE guard
    LV_LEDGER: {
        "leave_ledger_guard": ("leave_ledger_entry", "leave_ledger_guard", ROW_IUD),
        "leave_ledger_entry_no_truncate": (
            "leave_ledger_entry",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
    },
    # leave 0007: the request and day guards, the append-only event log and four TRUNCATE guards
    LV_REQUEST: {
        "leave_request_guard": ("leave_request", "leave_request_guard", ROW_IUD),
        "leave_request_day_guard": ("leave_request_day", "leave_request_day_guard", ROW_IUD),
        "leave_request_event_append_only": ("leave_request_event", "leave_append_only", ROW_UD),
        "leave_request_no_truncate": ("leave_request", "leave_no_truncate", TRUNCATE_STATEMENT),
        "leave_request_day_no_truncate": (
            "leave_request_day",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "leave_request_event_no_truncate": (
            "leave_request_event",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "leave_escalation_no_truncate": (
            "leave_escalation",
            "leave_no_truncate",
            TRUNCATE_STATEMENT,
        ),
    },
    # portfolio_changes 0002: the product guard, the event writer (AFTER), the event guard and the
    # TRUNCATE guards of both tables
    PF_TRIGGERS: {
        "portfolio_changes_product_guard": (
            "portfolio_changes_product",
            "portfolio_changes_product_guard",
            ROW_IUD,
        ),
        "portfolio_changes_product_event_writer": (
            "portfolio_changes_product",
            "portfolio_changes_product_event_writer",
            ROW_AFTER_IU,
        ),
        "portfolio_changes_product_event_guard": (
            "portfolio_changes_product_event",
            "portfolio_changes_product_event_guard",
            ROW_IUD,
        ),
        "portfolio_changes_product_no_truncate": (
            "portfolio_changes_product",
            "portfolio_changes_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "portfolio_changes_product_event_no_truncate": (
            "portfolio_changes_product_event",
            "portfolio_changes_no_truncate",
            TRUNCATE_STATEMENT,
        ),
    },
    # portfolio_holdings 0002: the snapshot guard, the event writer (AFTER), the DEFERRED
    # completeness constraint trigger (AFTER), the event guard, the child guards, the pilot and
    # import-batch guards and a TRUNCATE guard on each of the eight tables
    PH_TRIGGERS: {
        "portfolio_holdings_snapshot_guard": (
            "portfolio_holdings_snapshot",
            "portfolio_holdings_snapshot_guard",
            ROW_IUD,
        ),
        "portfolio_holdings_snapshot_event_writer": (
            "portfolio_holdings_snapshot",
            "portfolio_holdings_snapshot_event_writer",
            ROW_AFTER_IU,
        ),
        "portfolio_holdings_snapshot_completeness": (
            "portfolio_holdings_snapshot",
            "portfolio_holdings_snapshot_completeness",
            ROW_AFTER_IU,
        ),
        "portfolio_holdings_snapshot_event_guard": (
            "portfolio_holdings_snapshot_event",
            "portfolio_holdings_snapshot_event_guard",
            ROW_IUD,
        ),
        "portfolio_holdings_line_guard": (
            "portfolio_holdings_snapshot_line",
            "portfolio_holdings_line_guard",
            ROW_IUD,
        ),
        "portfolio_holdings_lot_guard": (
            "portfolio_holdings_snapshot_lot",
            "portfolio_holdings_lot_guard",
            ROW_IUD,
        ),
        "portfolio_holdings_mandate_guard": (
            "portfolio_holdings_snapshot_mandate",
            "portfolio_holdings_mandate_guard",
            ROW_IUD,
        ),
        "portfolio_holdings_evidence_guard": (
            "portfolio_holdings_snapshot_evidence",
            "portfolio_holdings_evidence_guard",
            ROW_IUD,
        ),
        "portfolio_holdings_pilot_guard": (
            "portfolio_holdings_pilot_client",
            "portfolio_holdings_pilot_guard",
            ROW_UD,
        ),
        "portfolio_holdings_import_batch_no_delete": (
            "portfolio_holdings_import_batch",
            "portfolio_holdings_no_delete",
            ROW_D,
        ),
        **{
            f"{table}_no_truncate": (table, "portfolio_holdings_no_truncate", TRUNCATE_STATEMENT)
            for table in PH_TABLES
        },
    },
    # clients 0006 (Release B): the proposal workflow guards and their TRUNCATE guards
    RB_WORKFLOW: {
        "clients_portfolio_revision_guard": (
            "clients_portfolio_review_revision",
            "clients_portfolio_revision_guard",
            ROW_UD,
        ),
        "clients_portfolio_proposal_line_guard": (
            "clients_portfolio_proposal_line",
            "clients_portfolio_proposal_line_guard",
            ROW_IUD,
        ),
        "clients_portfolio_decision_guard": (
            "clients_portfolio_review_decision",
            "clients_portfolio_decision_guard",
            ROW_IUD,
        ),
        "clients_portfolio_review_revision_no_truncate": (
            "clients_portfolio_review_revision",
            "clients_portfolio_workflow_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "clients_portfolio_proposal_line_no_truncate": (
            "clients_portfolio_proposal_line",
            "clients_portfolio_workflow_no_truncate",
            TRUNCATE_STATEMENT,
        ),
        "clients_portfolio_review_decision_no_truncate": (
            "clients_portfolio_review_decision",
            "clients_portfolio_workflow_no_truncate",
            TRUNCATE_STATEMENT,
        ),
    },
}
ENABLED_FLAGS = ("O", "A")  # pg_trigger.tgenabled: O = origin (normal), A = always; D = disabled,
#                             R = fires only in replica sessions (so it does nothing for the app)
# index name -> (migration, table, key columns, the exact status set of its WHERE filter).
# 0017: one pending end request per override (status PROPOSED). clients 0008: one terminal
# decision per review (action APPROVE or REJECT - RETURN / RECOMMEND are not terminal).
REQUIRED_INDEXES = {
    "performance_override_end_one_pending": (
        RA_TABLE,
        "performance_target_override_end_request",
        "(override_id)",
        frozenset({"PROPOSED"}),
    ),
    "clients_decision_one_terminal_per_review": (
        RB_INDEX,
        "clients_portfolio_review_decision",
        "(review_id)",
        frozenset({"APPROVE", "REJECT"}),
    ),
}


# The leave snapshot indexes are partial on a NULL test, not on status literals: the WHERE clause
# must contain this text (so a plain, non-partial index is not accepted in its place).
REQUIRED_INDEX_WHERE = {
    "leave_wdsnap_one_original": "supersedes_id IS NULL",
    "leave_wdsnap_superseded_once": "supersedes_id IS NOT NULL",
    "leave_ent_successor_once": "supersedes_id IS NOT NULL",
}
REQUIRED_INDEXES.update(
    {
        "leave_wdsnap_one_original": (
            LV_INITIAL,
            "leave_working_day_snapshot",
            "(employee_id, period_start, period_end, metric_code)",
            frozenset(),
        ),
        "leave_wdsnap_superseded_once": (
            LV_INITIAL,
            "leave_working_day_snapshot",
            "(supersedes_id)",
            frozenset(),
        ),
        # leave 0005: one open draft, one verified original, one verified successor
        "leave_ent_one_draft": (
            LV_ENT,
            "leave_entitlement",
            "(employee_id, leave_type_id, year_start)",
            frozenset({"DRAFT"}),
        ),
        "leave_ent_one_verified_entry": (
            LV_ENT,
            "leave_entitlement",
            "(employee_id, leave_type_id, year_start)",
            frozenset({"VERIFIED", "ENTRY"}),
        ),
        "leave_ent_successor_once": (
            LV_ENT,
            "leave_entitlement",
            "(supersedes_id)",
            frozenset({"VERIFIED"}),
        ),
        # leave 0006: one credit per entitlement, one reversal per credit
        "leave_led_one_credit": (
            LV_LEDGER,
            "leave_ledger_entry",
            "(entitlement_id)",
            frozenset({"CREDIT"}),
        ),
        "leave_led_one_reversal": (
            LV_LEDGER,
            "leave_ledger_entry",
            "(reference_entry_id)",
            frozenset({"CREDIT_REVERSAL"}),
        ),
        # leave 0007: one OPEN escalation per request; one event per request and non-empty event key
        "leave_esc_one_open": (LV_REQUEST, "leave_escalation", "(request_id)", frozenset({"OPEN"})),
        "leave_reqevt_key_uniq": (
            LV_REQUEST,
            "leave_request_event",
            "(request_id, event_key)",
            frozenset(),
        ),
    }
)
REQUIRED_INDEX_WHERE["leave_reqevt_key_uniq"] = "event_key"
# portfolio_changes 0001: one event per product version (a plain unique index, no WHERE)
REQUIRED_INDEXES["portfolio_product_event_version_uniq"] = (
    PF_INITIAL,
    "portfolio_changes_product_event",
    "(product_id, version)",
    frozenset(),
)
# portfolio_holdings 0001: one open (DRAFT or PENDING) snapshot and one current VERIFIED snapshot
# per client (partial unique indexes)
REQUIRED_INDEXES["pholdings_snapshot_one_open"] = (
    PH_INITIAL,
    "portfolio_holdings_snapshot",
    "(client_id)",
    frozenset({"DRAFT", "PENDING"}),
)
# (the former partial unique index pholdings_snapshot_one_verified was REMOVED by portfolio_holdings
# 0005: "one VERIFIED baseline per client" is now the deferred constraint trigger
# portfolio_holdings_one_verified, required under PH_AUTHORSHIP, because a rebaseline is verified
# before its predecessor is superseded)
# CHECK and plain UNIQUE constraints (pg_constraint) that carry the leave rules, per table; the
# tests compare these lists with the models' own constraint definitions.
REQUIRED_CONSTRAINTS = {
    LV_INITIAL: (
        ("leave_type", "leave_type_name_chk"),
        ("leave_type", "leave_type_lwp_no_balance_chk"),
        ("leave_policy_version", "leave_policy_type_version_uniq"),
        ("leave_policy_version", "leave_policy_period_valid"),
        ("leave_policy_version", "leave_policy_draft_chk"),
        ("leave_policy_version", "leave_policy_active_chk"),
        ("leave_policy_version", "leave_policy_retired_chk"),
        ("leave_policy_version", "leave_policy_ended_pair_chk"),
        ("leave_year_config", "leave_year_period_valid"),
        ("leave_year_config", "leave_year_month_day_range_chk"),
        ("leave_year_config", "leave_year_draft_chk"),
        ("leave_year_config", "leave_year_active_chk"),
        ("leave_year_config", "leave_year_retired_chk"),
        ("leave_year_config", "leave_year_ended_pair_chk"),
        ("leave_calendar_snapshot", "leave_calsnap_period_valid"),
        ("leave_calendar_snapshot", "leave_calsnap_digest_chk"),
        ("leave_calendar_snapshot", "leave_calsnap_unique_facts"),
        ("leave_working_day_snapshot", "leave_wdsnap_period_valid"),
        ("leave_working_day_snapshot", "leave_wdsnap_eligible_chk"),
        ("leave_working_day_snapshot", "leave_wdsnap_digest_chk"),
        ("leave_working_day_snapshot", "leave_wdsnap_correction_chk"),
    ),
    LV_ENT: (
        ("leave_entitlement", "leave_ent_year_valid"),
        ("leave_entitlement", "leave_ent_effective_chk"),
        ("leave_entitlement", "leave_ent_chain_chk"),
        ("leave_entitlement", "leave_ent_days_chk"),
        ("leave_entitlement", "leave_ent_evidence_chk"),
        ("leave_entitlement", "leave_ent_digests_chk"),
        ("leave_entitlement", "leave_ent_decision_chk"),
    ),
    LV_LEDGER: (
        ("leave_ledger_entry", "leave_led_type_chk"),
        ("leave_ledger_entry", "leave_led_days_chk"),
        ("leave_ledger_entry", "leave_led_year_chk"),
        ("leave_ledger_entry", "leave_led_effective_chk"),
        ("leave_ledger_entry", "leave_led_ref_chk"),
        ("leave_ledger_entry", "leave_led_credit_chk"),
        ("leave_ledger_entry", "leave_led_source_chk"),
        ("leave_ledger_entry", "leave_led_correction_chk"),
        ("leave_ledger_entry", "leave_led_identity_chk"),
        ("leave_ledger_entry", "leave_led_idem_uniq"),
    ),
    LV_REQUEST: (
        ("leave_request", "leave_req_status_chk"),
        ("leave_request", "leave_req_notice_chk"),
        ("leave_request", "leave_req_category_chk"),
        ("leave_request", "leave_req_dates_chk"),
        ("leave_request", "leave_req_days_chk"),
        ("leave_request", "leave_req_version_chk"),
        ("leave_request", "leave_req_client_key_chk"),
        ("leave_request", "leave_req_reason_chk"),
        ("leave_request", "leave_req_decision_chk"),
        ("leave_request", "leave_req_rejection_reason_chk"),
        ("leave_request", "leave_req_withdrawn_chk"),
        ("leave_request", "leave_req_client_key_uniq"),
        ("leave_request_day", "leave_reqday_slot_chk"),
        ("leave_request_day", "leave_reqday_status_chk"),
        ("leave_request_day", "leave_reqday_days_chk"),
        ("leave_request_day", "leave_reqday_charge_chk"),
        ("leave_request_day", "leave_reqday_bucket_chk"),
        ("leave_request_day", "leave_reqday_kind_chk"),
        ("leave_request_day", "leave_reqday_zero_charge_chk"),
        ("leave_request_day", "leave_reqday_reserved_chk"),
        ("leave_request_day", "leave_reqday_taken_chk"),
        ("leave_request_day", "leave_reqday_released_chk"),
        ("leave_request_day", "leave_reqday_unique_slot"),
        ("leave_request_event", "leave_reqevt_type_chk"),
        ("leave_escalation", "leave_esc_state_chk"),
        ("leave_escalation", "leave_esc_manual_chk"),
        ("leave_request_settings", "leave_reqset_single_row"),
        ("leave_request_settings", "leave_reqset_mode_chk"),
    ),
    # portfolio_changes 0001: the format and non-blank CHECKs (raw SQL in the migration)
    PF_INITIAL: (
        ("portfolio_changes_product", "portfolio_product_code_chk"),
        ("portfolio_changes_product", "portfolio_product_type_chk"),
        ("portfolio_changes_product", "portfolio_product_name_chk"),
        ("portfolio_changes_product", "portfolio_product_provider_chk"),
        ("portfolio_changes_product", "portfolio_product_plan_chk"),
        ("portfolio_changes_product", "portfolio_product_option_chk"),
        ("portfolio_changes_product", "portfolio_product_reason_chk"),
        ("portfolio_changes_product", "portfolio_product_version_chk"),
        ("portfolio_changes_product_event", "portfolio_product_event_reason_chk"),
        ("portfolio_changes_product_event", "portfolio_product_event_version_chk"),
        ("portfolio_changes_product_event", "portfolio_product_event_action_chk"),
    ),
    # portfolio_holdings 0001: the shape CHECKs (raw SQL in the migration) and the plain UNIQUE
    # constraints of the models
    PH_INITIAL: (
        ("portfolio_holdings_pilot_client", "pholdings_pilot_ref_chk"),
        ("portfolio_holdings_pilot_client", "pholdings_pilot_status_chk"),
        ("portfolio_holdings_snapshot", "pholdings_snapshot_status_chk"),
        ("portfolio_holdings_snapshot", "pholdings_snapshot_kind_chk"),
        ("portfolio_holdings_snapshot", "pholdings_snapshot_number_chk"),
        ("portfolio_holdings_snapshot", "pholdings_snapshot_reason_chk"),
        ("portfolio_holdings_snapshot", "pholdings_snapshot_digest_chk"),
        ("portfolio_holdings_snapshot", "pholdings_snapshot_state_chk"),
        ("portfolio_holdings_snapshot", "pholdings_snapshot_independence_chk"),
        ("portfolio_holdings_snapshot", "pholdings_snapshot_client_number_uniq"),
        ("portfolio_holdings_snapshot_line", "pholdings_line_kind_chk"),
        ("portfolio_holdings_snapshot_line", "pholdings_line_basis_chk"),
        ("portfolio_holdings_snapshot_line", "pholdings_line_key_chk"),
        ("portfolio_holdings_snapshot_line", "pholdings_line_value_chk"),
        ("portfolio_holdings_snapshot_line", "pholdings_line_units_chk"),
        ("portfolio_holdings_snapshot_line", "pholdings_line_identity_uniq"),
        ("portfolio_holdings_snapshot_lot", "pholdings_lot_no_chk"),
        ("portfolio_holdings_snapshot_lot", "pholdings_lot_amount_chk"),
        ("portfolio_holdings_snapshot_lot", "pholdings_lot_lock_in_chk"),
        ("portfolio_holdings_snapshot_lot", "pholdings_lot_no_uniq"),
        ("portfolio_holdings_snapshot_mandate", "pholdings_mandate_ref_chk"),
        ("portfolio_holdings_snapshot_mandate", "pholdings_mandate_amount_chk"),
        ("portfolio_holdings_snapshot_mandate", "pholdings_mandate_text_chk"),
        ("portfolio_holdings_snapshot_mandate", "pholdings_mandate_dates_chk"),
        ("portfolio_holdings_snapshot_mandate", "pholdings_mandate_ref_uniq"),
        ("portfolio_holdings_snapshot_evidence", "pholdings_evidence_target_chk"),
        ("portfolio_holdings_snapshot_evidence", "pholdings_evidence_kind_chk"),
        ("portfolio_holdings_snapshot_evidence", "pholdings_evidence_text_chk"),
        ("portfolio_holdings_snapshot_evidence", "pholdings_evidence_version_chk"),
        ("portfolio_holdings_snapshot_event", "pholdings_event_action_chk"),
        ("portfolio_holdings_snapshot_event", "pholdings_event_status_chk"),
        ("portfolio_holdings_snapshot_event", "pholdings_event_reason_chk"),
        ("portfolio_holdings_snapshot_event", "pholdings_event_digest_chk"),
        ("portfolio_holdings_snapshot_event", "pholdings_event_version_uniq"),
    ),
}
# --- the Portfolio completion batch (Nov 2026): what its five migrations leave behind
# -------------------
ROW_I = 7  # BEFORE INSERT ... FOR EACH ROW: 1 + 2 + 4
REQUIRED_TABLES[PH_AUTHORSHIP] = PH_AUTHORSHIP_TABLES
REQUIRED_COLUMNS[PH_DIGEST] = (("portfolio_holdings_snapshot", "digest_version"),)
REQUIRED_FUNCTIONS[PF_CATEGORY_GUARD] = ("portfolio_changes_product_category_active",)
REQUIRED_FUNCTIONS[PH_DIGEST] = (
    "portfolio_holdings_dg",
    "portfolio_holdings_snapshot_digest_v1",
    "portfolio_holdings_snapshot_digest_v2",
)
REQUIRED_FUNCTIONS[PH_AUTHORSHIP] = (
    "portfolio_holdings_content_actor",
    "portfolio_holdings_record_content",
    "portfolio_holdings_in_independence_set",
    "portfolio_holdings_claim_mandates",
    "portfolio_holdings_append_only_from_trigger",
    "portfolio_holdings_authorship_unknown",
    "portfolio_holdings_one_verified",
)
REQUIRED_TRIGGERS[PF_CATEGORY_GUARD] = {
    "portfolio_changes_product_category_active": (
        "portfolio_changes_product",
        "portfolio_changes_product_category_active",
        ROW_I,
    ),
}
REQUIRED_TRIGGERS[PH_AUTHORSHIP] = {
    "portfolio_holdings_content_event_guard": (
        "portfolio_holdings_content_event",
        "portfolio_holdings_append_only_from_trigger",
        ROW_IUD,
    ),
    "portfolio_holdings_mandate_owner_guard": (
        "portfolio_holdings_mandate_owner",
        "portfolio_holdings_append_only_from_trigger",
        ROW_IUD,
    ),
    "portfolio_holdings_legacy_provenance_guard": (
        "portfolio_holdings_legacy_provenance",
        "portfolio_holdings_append_only_from_trigger",
        ROW_IUD,
    ),
    # the DEFERRED constraint trigger that replaced the one-verified unique index
    "portfolio_holdings_one_verified": (
        "portfolio_holdings_snapshot",
        "portfolio_holdings_one_verified",
        ROW_AFTER_IU,
    ),
    **{
        f"{table}_no_truncate": (table, "portfolio_holdings_no_truncate", TRUNCATE_STATEMENT)
        for table in PH_AUTHORSHIP_TABLES
    },
}
REQUIRED_CONSTRAINTS[PH_DIGEST] = (
    ("portfolio_holdings_snapshot", "pholdings_snapshot_digest_version_chk"),
)
REQUIRED_CONSTRAINTS[PH_AUTHORSHIP] = (
    ("portfolio_holdings_content_event", "pholdings_content_kind_chk"),
    ("portfolio_holdings_content_event", "pholdings_content_op_chk"),
    ("portfolio_holdings_mandate_owner", "pholdings_mandate_owner_key_chk"),
    ("portfolio_holdings_mandate_owner", "pholdings_mandate_owner_uniq"),
)

# --- Package 2 (Nov 2026): positions, lots, the opening ledger, SIP mandates, atomic posting
# ---------
ROW_AFTER_U = 17  # AFTER UPDATE ... FOR EACH ROW: 1 + 16
REQUIRED_TABLES[PH_LEDGER] = PH_LEDGER_TABLES
REQUIRED_TABLES[PH_SIP] = PH_SIP_TABLES
REQUIRED_FUNCTIONS[PH_LEDGER] = ("portfolio_holdings_ledger_guard",)
REQUIRED_FUNCTIONS[PH_SIP] = ("portfolio_holdings_sip_movement_guard",)
REQUIRED_FUNCTIONS[PH_POSTING] = (
    "portfolio_holdings_has_declaration",
    "portfolio_holdings_evidence_refs",
    "portfolio_holdings_post_baseline",
    "portfolio_holdings_snapshot_post",
    "portfolio_holdings_posting_check",
)
REQUIRED_TRIGGERS[PH_LEDGER] = {
    "portfolio_holdings_ledger_guard": (
        "portfolio_holdings_ledger_entry",
        "portfolio_holdings_ledger_guard",
        ROW_IUD,
    ),
    "portfolio_holdings_position_guard": (
        "portfolio_holdings_position",
        "portfolio_holdings_append_only_from_trigger",
        ROW_IUD,
    ),
    "portfolio_holdings_posting_guard": (
        "portfolio_holdings_posting",
        "portfolio_holdings_append_only_from_trigger",
        ROW_IUD,
    ),
    **{
        f"{table}_no_truncate": (table, "portfolio_holdings_no_truncate", TRUNCATE_STATEMENT)
        for table in PH_LEDGER_TABLES
    },
}
REQUIRED_TRIGGERS[PH_SIP] = {
    "portfolio_holdings_sip_movement_guard": (
        "portfolio_holdings_sip_movement",
        "portfolio_holdings_sip_movement_guard",
        ROW_IUD,
    ),
    "portfolio_holdings_sip_mandate_guard": (
        "portfolio_holdings_sip_mandate",
        "portfolio_holdings_append_only_from_trigger",
        ROW_IUD,
    ),
    **{
        f"{table}_no_truncate": (table, "portfolio_holdings_no_truncate", TRUNCATE_STATEMENT)
        for table in PH_SIP_TABLES
    },
}
REQUIRED_TRIGGERS[PH_POSTING] = {
    # verifying a baseline posts it in the same statement ...
    "portfolio_holdings_snapshot_post": (
        "portfolio_holdings_snapshot",
        "portfolio_holdings_snapshot_post",
        ROW_AFTER_U,
    ),
    # ... and a deferred check fails the transaction if a verified baseline has no posting
    "portfolio_holdings_posting_check": (
        "portfolio_holdings_snapshot",
        "portfolio_holdings_posting_check",
        ROW_AFTER_U,
    ),
}
REQUIRED_CONSTRAINTS[PH_LEDGER] = (
    ("portfolio_holdings_position", "pholdings_position_identity_uniq"),
    ("portfolio_holdings_position", "pholdings_position_kind_chk"),
    ("portfolio_holdings_position", "pholdings_position_class_chk"),
    ("portfolio_holdings_position", "pholdings_position_key_chk"),
    ("portfolio_holdings_snapshot_line", "pholdings_line_missing_amount_chk"),
    ("portfolio_holdings_ledger_entry", "pholdings_ledger_type_chk"),
    ("portfolio_holdings_ledger_entry", "pholdings_ledger_reversal_chk"),
    ("portfolio_holdings_ledger_entry", "pholdings_ledger_kind_chk"),
    ("portfolio_holdings_ledger_entry", "pholdings_ledger_amount_chk"),
    ("portfolio_holdings_ledger_entry", "pholdings_ledger_provenance_chk"),
    ("portfolio_holdings_ledger_entry", "pholdings_ledger_evidence_chk"),
    ("portfolio_holdings_posting", "pholdings_posting_provenance_chk"),
)
REQUIRED_CONSTRAINTS[PH_SIP] = (
    ("portfolio_holdings_sip_mandate", "pholdings_sipm_key_chk"),
    ("portfolio_holdings_sip_movement", "pholdings_sipmv_type_chk"),
    ("portfolio_holdings_sip_movement", "pholdings_sipmv_shape_chk"),
    ("portfolio_holdings_sip_movement", "pholdings_sipmv_amount_chk"),
    ("portfolio_holdings_sip_movement", "pholdings_sipmv_dates_chk"),
    ("portfolio_holdings_sip_movement", "pholdings_sip_movement_once_per_baseline"),
)
# the partial unique index that gives "exactly one opening entry per position and baseline"
REQUIRED_INDEXES.update(
    {
        "pholdings_ledger_one_opening_per_position": (
            PH_LEDGER,
            "portfolio_holdings_ledger_entry",
            "(snapshot_id, position_id)",
            frozenset({"OPENING"}),
        ),
    }
)
REQUIRED_INDEX_WHERE.update(
    {
        "pholdings_ledger_one_opening_per_position": "entry_type",
    }
)

# --- Package 3 (Nov 2026): execution ledger entries, product-change workflow
# ------------------------------
REQUIRED_TABLES[PC_MODELS] = PC_TABLES
REQUIRED_COLUMNS[PH_EXEC] = (
    ("portfolio_holdings_position", "manual_product_name"),
    ("portfolio_holdings_position", "manual_product_key"),
    ("portfolio_holdings_ledger_entry", "supersedes_id"),
    ("portfolio_holdings_ledger_entry", "closed"),
    ("portfolio_holdings_ledger_entry", "source_task_id"),
)
REQUIRED_CONSTRAINTS[PH_EXEC] = (
    ("portfolio_holdings_position", "pholdings_position_product_chk"),
    ("portfolio_holdings_ledger_entry", "pholdings_ledger_execution_chk"),
    ("portfolio_holdings_ledger_entry", "pholdings_ledger_closed_chk"),
)
REQUIRED_CONSTRAINTS[PC_MODELS] = (
    ("portfolio_changes_line", "pchanges_line_area_chk"),
    ("portfolio_changes_line", "pchanges_line_product_chk"),
    ("portfolio_changes_line", "pchanges_line_reason_chk"),
    ("portfolio_changes_line", "pchanges_line_evidence_chk"),
    ("portfolio_changes_line", "pchanges_line_amount_chk"),
)
REQUIRED_CONSTRAINTS[PC_GUARDS] = (
    ("portfolio_changes_task", "pchanges_task_status_chk"),
    ("portfolio_changes_task", "pchanges_task_closure_chk"),
    ("portfolio_changes_task", "pchanges_task_kind_chk"),
    ("portfolio_changes_task", "pchanges_task_amount_chk"),
    ("portfolio_changes_exec_review", "pchanges_review_status_chk"),
    ("portfolio_changes_escalation", "pchanges_escalation_status_chk"),
    ("portfolio_changes_mandate_task", "pchanges_mandate_note_chk"),
    ("portfolio_changes_mandate_task", "pchanges_mandate_sent_chk"),
    ("portfolio_changes_mandate_task", "pchanges_mandate_registered_chk"),
    ("portfolio_changes_mandate_task", "pchanges_mandate_activated_chk"),
    ("portfolio_changes_mandate_task", "pchanges_mandate_order_chk"),
    ("portfolio_changes_mandate_task", "pchanges_mandate_two_people_chk"),
)
REQUIRED_INDEXES.update(
    {
        "pholdings_position_manual_uniq": (
            PH_EXEC,
            "portfolio_holdings_position",
            "(client_id, manual_product_key, identifier_kind, identifier_key)",
            frozenset(),
        ),
        "pholdings_ledger_one_per_task_position": (
            PH_EXEC,
            "portfolio_holdings_ledger_entry",
            "(source_task_id, position_id)",
            frozenset(),
        ),
        "pchanges_line_one_per_position": (
            PC_MODELS,
            "portfolio_changes_line",
            "(revision_id, existing_position_id)",
            frozenset(),
        ),
        "pchanges_escalation_one_open": (
            PC_MODELS,
            "portfolio_changes_escalation",
            "(exec_review_id)",
            frozenset({"OPEN"}),
        ),
    }
)
REQUIRED_INDEX_WHERE.update(
    {
        "pholdings_position_manual_uniq": "product_id IS NULL",
        "pholdings_ledger_one_per_task_position": "source_task_id IS NOT NULL",
        "pchanges_line_one_per_position": "existing_position_id IS NOT NULL",
        "pchanges_task_one_live_retry": "retry_of_id IS NOT NULL",
    }
)
REQUIRED_COLUMNS[PC_REBASE] = (("portfolio_changes_line", "baseline_snapshot_id"),)
REQUIRED_COLUMNS[PC_CANCEL] = (
    ("portfolio_changes_task", "retry_of_id"),
    ("portfolio_changes_line", "retry_of_task_id"),
)
REQUIRED_COLUMNS[PC_ESCALATE] = (("portfolio_changes_escalation", "task_id"),)
REQUIRED_CONSTRAINTS[PC_ESCALATE] = (
    ("portfolio_changes_escalation", "pchanges_escalation_target_chk"),
)
REQUIRED_INDEXES["pchanges_escalation_one_open_task"] = (
    PC_ESCALATE,
    "portfolio_changes_escalation",
    "(task_id)",
    frozenset({"OPEN"}),
)
REQUIRED_TABLES[PR_KRA] = PR_KRA_TABLES
REQUIRED_CONSTRAINTS[PR_KRA] = (
    ("prkra_snapshot", "prkra_snapshot_one_per_rm"),
    ("prkra_snapshot", "prkra_snapshot_source_chk"),
    ("prkra_snapshot", "prkra_snapshot_status_chk"),
    ("prkra_snapshot_client", "prkra_client_one_rm_per_quarter"),
    ("prkra_result", "prkra_result_sequence_uniq"),
    ("prkra_result", "prkra_result_shape_chk"),
    ("prkra_result", "prkra_result_correction_chk"),
)
REQUIRED_CONSTRAINTS[PR_KRA_PERCENTAGE] = (("prkra_result", "prkra_result_percentage_chk"),)
REQUIRED_TABLES[PR_KRA_RESOLUTION] = ("prkra_resolution",)
REQUIRED_CONSTRAINTS[PR_KRA_RESOLUTION] = (
    ("prkra_resolution", "prkra_resolution_one_per_client"),
    ("prkra_resolution", "prkra_resolution_shape_chk"),
)
REQUIRED_FUNCTIONS[PR_KRA_RESOLUTION] = ("prkra_resolution_guard",)
REQUIRED_TRIGGERS[PR_KRA_RESOLUTION] = {
    "prkra_resolution_guard": ("prkra_resolution", "prkra_resolution_guard", ROW_IUD),
    "prkra_resolution_no_truncate": ("prkra_resolution", "prkra_no_truncate", TRUNCATE_STATEMENT),
}
REQUIRED_FUNCTIONS[PR_KRA] = (
    "prkra_snapshot_guard",
    "prkra_snapshot_complete",
    "prkra_snapshot_client_guard",
    "prkra_result_guard",
    "prkra_no_truncate",
)
REQUIRED_TRIGGERS[PR_KRA] = {
    "prkra_snapshot_guard": ("prkra_snapshot", "prkra_snapshot_guard", ROW_IUD),
    "prkra_snapshot_complete": ("prkra_snapshot", "prkra_snapshot_complete", 5),  # AFTER INSERT row
    "prkra_snapshot_client_guard": (
        "prkra_snapshot_client",
        "prkra_snapshot_client_guard",
        ROW_IUD,
    ),
    "prkra_result_guard": ("prkra_result", "prkra_result_guard", ROW_IUD),
    **{
        f"{table}_no_truncate": (table, "prkra_no_truncate", TRUNCATE_STATEMENT)
        for table in PR_KRA_TABLES
    },
}
REQUIRED_TABLES[PC_CANCEL] = ("portfolio_changes_cancellation",)
REQUIRED_CONSTRAINTS[PC_CANCEL] = (
    ("portfolio_changes_cancellation", "pchanges_cancel_status_chk"),
    ("portfolio_changes_cancellation", "pchanges_cancel_reason_chk"),
)
REQUIRED_FUNCTIONS[PC_CANCEL] = ("portfolio_changes_cancellation_guard",)
REQUIRED_TRIGGERS[PC_CANCEL] = {
    "portfolio_changes_cancellation_guard": (
        "portfolio_changes_cancellation",
        "portfolio_changes_cancellation_guard",
        ROW_IUD,
    ),
    "portfolio_changes_cancellation_no_truncate": (
        "portfolio_changes_cancellation",
        "portfolio_changes_no_truncate",
        TRUNCATE_STATEMENT,
    ),
}
REQUIRED_INDEXES["pchanges_task_one_live_retry"] = (
    PC_CANCEL,
    "portfolio_changes_task",
    "(retry_of_id)",
    frozenset(),
)
REQUIRED_INDEXES["pchanges_cancel_one_pending"] = (
    PC_CANCEL,
    "portfolio_changes_cancellation",
    "(task_id)",
    frozenset({"PENDING"}),
)
REQUIRED_COLUMNS[PC_ACTIONS] = (
    ("portfolio_changes_line", "action"),
    ("portfolio_changes_line", "stop_source"),
    ("portfolio_changes_line", "stop_id"),
)
REQUIRED_CONSTRAINTS[PC_ACTIONS] = (
    ("portfolio_changes_line", "pchanges_line_action_chk"),
    ("portfolio_changes_line", "pchanges_line_stop_chk"),
    ("portfolio_changes_line", "pchanges_line_redemption_chk"),
)
REQUIRED_FUNCTIONS[PC_GUARDS] = (
    "portfolio_changes_check_ops_actor",
    "portfolio_changes_involved",
    "portfolio_changes_line_guard",
    "portfolio_changes_task_guard",
    "portfolio_changes_post_execution",
    "portfolio_changes_task_review_check",
    "portfolio_changes_review_guard",
    "portfolio_changes_escalation_guard",
    "portfolio_changes_mandate_guard",
    "portfolio_changes_event_guard",
)
REQUIRED_TRIGGERS[PC_GUARDS] = {
    "portfolio_changes_line_guard": (
        "portfolio_changes_line",
        "portfolio_changes_line_guard",
        ROW_IUD,
    ),
    "portfolio_changes_task_guard": (
        "portfolio_changes_task",
        "portfolio_changes_task_guard",
        ROW_IUD,
    ),
    "portfolio_changes_post_execution": (
        "portfolio_changes_task",
        "portfolio_changes_post_execution",
        ROW_AFTER_U,
    ),
    "portfolio_changes_task_review_check": (
        "portfolio_changes_task",
        "portfolio_changes_task_review_check",
        ROW_AFTER_IU,
    ),
    "portfolio_changes_review_guard": (
        "portfolio_changes_exec_review",
        "portfolio_changes_review_guard",
        ROW_IUD,
    ),
    "portfolio_changes_escalation_guard": (
        "portfolio_changes_escalation",
        "portfolio_changes_escalation_guard",
        ROW_IUD,
    ),
    "portfolio_changes_mandate_guard": (
        "portfolio_changes_mandate_task",
        "portfolio_changes_mandate_guard",
        ROW_IUD,
    ),
    "portfolio_changes_event_guard": (
        "portfolio_changes_event",
        "portfolio_changes_event_guard",
        ROW_UD,
    ),
    **{
        f"{table}_no_truncate": (table, "portfolio_changes_no_truncate", TRUNCATE_STATEMENT)
        for table in PC_TABLES
    },
}

# --- Integration release (Nov 2026): Insurance, the new roles, Daily Progress ------------------
# Every name below is taken from the migration that creates it. Insurance 0011 is not registered
# with a trigger: it creates insurance_client_event_append_only_guard ONLY when 0008's guard is
# missing, so on a normal database that name does not exist (0008's trigger is the protection).
INSURANCE_GUARDED = {  # trigger -> (table, tgtype, migration): all run insurance_block_mutation()
    "insurance_prospect_event_append_only": ("insurance_prospect_event", ROW_UD, INS_TRIGGERS),
    "insurance_contact_append_only": ("insurance_contact", ROW_UD, INS_CONTACT),
    "insurance_client_event_append_only": ("insurance_client_event", ROW_UD, INS_GUARDS),
    "insurance_policy_event_append_only": ("insurance_policy_event", ROW_UD, INS_GUARDS),
    "insurance_business_receipt_no_delete": ("insurance_business_receipt", ROW_D, INS_RECEIPT),
    "insurance_renewal_case_event_append_only": (
        "insurance_renewal_case_event",
        ROW_UD,
        INS_RENEWAL,
    ),
    "insurance_renewal_case_no_delete": ("insurance_renewal_case", ROW_D, INS_RENEWAL),
    "insurance_renewal_follow_up_no_delete": ("insurance_renewal_follow_up", ROW_D, INS_RENEWAL),
    "insurance_renewal_reminder_no_delete": ("insurance_renewal_reminder", ROW_D, INS_RENEWAL),
    "insurance_client_call_no_delete": ("insurance_client_call", ROW_D, INS_CALL),
    "insurance_prospect_conversion_append_only": (
        "insurance_prospect_conversion",
        ROW_UD,
        INS_CONVERSION,
    ),
}
REQUIRED_TABLES[INS_INITIAL] = (
    "insurance_option",
    "insurance_prospect",
    "insurance_prospect_event",
)
REQUIRED_TABLES[INS_CONTACT] = ("insurance_contact",)
REQUIRED_TABLES[INS_FOLLOWUP] = ("insurance_follow_up",)
REQUIRED_TABLES[INS_APPROVAL] = ("insurance_security_approval",)
REQUIRED_TABLES[INS_CLIENT] = (
    "insurance_client",
    "insurance_client_event",
    "insurance_company",
    "insurance_policy",
    "insurance_policy_term",
    "insurance_policy_event",
)
REQUIRED_TABLES[INS_RECEIPT] = ("insurance_business_receipt",)
REQUIRED_TABLES[INS_RENEWAL] = (
    "insurance_renewal_case",
    "insurance_renewal_case_event",
    "insurance_renewal_follow_up",
    "insurance_renewal_reminder",
)
REQUIRED_TABLES[INS_CALL] = ("insurance_client_call",)
REQUIRED_TABLES[INS_CONVERSION] = ("insurance_prospect_conversion",)
REQUIRED_TABLES[DAILY_PROGRESS] = (
    "performance_daily_progress_record",
    "performance_daily_progress_remark",
)
REQUIRED_COLUMNS[INS_CLIENT] = (("insurance_policy", "current_term_id"),)
REQUIRED_COLUMNS[INS_RECEIPT] = (("insurance_policy", "insurance_type_details"),)
REQUIRED_COLUMNS[INS_RENEWAL] = (
    ("insurance_renewal_case", "term_id"),
    ("insurance_renewal_case", "status"),
    ("insurance_renewal_case", "assigned_to_id"),
    ("insurance_renewal_case", "task_id"),
    ("insurance_renewal_reminder", "term_id"),
    ("insurance_renewal_reminder", "milestone"),
)
REQUIRED_COLUMNS[INS_CALL] = (
    ("insurance_client_call", "client_id"),
    ("insurance_client_call", "called_at"),
)
# accounts 0024: the columns the lifecycle CHECK, the maker-checker rule and the stale-approval
# test rely on (the table has no trigger: its guards are CHECK constraints and row locking)
REQUIRED_TABLES[ROLE_GRANT] = ("accounts_role_grant_request",)

# RM Add Client (clients 0009): tables, permission row, functions, triggers and constraints.
# name -> (table, function, trigger type). 5 = AFTER INSERT, per row (the capture triggers and
# the deferred commit-time constraint triggers).
_CI_AFTER_INSERT = 5
_CI_TRIGGERS = {
    "clients_intake_record_guard": ("clients_intake", "clients_intake_record_guard", ROW_IUD),
    "clients_intake_proof_guard": ("clients_intake_proof", "clients_intake_proof_guard", ROW_IUD),
    "clients_intake_no_truncate": (
        "clients_intake",
        "clients_intake_no_truncate",
        TRUNCATE_STATEMENT,
    ),
    "clients_intake_proof_no_truncate": (
        "clients_intake_proof",
        "clients_intake_no_truncate",
        TRUNCATE_STATEMENT,
    ),
    "clients_intake_capture_lead": (
        "leads_lead",
        "clients_intake_capture_lead",
        _CI_AFTER_INSERT,
    ),
    "clients_intake_capture_source": (
        "leads_original_source",
        "clients_intake_capture_source",
        _CI_AFTER_INSERT,
    ),
    "clients_intake_capture_assignment": (
        "leads_assignment",
        "clients_intake_capture_assignment",
        _CI_AFTER_INSERT,
    ),
    "clients_intake_capture_conversion": (
        "clients_conversion",
        "clients_intake_capture_conversion",
        _CI_AFTER_INSERT,
    ),
    "clients_intake_check_source": (
        "leads_original_source",
        "clients_intake_check",
        _CI_AFTER_INSERT,
    ),
    "clients_intake_check_assignment": (
        "leads_assignment",
        "clients_intake_check",
        _CI_AFTER_INSERT,
    ),
    "clients_intake_check_conversion": (
        "clients_conversion",
        "clients_intake_check",
        _CI_AFTER_INSERT,
    ),
    "clients_intake_check_record": ("clients_intake", "clients_intake_check", _CI_AFTER_INSERT),
    "clients_intake_assignment_guard": (
        "leads_assignment",
        "clients_intake_assignment_guard",
        ROW_UD,
    ),
}
REQUIRED_TABLES[CI_INTAKE] = CI_TABLES
REQUIRED_PERMISSIONS[CI_INTAKE] = (("clients", "add_own_client"),)
REQUIRED_FUNCTIONS[CI_INTAKE] = tuple(sorted({f for _, f, _ in _CI_TRIGGERS.values()}))
REQUIRED_TRIGGERS[CI_INTAKE] = _CI_TRIGGERS
NEW_TRIGGERS.update({name: CI_INTAKE for name in _CI_TRIGGERS})
REQUIRED_CONSTRAINTS[CI_INTAKE] = (
    ("clients_intake", "clients_intake_actor_key_uniq"),
    ("clients_intake", "clients_intake_source_chk"),
    ("clients_intake", "clients_intake_referral_chk"),
    ("clients_intake_proof", "clients_intake_proof_row_uniq"),
    ("clients_intake_proof", "clients_intake_proof_step_chk"),
)
# CRM deferred-check intake (crm 0006): table, guard functions, triggers and constraints.
_CRM_INTAKE_TRIGGERS = {
    "crm_transaction_intake_guard": (
        "crm_transaction_intake",
        "crm_transaction_intake_guard",
        ROW_IUD,
    ),
    "crm_transaction_intake_no_truncate": (
        "crm_transaction_intake",
        "crm_transaction_intake_no_truncate",
        TRUNCATE_STATEMENT,
    ),
}
REQUIRED_TABLES[CRM_INTAKE] = ("crm_transaction_intake",)
REQUIRED_FUNCTIONS[CRM_INTAKE] = tuple(sorted({f for _, f, _ in _CRM_INTAKE_TRIGGERS.values()}))
REQUIRED_TRIGGERS[CRM_INTAKE] = _CRM_INTAKE_TRIGGERS
NEW_TRIGGERS.update({name: CRM_INTAKE for name in _CRM_INTAKE_TRIGGERS})
REQUIRED_CONSTRAINTS[CRM_INTAKE] = tuple(
    ("crm_transaction_intake", name)
    for name in (
        "crm_intake_actor_key_uniq",
        "crm_intake_values_chk",
        "crm_intake_commission_chk",
        "crm_intake_state_chk",
        "crm_intake_evidence_first_chk",
        "crm_intake_refusal_note_chk",
        "crm_intake_independent_chk",
    )
)
# Insurance work (insurance 0014). The append-only guard of insurance_work_event is added
# after INSURANCE_GUARDED is applied below.
_IW_TRIGGERS = {
    "insurance_work_item_guard": ("insurance_work_item", "insurance_work_item_guard", ROW_UD),
    "insurance_crm_link_guard": ("insurance_crm_link", "insurance_crm_link_guard", ROW_IUD),
    "insurance_work_event_append_only": (
        "insurance_work_event",
        "insurance_block_mutation",
        ROW_UD,
    ),
}
REQUIRED_TABLES[IW_SCHEMA] = IW_TABLES
REQUIRED_FUNCTIONS[IW_SCHEMA] = ("insurance_crm_link_guard", "insurance_work_item_guard")
REQUIRED_TRIGGERS[IW_SCHEMA] = _IW_TRIGGERS
NEW_TRIGGERS.update({name: IW_SCHEMA for name in _IW_TRIGGERS})
REQUIRED_CONSTRAINTS[IW_SCHEMA] = (
    ("insurance_work_item", "ins_work_status_chk"),
    ("insurance_work_item", "ins_work_assigned_chk"),
    ("insurance_work_item", "ins_work_unassigned_chk"),
    ("insurance_work_item", "ins_work_completed_chk"),
    ("insurance_work_item", "ins_work_kind_chk"),
    ("insurance_crm_link", "ins_crmlink_state_chk"),
    ("insurance_crm_link", "ins_crmlink_identity_chk"),
    ("insurance_crm_link", "ins_crmlink_rejected_chk"),
)
for _index, _column in (
    ("ins_crmlink_one_active_txn", "(business_transaction_id)"),
    ("ins_crmlink_one_active_work", "(work_item_id)"),
):
    REQUIRED_INDEXES[_index] = (IW_SCHEMA, "insurance_crm_link", _column, frozenset({"ACTIVE"}))
REQUIRED_COLUMNS[IW_REUSE] = (("insurance_crm_link", "source_link_id"),)
REQUIRED_CONSTRAINTS[IW_REUSE] = (("insurance_crm_link", "ins_crmlink_source_chk"),)
REQUIRED_COLUMNS[IW_CURSOR] = (("insurance_work_item", "last_swept_at"),)
REQUIRED_COLUMNS[ROLE_GRANT] = (
    ("accounts_role_grant_request", "target_user_id"),
    ("accounts_role_grant_request", "target_employee_id"),
    ("accounts_role_grant_request", "requested_by_id"),
    ("accounts_role_grant_request", "decided_by_id"),
    ("accounts_role_grant_request", "executed_by_id"),
    ("accounts_role_grant_request", "approved_snapshot"),
    ("accounts_role_grant_request", "status"),
)
REQUIRED_CONSTRAINTS[ROLE_GRANT] = (
    ("accounts_role_grant_request", "acc_rgr_role_chk"),
    ("accounts_role_grant_request", "acc_rgr_status_chk"),
    ("accounts_role_grant_request", "acc_rgr_reason_chk"),
    ("accounts_role_grant_request", "acc_rgr_lifecycle_chk"),
    ("accounts_role_grant_request", "acc_rgr_maker_checker_chk"),
    ("accounts_role_grant_request", "acc_rgr_approver_not_target_chk"),
    ("accounts_role_grant_request", "acc_rgr_requester_not_target_chk"),
    ("accounts_role_grant_request", "acc_rgr_executor_not_target_chk"),
)
# accounts 0024: one open (PENDING or APPROVED) request per target user and role (partial unique)
REQUIRED_INDEXES["acc_rgr_one_open_per_target_role"] = (
    ROLE_GRANT,
    "accounts_role_grant_request",
    "(target_user_id, requested_role)",
    frozenset({"PENDING", "APPROVED"}),
)
REQUIRED_COLUMNS[DAILY_PROGRESS] = (
    ("performance_daily_progress_record", "employee_id"),
    ("performance_daily_progress_record", "business_date"),
    ("performance_daily_progress_record", "revision"),
    ("performance_daily_progress_record", "supersedes_id"),
    ("performance_daily_progress_record", "digest"),
    ("performance_daily_progress_remark", "kpi_id"),
)
# registered by the insurance model metadata (0001 / 0012); granted by accounts 0023 to the
# Insurance and Insurance Manager groups only (never to a user, never to Boss or Admin)
REQUIRED_PERMISSIONS[INS_INITIAL] = (("insurance", "access_prospects"),)
REQUIRED_PERMISSIONS[INS_RENEWAL] = (("insurance", "manage_renewals"),)
REQUIRED_PERMISSIONS[INS_ROLES] = (
    ("insurance", "access_prospects"),
    ("insurance", "manage_renewals"),
)
REQUIRED_FUNCTIONS[INS_TRIGGERS] = ("insurance_block_mutation", "insurance_protect_prospect")
REQUIRED_FUNCTIONS[INS_CONVERSION] = ("insurance_protect_prospect_source",)
REQUIRED_FUNCTIONS[DAILY_PROGRESS] = (
    "performance_daily_progress_record_guard",
    "performance_daily_progress_record_no_truncate",
)
for _name, (_table, _type, _key) in INSURANCE_GUARDED.items():
    REQUIRED_TRIGGERS.setdefault(_key, {})[_name] = (_table, "insurance_block_mutation", _type)
    NEW_TRIGGERS[_name] = _key
REQUIRED_TRIGGERS[INS_TRIGGERS]["insurance_prospect_protect"] = (
    "insurance_prospect",
    "insurance_protect_prospect",
    ROW_UD,
)
NEW_TRIGGERS["insurance_prospect_protect"] = INS_TRIGGERS
REQUIRED_TRIGGERS[INS_CONVERSION]["insurance_prospect_source_immutable"] = (
    "insurance_prospect",
    "insurance_protect_prospect_source",
    19,  # BEFORE UPDATE, per row (1 row + 2 before + 16 update)
)
NEW_TRIGGERS["insurance_prospect_source_immutable"] = INS_CONVERSION
REQUIRED_TRIGGERS[DAILY_PROGRESS] = {
    "performance_daily_progress_record_guard": (
        "performance_daily_progress_record",
        "performance_daily_progress_record_guard",
        ROW_IUD,
    ),
    "performance_daily_progress_record_no_truncate": (
        "performance_daily_progress_record",
        "performance_daily_progress_record_no_truncate",
        TRUNCATE_STATEMENT,
    ),
}
NEW_TRIGGERS["performance_daily_progress_record_guard"] = DAILY_PROGRESS
NEW_TRIGGERS["performance_daily_progress_record_no_truncate"] = DAILY_PROGRESS
REQUIRED_CONSTRAINTS[INS_INITIAL] = (
    ("insurance_option", "insurance_option_kind_code_uniq"),
    ("insurance_option", "insurance_option_code_upper_chk"),
    ("insurance_prospect", "ins_prospect_status_chk"),
    ("insurance_prospect", "ins_prospect_premium_nonneg_chk"),
    ("insurance_prospect", "ins_prospect_name_chk"),
    ("insurance_prospect_event", "ins_prospect_event_status_chk"),
)
REQUIRED_CONSTRAINTS[INS_FOLLOWUP] = (
    ("insurance_follow_up", "ins_followup_status_chk"),
    ("insurance_follow_up", "ins_followup_terminal_state_chk"),
)
REQUIRED_CONSTRAINTS[INS_APPROVAL] = (
    ("insurance_security_approval", "ins_sec_approval_reason_chk"),
    ("insurance_security_approval", "ins_sec_approval_decision_pair_chk"),
    ("insurance_security_approval", "ins_sec_approval_target_chk"),
)
REQUIRED_CONSTRAINTS[INS_CLIENT] = (
    ("insurance_client", "ins_client_required_chk"),
    ("insurance_policy_term", "ins_term_sequence_uniq"),
    ("insurance_policy_term", "ins_term_premium_nonneg_chk"),
    ("insurance_policy_term", "ins_term_sum_nonneg_chk"),
    ("insurance_policy_term", "ins_term_dates_chk"),
)
REQUIRED_CONSTRAINTS[INS_RENEWAL] = (
    ("insurance_renewal_case", "ins_rcase_renewed_details_chk"),
    ("insurance_renewal_case", "ins_rcase_closed_at_chk"),
    ("insurance_renewal_case", "ins_rcase_quote_nonneg_chk"),
    ("insurance_renewal_follow_up", "ins_rfu_completed_chk"),
    ("insurance_renewal_reminder", "ins_rrem_term_mile_uniq"),
)
REQUIRED_CONSTRAINTS[INS_CONVERSION] = (
    ("insurance_policy_term", "ins_term_anchor_day_chk"),
    ("insurance_policy_term", "ins_term_renewal_basis_chk"),
    ("insurance_prospect_conversion", "ins_conv_premium_nonneg_chk"),
)
REQUIRED_CONSTRAINTS[INS_CALL] = (
    ("insurance_client_call", "ins_client_call_required_chk"),
    ("insurance_client_call", "ins_client_call_type_chk"),
    ("insurance_client_call", "ins_client_call_outcome_chk"),
    ("insurance_client_call", "ins_client_call_duration_chk"),
)
REQUIRED_CONSTRAINTS[DAILY_PROGRESS] = (
    ("performance_daily_progress_record", "performance_daily_record_one_revision"),
    ("performance_daily_progress_record", "performance_daily_record_revision_chain"),
    ("performance_daily_progress_remark", "performance_one_daily_remark_per_kpi"),
    ("performance_daily_progress_remark", "performance_daily_remark_not_blank"),
)
# insurance 0009: at most one business receipt per source CRM transaction (partial unique index)
REQUIRED_INDEXES["ins_receipt_source_txn_uniq"] = (
    INS_RECEIPT,
    "insurance_business_receipt",
    "(source_transaction_id)",
    frozenset(),
)
REQUIRED_INDEX_WHERE["ins_receipt_source_txn_uniq"] = "source_transaction_id IS NOT NULL"

# D-13: function-definition integrity. For every function a migration of these apps installs or
# replaces, the history lists the migrations that DEFINE it, oldest first, as (migration, attribute
# of that migration module holding the SQL text). The live function body must equal, after
# normalization (comments removed, whitespace collapsed), the body defined by the LATEST migration
# in
# the history that is applied. This is the PRIMARY check: a function weakened by hand, or replaced
# by
# an older version, is reported even when it still contains the marker text. The markers
# (REQUIRED_FUNCTION_MARKERS) stay as a SECONDARY, readable hint.
# Facts only: the command reports NOT READY like every other required protection; it is not wired
# into CI or a deployment, and nothing here changes a database.
FUNCTION_HISTORY = {
    "portfolio_changes_product_guard": ((PF_TRIGGERS, "FORWARD"), (PF_ADMIN, "FORWARD")),
    "portfolio_changes_product_event_writer": ((PF_TRIGGERS, "FORWARD"),),
    "portfolio_changes_product_event_guard": ((PF_TRIGGERS, "FORWARD"),),
    "portfolio_changes_no_truncate": ((PF_TRIGGERS, "FORWARD"),),
    "portfolio_changes_product_category_active": ((PF_CATEGORY_GUARD, "FORWARD"),),
    "portfolio_holdings_check_actor": ((PH_TRIGGERS, "FORWARD"),),
    "portfolio_holdings_take_context": ((PH_TRIGGERS, "FORWARD"),),
    "portfolio_holdings_snapshot_digest": ((PH_TRIGGERS, "FORWARD"), (PH_DIGEST, "DISPATCHER")),
    "portfolio_holdings_snapshot_digest_v1": ((PH_DIGEST, "DIGEST_V1"),),
    "portfolio_holdings_snapshot_digest_v2": ((PH_DIGEST, "DIGEST_V2"),),
    "portfolio_holdings_dg": ((PH_DIGEST, "DIGEST_V2"),),
    "portfolio_holdings_snapshot_guard": (
        (PH_TRIGGERS, "FORWARD"),
        (PH_NO_PILOT, "FORWARD"),
        (PH_DIGEST, "GUARD_FUNCTION"),
        (PH_AUTHORSHIP, "GUARD_NEW"),
    ),
    "portfolio_holdings_snapshot_event_writer": ((PH_TRIGGERS, "FORWARD"),),
    "portfolio_holdings_snapshot_completeness": (
        (PH_TRIGGERS, "FORWARD"),
        (PH_POSTING, "COMPLETENESS_NEW"),
    ),
    "portfolio_holdings_snapshot_event_guard": ((PH_TRIGGERS, "FORWARD"),),
    "portfolio_holdings_line_guard": (
        (PH_TRIGGERS, "FORWARD"),
        (PH_AUTHORSHIP, "LINE_NEW"),
        (PH_POSTING, "LINE_NEW"),
    ),
    "portfolio_holdings_lot_guard": ((PH_TRIGGERS, "FORWARD"), (PH_AUTHORSHIP, "LOT_NEW")),
    "portfolio_holdings_mandate_guard": (
        (PH_TRIGGERS, "FORWARD"),
        (PH_AUTHORSHIP, "MANDATE_NEW"),
        (PH_POSTING, "MANDATE_NEW"),
    ),
    "portfolio_holdings_evidence_guard": (
        (PH_TRIGGERS, "FORWARD"),
        (PH_AUTHORSHIP, "EVIDENCE_NEW"),
        (PH_POSTING, "EVIDENCE_NEW"),
    ),
    "portfolio_holdings_ledger_guard": (
        (PH_LEDGER, "FORWARD"),
        (PH_EXEC, "LEDGER_GUARD_NEW"),
        (PH_SANCTION, "LEDGER_GUARD_NEW"),
    ),
    "portfolio_holdings_sip_movement_guard": ((PH_SIP, "FORWARD"),),
    **{
        name: ((PH_POSTING, "NEW_FUNCTIONS"),)
        for name in (
            "portfolio_holdings_has_declaration",
            "portfolio_holdings_evidence_refs",
            "portfolio_holdings_snapshot_post",
            "portfolio_holdings_posting_check",
        )
    },
    "portfolio_holdings_post_baseline": (
        (PH_POSTING, "NEW_FUNCTIONS"),
        (PH_EXEC, "POST_BASELINE_NEW"),
        (PC_REBASE, "FORWARD"),
        (PC_CANCEL, "FORWARD"),
    ),
    "portfolio_changes_task_guard": (
        (PC_GUARDS, "FORWARD"),
        (PC_SIP, "FORWARD"),
        (PC_ACTIONS, "FORWARD"),
        (PC_CANCEL, "FORWARD"),
    ),
    "portfolio_changes_cancellation_guard": ((PC_CANCEL, "FORWARD"),),
    **{
        name: ((PR_KRA, "FORWARD"),)
        for name in (
            "prkra_snapshot_guard",
            "prkra_snapshot_complete",
            "prkra_snapshot_client_guard",
            "prkra_no_truncate",
        )
    },
    # 0003 replaces the 0001 result guard (a result's official flag also needs resolved evidence)
    "prkra_result_guard": ((PR_KRA, "FORWARD"), (PR_KRA_RESOLUTION, "FORWARD")),
    "prkra_resolution_guard": ((PR_KRA_RESOLUTION, "FORWARD"),),
    "portfolio_changes_escalation_guard": ((PC_GUARDS, "FORWARD"), (PC_ESCALATE, "FORWARD")),
    "portfolio_changes_post_execution": (
        (PC_GUARDS, "FORWARD"),
        (PC_SIP, "FORWARD"),
        (PC_ACTIONS, "FORWARD"),
    ),
    "portfolio_changes_line_guard": ((PC_GUARDS, "FORWARD"), (PC_ACTIONS, "FORWARD")),
    **{
        name: ((PC_GUARDS, "FORWARD"),)
        for name in (
            "portfolio_changes_check_ops_actor",
            "portfolio_changes_involved",
            "portfolio_changes_task_review_check",
            "portfolio_changes_review_guard",
            "portfolio_changes_mandate_guard",
            "portfolio_changes_event_guard",
        )
    },
    "portfolio_holdings_pilot_guard": ((PH_TRIGGERS, "FORWARD"),),
    "portfolio_holdings_no_delete": ((PH_TRIGGERS, "FORWARD"),),
    "portfolio_holdings_no_truncate": ((PH_TRIGGERS, "FORWARD"),),
    **{
        name: ((PH_AUTHORSHIP, "NEW_FUNCTIONS"),)
        for name in (
            "portfolio_holdings_content_actor",
            "portfolio_holdings_record_content",
            "portfolio_holdings_in_independence_set",
            "portfolio_holdings_claim_mandates",
            "portfolio_holdings_append_only_from_trigger",
            "portfolio_holdings_authorship_unknown",
            "portfolio_holdings_one_verified",
        )
    },
}


def normalize_function_source(text):
    """Comments removed and every run of whitespace made one space: the comparison form."""
    import re

    return " ".join(re.sub(r"--[^\n]*", "", text).split())


def function_body(sql, name):
    """The body (between the dollar quotes) of `CREATE [OR REPLACE] FUNCTION name(` in a migration
    text; raises when it is not there, so a wrong history entry fails loudly in the tests."""
    import re

    found = re.search(r"CREATE (?:OR REPLACE )?FUNCTION\s+" + re.escape(name) + r"\s*\(", sql)
    if found is None:
        raise LookupError(f"function {name}() is not defined in that migration text")
    opening = sql.index("$$", found.end()) + 2
    return sql[opening : sql.index("$$", opening)]


def expected_function_body(key, attribute, function):
    """The normalized body migration `key` installs for `function` (read from the migration module,
    never from the database)."""
    module = importlib.import_module(f"apps.{key[0]}.migrations.{key[1]}")
    return normalize_function_source(function_body(getattr(module, attribute), function))


def expected_function_definition(function, applied, history=None):
    """(migration key, normalized body) of the latest APPLIED migration that defines `function`, or
    None when none of them is applied. `history` defaults to FUNCTION_HISTORY."""
    history = FUNCTION_HISTORY if history is None else history
    chosen = [(key, attribute) for key, attribute in history[function] if key in applied]
    if not chosen:
        return None
    key, attribute = chosen[-1]
    return key, expected_function_body(key, attribute, function)


# --- Integration release (Nov 2026): what the objects MEAN, not only that they exist ------------
# Every expectation is read from the approved source, never typed in a second place: the role
# grants from accounts 0023 (ADDED), the option seeds from insurance 0002 / 0010, the notification
# choices from notifications 0010, the priority SLA from configure_priority_sla.PRIORITY_SLA, the
# function bodies from the migrations that install them. Command._integration_facts() collects the
# live facts into catalog["integration"]; a caller that does not supply that key (the pure tests of
# the older sections) is simply not checked here.
INTEGRATION_FUNCTION_HISTORY = {
    "insurance_block_mutation": ((INS_TRIGGERS, "FORWARD"),),
    "insurance_protect_prospect": ((INS_TRIGGERS, "FORWARD"),),
    "performance_daily_progress_record_guard": (
        (DAILY_PROGRESS, "GUARD"),
        (DAILY_REPAIR, "GUARD_FUNCTION"),
    ),
    "performance_daily_progress_record_no_truncate": (
        (DAILY_PROGRESS, "NO_TRUNCATE"),
        (DAILY_REPAIR, "NO_TRUNCATE_FUNCTION"),
    ),
}
# Behavioural markers: fragments of the real bodies (checked on the whitespace-normalized source).
# A function whose body was replaced by a no-op (RETURN NEW / RETURN NULL) lacks every one of them.
INTEGRATION_FUNCTION_MARKERS = {
    # shared by every append-only / no-delete insurance guard: it only ever refuses
    "insurance_block_mutation": (
        "RAISE EXCEPTION",
        "is not allowed: this table is append-only",
        "TG_OP",
        "integrity_constraint_violation",
    ),
    "insurance_protect_prospect": (
        "IF TG_OP = 'DELETE' THEN",
        "insurance prospects cannot be deleted",
        "NEW.id <> OLD.id",
        "NEW.created_at <> OLD.created_at",
        "NEW.created_by_id <> OLD.created_by_id",
        "prospect serial number, creation time and creator are immutable",
        "RAISE EXCEPTION",
        "RETURN NEW",
    ),
    "performance_daily_progress_record_guard": (
        "IF TG_OP <> 'INSERT' THEN",
        "daily progress snapshots are append-only (no update, no delete)",
        "NEW.supersedes_id IS NOT NULL",
        "prior.employee_id <> NEW.employee_id",
        "prior.business_date <> NEW.business_date",
        "prior.revision <> NEW.revision - 1",
        "a correction must supersede the previous revision of the same day",
        "RAISE EXCEPTION",
        "RETURN NEW",
    ),
    "performance_daily_progress_record_no_truncate": (
        "RAISE EXCEPTION",
        "performance_daily_progress_record is never truncated",
        "integrity_constraint_violation",
    ),
}
# The groups whose grants are read (the three new roles, and Admin for the verification-rule
# permission); everything else about roles is the older sections' business.
INSURANCE_ROLE_GROUPS = ("Insurance", "Insurance Manager", "Loan")
ADMIN_GROUP = "Admin"
# Approved Portfolio design (verification 0003, settings DEPARTMENT_PORTFOLIO_VERIFIERS = ["OPS"],
# apps/org/department_access.DEFAULT_PORTFOLIO_VERIFIERS; a test pins the three together): the
# PORTFOLIO category is verified by the Operations department only, through a rule row (DEPARTMENT
# mode when seeded; the Admin may switch it to ASSIGNED). No role permission authorizes verifying
# or making a baseline; Admin / Boss manage the rule and can never verify it.
PORTFOLIO_CATEGORY = "PORTFOLIO"
APPROVED_PORTFOLIO_VERIFIER_DEPARTMENTS = frozenset({"OPS"})
PORTFOLIO_RULE_MODES = ("DEPARTMENT", "ASSIGNED")
MANAGE_VERIFICATION_RULES = "verification.manage_verification_rules"
# insurance 0012 seeds this task category (apps/insurance/renewal_services.TASK_CATEGORY_CODE)
INSURANCE_RENEWAL_CATEGORY = "INSURANCE_RENEWAL"
SLA_REQUIRED_RULE_TYPE = "DURATION"


def _migration_module(key):
    return importlib.import_module(f"apps.{key[0]}.migrations.{key[1]}")


def expected_role_grants():
    """{role: set of 'app.codename'}: exactly what accounts 0023 grants to its three groups."""
    return {role: set(codes) for role, codes in _migration_module(INS_ROLES).ADDED.items()}


def expected_insurance_seeds():
    """{migration key: set of (kind, code)} the insurance data migrations seed (0002, 0010)."""
    return {
        INS_SEED: {(kind, code) for kind, code, _ in _migration_module(INS_SEED).SEED},
        INS_TYPES: {("INSURANCE_TYPE", code) for code, _, _ in _migration_module(INS_TYPES).TYPES},
    }


def expected_notification_kinds():
    """The notification kind values notifications 0010 puts in the field's choices."""
    operation = _migration_module(INS_NOTIFICATION).Migration.operations[0]
    return {value for value, _ in operation.field.choices}


def expected_priority_sla():
    """((priority, rule code, minutes), ...): the policy configure_priority_sla applies."""
    from apps.sla.management.commands.configure_priority_sla import PRIORITY_SLA

    return tuple((priority, code, minutes) for priority, code, _name, minutes in PRIORITY_SLA)


def extra_role_grants(integration):
    """{role: sorted extra codes}: grants a group carries that accounts 0023 did not give it.
    Reported, never a failure (see check_integration_release)."""
    found = {}
    for role, expected in expected_role_grants().items():
        live = integration.get("group_grants", {}).get(role)
        if live is not None and live - expected:
            found[role] = sorted(live - expected)
    return found


def describe_priority_sla(integration):
    """Printable lines (facts only, never a failure) for the priority SLA mappings."""
    sla = integration.get("sla")
    if sla is None:
        return []
    if not sla["tables"]:
        return ["  priority SLA: the SLA tables do not exist yet (nothing to compare)"]
    parts, matches = [], True
    for priority, code, minutes in expected_priority_sla():
        mapping = sla["mappings"].get(priority)
        if mapping is None:
            parts.append(f"{priority}=unmapped")
            matches = False
            continue
        rule_code, active = mapping
        rule = sla["rules"].get(rule_code)
        lasts = f"{rule[0]}m" if rule else "no active rule"
        parts.append(f"{priority}={rule_code}/{lasts}{'' if active else ' (inactive)'}")
        matches = matches and active and rule_code == code and rule == (minutes, "DURATION")
    return [
        "  priority SLA (informational; strict check: cfs_precheck --require-sla): "
        + ", ".join(parts),
        "  priority SLA matches the configure_priority_sla policy: " + ("yes" if matches else "no"),
    ]


def check_priority_sla(sla):
    """Strict (opt-in) check: all four priority -> rule mappings exist and resolve to the expected
    rule code and duration. `sla` = {"tables": bool, "mappings": {priority: (rule_code, active)},
    "rules": {code of an ACTIVE rule: (duration_minutes, rule_type)}} or None (not collected)."""
    prefix = "--require-sla: "
    hint = "run configure_priority_sla (--dry-run first) after approval"
    if sla is None:
        return [("SLA", prefix + "the priority SLA facts were not collected")]
    if not sla["tables"]:
        return [("SLA", prefix + f"the sla_rule / sla_priority_rule tables do not exist ({hint})")]
    problems = []
    for priority, code, minutes in expected_priority_sla():
        want = f"{priority} -> {code} ({minutes} minutes)"
        mapping = sla["mappings"].get(priority)
        if mapping is None:
            problems.append(("SLA", prefix + f"no priority mapping for {want} ({hint})"))
            continue
        rule_code, active = mapping
        rule = sla["rules"].get(code)
        if not active:
            problems.append(("SLA", prefix + f"the mapping {want} is switched off"))
        elif rule_code != code:
            problems.append(("SLA", prefix + f"{priority} maps to {rule_code}, expected {want}"))
        elif rule is None:
            problems.append(("SLA", prefix + f"{want} has no active rule ({hint})"))
        elif rule[1] != SLA_REQUIRED_RULE_TYPE:
            problems.append(("SLA", prefix + f"rule {code} is a {rule[1]} rule, not DURATION"))
        elif rule[0] != minutes:
            problems.append(
                ("SLA", prefix + f"rule {code} lasts {rule[0]} minutes, expected {minutes}")
            )
    return problems


def check_integration_release(applied, integration, require_sla=False):
    """Pure check of the integration release's meaning. `applied` = set of (app, migration);
    `integration` = catalog["integration"]:
      function_sources {name: source}; group_grants {group: {'app.codename'}} (existing groups
      only); options {(kind, code)}; task_categories {code}; notification_kinds {value};
      verification {"rules": {category: mode}, "departments": {codes}, "protected": {codes}};
      sla {see check_priority_sla}.
    Returns (kind, text) problems. Each group of checks runs only once the migration that creates
    its objects is applied (a missing migration is reported by the caller). Policy: a MISSING grant
    fails; an EXTRA grant is only reported (extra_role_grants): the migration cannot remove it, and
    whether it is deliberate is the owner's call. SLA is checked ONLY when require_sla is true."""
    if integration is None:
        return check_priority_sla(None) if require_sla else []
    problems = []
    # the guard functions still do their job (markers first: a no-op body is named as such)
    for function in INTEGRATION_FUNCTION_HISTORY:
        expected = expected_function_definition(function, applied, INTEGRATION_FUNCTION_HISTORY)
        source = integration.get("function_sources", {}).get(function)
        if expected is None or source is None:
            continue  # its migration is not applied / the function is missing (reported already)
        key, body = expected
        label = f"{key[0]}.{key[1]}"
        normalized = normalize_function_source(source)
        absent = [m for m in INTEGRATION_FUNCTION_MARKERS[function] if m not in normalized]
        if absent:
            problems.append(
                (
                    "FUNCTION-DEFINITION",
                    f"{label}: function {function}() no longer enforces its rule (a no-op or "
                    f"weakened body; its source lacks: {', '.join(absent)})",
                )
            )
        elif normalized != body:
            problems.append(
                (
                    "FUNCTION-DEFINITION",
                    f"{label}: function {function}() does not match the definition this "
                    "migration installs (normalized comparison of the whole body)",
                )
            )
    # roles and grants (accounts 0023)
    if INS_ROLES in applied:
        grants = integration.get("group_grants", {})
        for role, expected in expected_role_grants().items():
            if role not in grants:
                problems.append(("GROUP", f"accounts.0023: the group {role} does not exist"))
                continue
            missing = sorted(expected - grants[role])
            if missing:
                problems.append(
                    (
                        "GROUP-GRANT",
                        f"accounts.0023: group {role} lacks {', '.join(missing)} "
                        "(a missing grant; extra grants are only reported)",
                    )
                )
    # option seeds, task category, notification kinds
    for key, wanted in expected_insurance_seeds().items():
        if key in applied:
            for kind, code in sorted(wanted - integration.get("options", set())):
                problems.append(
                    ("SEED", f"{key[0]}.{key[1]}: insurance option {kind} {code} is not seeded")
                )
    if INS_RENEWAL in applied and INSURANCE_RENEWAL_CATEGORY not in integration.get(
        "task_categories", set()
    ):
        problems.append(
            (
                "SEED",
                f"insurance.0012_renewal_cases: task category {INSURANCE_RENEWAL_CATEGORY} "
                "is not seeded",
            )
        )
    if INS_NOTIFICATION in applied:
        offered = integration.get("notification_kinds", set())
        lacking = sorted(expected_notification_kinds() - offered)
        if lacking:
            problems.append(
                (
                    "NOTIFICATION-KIND",
                    "notifications.0010_insurance_renewal_kinds: the notification model does not "
                    f"offer {', '.join(lacking)}",
                )
            )
    # the PORTFOLIO verification rule, department scope and permission mapping
    if PF_CATEGORY in applied:
        label = "verification.0003_portfolio_category"
        verification = integration.get("verification", {})
        mode = verification.get("rules", {}).get(PORTFOLIO_CATEGORY)
        if mode is None:
            problems.append(
                ("VERIFICATION-RULE", f"{label}: the PORTFOLIO verification rule is missing")
            )
        elif mode not in PORTFOLIO_RULE_MODES:
            problems.append(
                ("VERIFICATION-RULE", f"{label}: the PORTFOLIO rule has an unknown mode {mode!r}")
            )
        protected = set(verification.get("protected", ()))
        if protected != APPROVED_PORTFOLIO_VERIFIER_DEPARTMENTS:
            problems.append(
                (
                    "VERIFICATION-RULE",
                    f"{label}: the PORTFOLIO department scope is {sorted(protected)}, approved "
                    f"{sorted(APPROVED_PORTFOLIO_VERIFIER_DEPARTMENTS)} "
                    "(setting DEPARTMENT_PORTFOLIO_VERIFIERS)",
                )
            )
        known = verification.get("departments", set())
        for code in sorted(APPROVED_PORTFOLIO_VERIFIER_DEPARTMENTS - known):
            problems.append(
                ("VERIFICATION-RULE", f"{label}: the verifying department {code} does not exist")
            )
        if MANAGE_VERIFICATION_RULES not in integration.get("group_grants", {}).get(
            ADMIN_GROUP, ()
        ):
            problems.append(
                (
                    "VERIFICATION-RULE",
                    f"{label}: the {ADMIN_GROUP} group does not hold {MANAGE_VERIFICATION_RULES} "
                    "(nobody can manage the PORTFOLIO rule)",
                )
            )
    # opt-in strict priority SLA
    if require_sla:
        problems.extend(check_priority_sla(integration.get("sla")))
    return problems


# leave 0004 replaces leave_policy_version_guard() with the 0003 function plus the LWP carry-forward
# check; the live function source must carry these fragments of that check (0003's does not).
REQUIRED_FUNCTION_MARKERS = {
    LV_LWP: {
        "leave_policy_version_guard": (
            "NOT lt.generates_balance",
            "NEW.carry_forward_allowed IS DISTINCT FROM FALSE",
        )
    },
    # portfolio_changes 0002: the guard reads the per-operation actor and reason, and the event
    # guard refuses direct inserts (fragments of the sources the migration installs)
    PF_TRIGGERS: {
        "portfolio_changes_product_guard": (
            "portfolio_changes.actor_id",
            "portfolio_changes.reason",
        ),
        "portfolio_changes_product_event_guard": ("pg_trigger_depth() < 2",),
    },
    # portfolio_holdings 0002: the context function reads the per-operation actor and reason (the
    # snapshot guard calls it), the event guard refuses direct inserts, the completeness check
    # still tests lock-in evidence
    PH_TRIGGERS: {
        "portfolio_holdings_take_context": (
            "portfolio_holdings.actor_id",
            "portfolio_holdings.reason",
        ),
        "portfolio_holdings_snapshot_guard": ("portfolio_holdings_take_context",),
        "portfolio_holdings_snapshot_event_guard": ("pg_trigger_depth() < 2",),
        "portfolio_holdings_snapshot_completeness": (
            "lock-in evidence",
            "asserts it was active",
        ),
    },
}
# the current verified annual / manual entitlements that have no CREDIT entry yet (SELECT only)
MISSING_CREDITS_SQL = (
    "SELECT e.id FROM leave_entitlement e WHERE e.status = 'VERIFIED' AND e.kind <> 'REVOCATION' "
    "AND e.method <> 'MONTHLY_ACCRUAL' AND NOT EXISTS (SELECT 1 FROM leave_entitlement s "
    "WHERE s.supersedes_id = e.id AND s.status = 'VERIFIED') AND NOT EXISTS (SELECT 1 FROM "
    "leave_ledger_entry l WHERE l.entitlement_id = e.id AND l.entry_type = 'CREDIT') ORDER BY e.id"
)
# leave 0002 seeds exactly these leave types (reference data, no policy values)
REQUIRED_SEED_LEAVE_TYPES = ("CL", "SL", "EL", "LWP")

# leave 0007: read-only integrity checks (SELECT only). Each returns the ids of the offending
# rows; any row makes the run NOT READY (kind REQUEST-INTEGRITY). 'Today' is the IST date.
IST_TODAY = "(now() AT TIME ZONE 'Asia/Kolkata')::date"
_APPROVED_FAMILY = "('APPROVED', 'PARTIALLY_REVOKED', 'REVOKED', 'COMPLETED')"
REQUEST_INTEGRITY_SQL = {
    "charged_day_without_reservation": (
        "a charged approved day has no ledger reservation",
        "SELECT d.id FROM leave_request_day d WHERE d.charge_days > 0 "
        "AND d.status IN ('RESERVED', 'TAKEN', 'RELEASED') AND d.reserve_entry_id IS NULL "
        "ORDER BY d.id",
    ),
    "taken_day_without_consumption": (
        "a taken charged day has no ledger consumption",
        "SELECT d.id FROM leave_request_day d WHERE d.charge_days > 0 "
        "AND d.status = 'TAKEN' AND d.consume_entry_id IS NULL ORDER BY d.id",
    ),
    "unreferenced_ledger_entry": (
        "a leave-request ledger entry is referenced by no day of an approved request",
        "SELECT l.id FROM leave_ledger_entry l WHERE l.source_type = 'LEAVE_REQUEST' "
        "AND NOT EXISTS (SELECT 1 FROM leave_request_day d JOIN leave_request r "
        "ON r.id = d.request_id WHERE (d.reserve_entry_id = l.id OR d.consume_entry_id = l.id "
        "OR d.release_entry_id = l.id) AND r.status IN " + _APPROVED_FAMILY + ") ORDER BY l.id",
    ),
    "ended_day_not_consumed": (
        "a reserved day has ended (IST) and was not consumed",
        "SELECT d.id FROM leave_request_day d WHERE d.status = 'RESERVED' "
        "AND d.leave_date < " + IST_TODAY + " ORDER BY d.id",
    ),
    "taken_before_day_end": (
        "a day is marked taken before its IST day has ended",
        "SELECT d.id FROM leave_request_day d WHERE d.status = 'TAKEN' "
        "AND d.leave_date >= " + IST_TODAY + " ORDER BY d.id",
    ),
    "status_disagrees_with_days": (
        "a request status disagrees with the status its days imply",
        "SELECT r.id FROM leave_request r JOIN LATERAL (SELECT "
        "count(*) FILTER (WHERE status = 'RESERVED') AS n_res, "
        "count(*) FILTER (WHERE status = 'TAKEN') AS n_taken, "
        "count(*) FILTER (WHERE status = 'RELEASED') AS n_rel "
        "FROM leave_request_day WHERE request_id = r.id) c ON TRUE "
        "WHERE r.status IN " + _APPROVED_FAMILY + " AND r.status <> CASE "
        "WHEN c.n_res > 0 THEN (CASE WHEN c.n_rel > 0 THEN 'PARTIALLY_REVOKED' "
        "ELSE 'APPROVED' END) "
        "WHEN c.n_taken > 0 AND c.n_rel = 0 THEN 'COMPLETED' "
        "WHEN c.n_rel > 0 AND c.n_taken = 0 THEN 'REVOKED' "
        "ELSE 'PARTIALLY_REVOKED' END ORDER BY r.id",
    ),
}
OPEN_ESCALATIONS_SQL = "SELECT count(*) FROM leave_escalation WHERE status = 'OPEN'"
# active employees with a login whose HR department and HR group membership disagree
HR_MISMATCH_SQL = (
    "SELECT count(*) FILTER (WHERE d.code = 'HR' AND NOT h.in_hr), "
    "count(*) FILTER (WHERE d.code <> 'HR' AND h.in_hr) "
    "FROM org_employee e JOIN org_department d ON d.id = e.department_id "
    "CROSS JOIN LATERAL (SELECT EXISTS (SELECT 1 FROM accounts_user_groups ug "
    "JOIN auth_group g ON g.id = ug.group_id WHERE ug.user_id = e.user_id "
    "AND g.name = 'HR') AS in_hr) h WHERE e.is_active AND e.user_id IS NOT NULL"
)
# per new permission: active users holding it (directly or through a group) and groups that carry it
PERMISSION_HOLDERS_SQL = (
    "SELECT p.codename, (SELECT count(*) FROM accounts_user u WHERE u.is_active AND "
    "(EXISTS (SELECT 1 FROM accounts_user_user_permissions up WHERE up.user_id = u.id "
    "AND up.permission_id = p.id) OR EXISTS (SELECT 1 FROM accounts_user_groups ug "
    "JOIN auth_group_permissions gp ON gp.group_id = ug.group_id WHERE ug.user_id = u.id "
    "AND gp.permission_id = p.id))), (SELECT count(*) FROM auth_group_permissions gp "
    "WHERE gp.permission_id = p.id) FROM auth_permission p JOIN django_content_type ct "
    "ON ct.id = p.content_type_id WHERE ct.app_label = 'leave' AND p.codename = ANY(%s) "
    "ORDER BY p.codename"
)


def describe_request_facts(facts):
    """Printable lines for the leave-request facts (pure). `facts` = {"open_escalations": n,
    "hr_mismatch": (department_only, group_only), "holders": {codename: (users, groups)}}.
    Facts only: none of these lines is a failure."""
    holders = facts.get("holders", {})
    lines = [f"  open leave escalations: {facts.get('open_escalations', 0)}"]
    dept_only, group_only = facts.get("hr_mismatch", (0, 0))
    lines.append(
        "  HR classification mismatches (flagged for administrative review): "
        f"department HR without the HR role: {dept_only}; HR role outside the HR "
        f"department: {group_only}"
    )
    for code in ("view_leave_escalations", "resolve_leave_escalations"):
        users = holders.get(code, (0, 0))[0]
        note = (
            ""
            if users
            else " - OPERATIONAL CONDITION: nobody is designated; escalations "
            "stay visible to no one until a separately approved grant"
        )
        lines.append(f"  active users holding leave.{code}: {users}{note}")
    lines.append(
        "  holders of the new leave-request permissions (users / groups; expected "
        "none until the separately approved grant): "
        + ", ".join(
            f"{c}={holders.get(c, (0, 0))[0]}/{holders.get(c, (0, 0))[1]}"
            for c in REQUEST_PERMISSION_CODES
        )
    )
    return lines


def check_required_protections(applied, catalog, require_sla=False):
    """Pure check (no database access): `applied` is a set of (app, migration) keys and `catalog`
    describes the live schema:
      tables: set of table names; columns: set of (table, column); permissions: set of
      (app_label, codename); functions: set of names;
      triggers: {(table, name): (tgenabled flag, function name, tgtype)};
      indexes: {name: (table, definition)}; constraints: set of (table, constraint name);
      leave_types: set of seeded leave type codes.
    Returns a list of (kind, text) problems, empty when ready. The kind is one of MIGRATION,
    TABLE, COLUMN, PERMISSION, FUNCTION, TRIGGER (missing), TRIGGER-DISABLED (a required trigger
    that is not enabled - TRUNCATE guards included), TRIGGER-DEFINITION (not the trigger the
    migration created), INDEX, CONSTRAINT, SEED, FUNCTION-DEFINITION (the live function is not the
    version a migration installs; needs catalog["function_sources"] = {name: source}).
    The integration release's meaning checks (FUNCTION-DEFINITION of the insurance / Daily Progress
    guards, GROUP, GROUP-GRANT, SEED, NOTIFICATION-KIND, VERIFICATION-RULE, and SLA with
    require_sla) read catalog["integration"] (see check_integration_release)."""
    import re

    problems = []
    for app, name in REQUIRED_MIGRATIONS:
        if (app, name) not in applied:
            problems.append(("MIGRATION", f"{app}.{name} is not applied"))
    for key in CHECKED_WHEN_APPLIED:
        if key not in applied:
            continue  # a required one is reported above; its objects cannot be expected yet
        label = f"{key[0]}.{key[1]}"
        for table in REQUIRED_TABLES.get(key, ()):
            if table not in catalog["tables"]:
                problems.append(("TABLE", f"{label}: table {table} is missing"))
        for table, column in REQUIRED_COLUMNS.get(key, ()):
            if (table, column) not in catalog["columns"]:
                problems.append(("COLUMN", f"{label}: column {table}.{column} is missing"))
        for permission in REQUIRED_PERMISSIONS.get(key, ()):
            if permission not in catalog["permissions"]:
                problems.append(
                    ("PERMISSION", f"{label}: permission {'.'.join(permission)} is missing")
                )
        for table, name in REQUIRED_CONSTRAINTS.get(key, ()):
            if (table, name) not in catalog.get("constraints", set()):
                problems.append(("CONSTRAINT", f"{label}: constraint {name} on {table} is missing"))
        for function, markers in REQUIRED_FUNCTION_MARKERS.get(key, {}).items():
            source = catalog.get("function_sources", {}).get(function)
            if source is None:
                if function in catalog["functions"]:
                    problems.append(
                        (
                            "FUNCTION-DEFINITION",
                            f"{label}: the source of function {function}() was not read",
                        )
                    )
                continue  # a missing function is already reported above
            absent = [m for m in markers if m not in source]
            if absent:
                problems.append(
                    (
                        "FUNCTION-DEFINITION",
                        f"{label}: function {function}() is not the version this "
                        f"migration installs (its source lacks: {', '.join(absent)})",
                    )
                )
        if key == LV_LEDGER:
            for entitlement_id in catalog.get("ledger_missing_credits", ()):
                problems.append(
                    (
                        "RECONCILIATION",
                        f"{label}: verified entitlement {entitlement_id} has no ledger "
                        "credit (run leave_ledger_reconcile for the dry-run report; "
                        "posting needs separate approval)",
                    )
                )
        if key == LV_REQUEST:
            for name, ids in catalog.get("request_integrity", {}).items():
                if ids:
                    what = REQUEST_INTEGRITY_SQL[name][0]
                    problems.append(
                        (
                            "REQUEST-INTEGRITY",
                            f"{label}: {what}: {len(ids)} row(s), first ids {list(ids)[:5]}",
                        )
                    )
            facts = catalog.get("request_facts", {})
            viewers = facts.get("holders", {}).get("view_leave_escalations", (0, 0))[0]
            if facts.get("open_escalations", 0) and not viewers:
                problems.append(
                    (
                        "ESCALATION-AUTHORITY",
                        f"{label}: {facts['open_escalations']} escalation(s) are open "
                        "and no active user holds leave.view_leave_escalations",
                    )
                )
        if key == LV_SEED:
            for code in REQUIRED_SEED_LEAVE_TYPES:
                if code not in catalog.get("leave_types", set()):
                    problems.append(("SEED", f"{label}: leave type {code} is not seeded"))
        for function in REQUIRED_FUNCTIONS.get(key, ()):
            if function not in catalog["functions"]:
                problems.append(("FUNCTION", f"{label}: function {function}() is missing"))
        for trigger, (table, function, tgtype) in REQUIRED_TRIGGERS.get(key, {}).items():
            found = catalog["triggers"].get((table, trigger))
            if found is None:
                problems.append(("TRIGGER", f"{label}: trigger {trigger} on {table} is missing"))
                continue
            flag, found_function, found_type = found
            if flag not in ENABLED_FLAGS:
                state = "enabled for replica sessions only" if flag == "R" else "DISABLED"
                problems.append(
                    (
                        "TRIGGER-DISABLED",
                        f"{label}: trigger {trigger} on {table} is {state} "
                        f"(tgenabled={flag!r}); a protection that is switched off "
                        "protects nothing - ENABLE it",
                    )
                )
            wrong = []
            if found_function != function:
                wrong.append(f"runs {found_function}() instead of {function}()")
            if found_type != tgtype:
                wrong.append(f"has trigger type {found_type} instead of {tgtype}")
            if wrong:
                problems.append(
                    (
                        "TRIGGER-DEFINITION",
                        f"{label}: trigger {trigger} on {table} is not the trigger the "
                        "migration created: " + "; ".join(wrong),
                    )
                )
    # D-13, primary check: the live body of every function the Portfolio migrations install or
    # replace must equal the body of the latest APPLIED migration that defines it (normalized).
    for function in FUNCTION_HISTORY:
        expected = expected_function_definition(function, applied)
        if expected is None:
            continue  # none of its migrations is applied: nothing can be expected yet
        key, body = expected
        source = catalog.get("function_sources", {}).get(function)
        if source is None:
            if function in catalog["functions"]:
                problems.append(
                    (
                        "FUNCTION-DEFINITION",
                        f"{key[0]}.{key[1]}: the source of function {function}() was not read",
                    )
                )
            continue  # a missing function is already reported as FUNCTION
        if normalize_function_source(source) != body:
            problems.append(
                (
                    "FUNCTION-DEFINITION",
                    f"{key[0]}.{key[1]}: function {function}() does not match the definition this "
                    "migration installs (normalized comparison of the whole body)",
                )
            )
    for index, (key, table, columns, statuses) in REQUIRED_INDEXES.items():
        if key not in applied:
            continue
        label = f"{key[0]}.{key[1]}"
        found = catalog["indexes"].get(index)
        if found is None:
            problems.append(("INDEX", f"{label}: index {index} is missing"))
            continue
        found_table, definition = found
        key_part, _, where_part = definition.partition(" WHERE ")
        literals = frozenset(re.findall(r"'([^']+)'", where_part))
        wrong = []
        if found_table != table:
            wrong.append(f"table {found_table} (expected {table})")
        if "CREATE UNIQUE INDEX" not in definition:
            wrong.append("not UNIQUE")
        if columns not in key_part.split(" USING ", 1)[-1]:
            wrong.append(f"key is not {columns}")
        if literals != statuses:
            wrong.append(
                f"covers {sorted(literals) or 'every row'} (expected only {sorted(statuses)})"
            )
        needed = REQUIRED_INDEX_WHERE.get(index)
        if needed is not None and needed not in where_part:
            wrong.append(f"is not restricted to the rows where {needed}")
        if wrong:
            problems.append(
                ("INDEX", f"{label}: index {index} has the wrong definition: " + "; ".join(wrong))
            )
    problems.extend(check_integration_release(applied, catalog.get("integration"), require_sla))
    return problems


LARGE_TABLES = (
    "leads_lead",
    "leads_closure_request",
    "tasks_task",
    "tasks_assignment",
    "tasks_comment",
    "performance_monthly",
    "performance_monthly_kpi_score",
    "performance_monthly_component",
    "performance_monthly_task_credit",
    "audit_log",
    "clients_client",
    "clients_portfolio_review",
    "crm_business_transaction",
)


class Command(BaseCommand):
    help = "Read-only facts to review before migrating a database to this code."
    require_sla = False  # --require-sla (opt-in, strict); see handle()

    def add_arguments(self, parser):
        parser.add_argument("--boss-email", default="admin@example.com")
        parser.add_argument(
            "--require-sla",
            action="store_true",
            help=(
                "Strict, opt-in: also FAIL unless the four priority SLA mappings of "
                "configure_priority_sla (Critical 2h, High 4h, Medium 8h, Low 24h) exist and "
                "resolve to the expected rules. Without it the SLA state is only printed."
            ),
        )

    def _rows(self, sql, params=()):
        with connection.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def _exists(self, table):
        return self._rows("SELECT to_regclass(%s)", [table])[0][0] is not None

    def handle(self, *args, **options):
        out = self.stdout.write
        self.require_sla = bool(options.get("require_sla"))
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
            applied = {(m.app, m.name) for m in MigrationRecorder.Migration.objects.all()}
            out("== Migrations")
            for app, name in PREVIOUS:
                out(
                    f"  required before: {app}.{name}: "
                    f"{'applied' if (app, name) in applied else 'MISSING'}"
                )
            for app, name in NEW_MIGRATIONS:
                label = ROUND_OF.get((app, name), "18 Oct")
                state = "applied" if (app, name) in applied else "pending"
                out(f"  {label}: {app}.{name}: {state}")
            self._history(out, applied)

            if ("performance", "0008_policy_plans_seed") not in applied:
                self._seed_collisions(out)
            self._groups(out, applied)
            self._schema(out, applied)

            out("== Boss candidate (nothing is assigned here)")
            email = options["boss_email"].strip().lower()
            users = self._rows(
                "SELECT id, is_active FROM accounts_user WHERE lower(email) = %s", [email]
            )
            out(f"  accounts with {email}: {len(users)}")
            if len(users) == 1:
                uid, active = users[0]
                roles = [
                    r[0]
                    for r in self._rows(
                        "SELECT g.name FROM auth_group g JOIN accounts_user_groups ug "
                        "ON ug.group_id = g.id WHERE ug.user_id = %s ORDER BY g.name",
                        [uid],
                    )
                ]
                out(f"  active: {active}; roles: {roles}")
            boss = (
                self._rows(
                    "SELECT count(*) FROM accounts_user_groups ug JOIN auth_group g "
                    "ON g.id = ug.group_id WHERE g.name = 'Boss'"
                )[0][0]
                if self._rows("SELECT count(*) FROM auth_group WHERE name = 'Boss'")[0][0]
                else 0
            )
            out(f"  existing Boss members: {boss}")
            out("  (the Boss role is retired: accounts 0031 aborts unless this is 0)")

            out("== Users holding forbidden role pairs")
            from apps.accounts.roles import EXCLUSIVE_ROLE_PAIRS

            for a, b in EXCLUSIVE_ROLE_PAIRS:
                n = self._rows(
                    "SELECT count(*) FROM (SELECT ug.user_id FROM accounts_user_groups ug "
                    "JOIN auth_group g ON g.id = ug.group_id WHERE g.name IN (%s, %s) "
                    "GROUP BY ug.user_id HAVING count(*) = 2) x",
                    [a, b],
                )[0][0]
                if n:
                    out(f"  {a} + {b}: {n} user(s)")

            out("== Leads")
            out(
                "  leads by stage: "
                + str(
                    dict(
                        self._rows(
                            "SELECT stage, count(*) FROM leads_lead GROUP BY stage ORDER BY stage"
                        )
                    )
                )
            )
            shared = self._rows(
                "SELECT count(*) FROM (SELECT phone_normalized FROM leads_lead "
                "GROUP BY phone_normalized HAVING count(*) > 1) x"
            )[0][0]
            out(f"  phone numbers shared by several leads: {shared}")
            out(
                "  pending Not-Interested requests: "
                + str(
                    self._rows(
                        "SELECT count(*) FROM leads_closure_request WHERE status = 'PENDING'"
                    )[0][0]
                )
            )
            out(
                "  closure requests by status: "
                + str(
                    dict(
                        self._rows(
                            "SELECT status, count(*) FROM leads_closure_request "
                            "GROUP BY status ORDER BY 1"
                        )
                    )
                )
            )

            out("== KRA plans and months")
            for row in self._rows(
                "SELECT configuration, version, status, calculation_model "
                "FROM performance_weight_version ORDER BY 1, 2"
            ):
                out(f"  plan {row[0]} v{row[1]}: {row[2]} ({row[3]})")
            for row in self._rows(
                "SELECT status, count(*) FROM performance_monthly GROUP BY status ORDER BY 1"
            ):
                out(f"  months {row[0]}: {row[1]}")

            out("== Company calendar")
            cols = [
                r[0]
                for r in self._rows(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'calendar_business_calendar'"
                )
            ]
            window = "work_start" in cols
            out(f"  working-window columns present: {window}")
            if window:
                out(
                    "  window: "
                    + str(
                        self._rows(
                            "SELECT work_start, work_end FROM calendar_business_calendar "
                            "WHERE code = 'COMPANY'"
                        )
                    )
                )
            self._n_batch_prechecks(out)
            self._release_prechecks(out, applied)
            not_ready = self._required_protections(out, applied)
            transaction.set_rollback(True)
        out("Read-only check finished: nothing was changed.")
        if not_ready:
            raise CommandError(
                f"NOT READY: {len(not_ready)} required migration(s) or database protection(s) "
                "missing (see 'Required protections' above); nothing was changed."
            )

    # --- N-batch checks (27 Oct 2026, read-only) ------------------------------------------------

    def _n_batch_prechecks(self, out):
        out("== N3 constraint pre-check (must be 0 before migrating)")
        for label, sql in N3_CONSTRAINT_PRECHECKS:
            table = sql.split(" FROM ", 1)[1].split()[0]
            count = self._rows(sql)[0][0] if self._exists(table) else "table missing"
            out(f"  {label}: {count}")
        # User Management departments (27 Oct 2026): codes and counts only, no names.
        out("== Departments for User Management and department-wide verification")
        if self._exists("org_department") and self._exists("org_employee"):
            for code, total, active in self._rows(
                "SELECT d.code, COUNT(e.id), COUNT(e.id) FILTER (WHERE e.is_active) "
                "FROM org_department d LEFT JOIN org_employee e ON e.department_id = d.id "
                "WHERE d.code IN ('OPS', 'INS', 'LOAN') GROUP BY d.code ORDER BY d.code"
            ):
                out(f"  {code}: present; employees {total} (active {active})")
            found = {
                r[0]
                for r in self._rows(
                    "SELECT code FROM org_department WHERE code IN ('OPS', 'INS', 'LOAN')"
                )
            }
            missing = sorted({"OPS", "INS", "LOAN"} - found)
            out("  missing department codes: " + (", ".join(missing) or "none"))
            unlinked = self._rows(
                "SELECT COUNT(*) FROM accounts_user u WHERE u.is_active AND NOT EXISTS "
                "(SELECT 1 FROM org_employee e WHERE e.user_id = u.id)"
            )[0][0]
            out(f"  active logins without an employee record (no department): {unlinked}")

    # --- Round 3 checks (read-only) ---------------------------------------------------------

    def _history(self, out, applied):
        from django.db.migrations.loader import MigrationLoader

        out("== Migration history (project apps)")
        disk = {
            key
            for key in MigrationLoader(connection, ignore_no_migrations=True).disk_migrations
            if key[0] in PROJECT_APPS
        }
        applied_project = {key for key in applied if key[0] in PROJECT_APPS}
        unknown = sorted(applied_project - disk)
        pending = sorted(disk - applied_project)
        expected_pending = set(NEW_MIGRATIONS)
        out(f"  applied project migrations: {len(applied_project)}")
        out(
            "  applied but not in this code (hand-made or from another branch): "
            + (", ".join(f"{a}.{n}" for a, n in unknown) or "none")
        )
        out(
            "  not applied and not one of the new migrations (baseline gap): "
            + (
                ", ".join(f"{a}.{n}" for a, n in pending if (a, n) not in expected_pending)
                or "none"
            )
        )

    def _seed_collisions(self, out):
        out("== performance 0008 seed pre-check (0008 pending)")
        seed = importlib.import_module("apps.performance.migrations.0008_policy_plans_seed")
        codes = seed._seed_codes()
        kpis = [
            r[0]
            for r in self._rows(
                "SELECT code FROM performance_kpi WHERE code = ANY(%s) ORDER BY 1", [codes]
            )
        ]
        out("  colliding KPI codes: " + (", ".join(kpis) or "none"))
        plans = [
            f"{r[0]} v{r[1]}"
            for r in self._rows(
                "SELECT configuration, version FROM performance_weight_version "
                "WHERE configuration = ANY(%s) ORDER BY 1, 2",
                [list(seed.SEEDED_FAMILIES)],
            )
        ]
        out("  colliding plan versions: " + (", ".join(plans) or "none"))
        out(
            "  RM_BENCHMARK rules: "
            + str(
                self._rows(
                    "SELECT count(*) FROM performance_scoring_rule WHERE code = 'RM_BENCHMARK'"
                )[0][0]
            )
        )
        out(
            "  HR_BANDS schemes: "
            + str(
                self._rows("SELECT count(*) FROM performance_band_scheme WHERE code = 'HR_BANDS'")[
                    0
                ][0]
            )
        )
        kra = self._rows(
            "SELECT status FROM performance_band_scheme WHERE code = 'KRA_BANDS' AND version = 1"
        )
        out(f"  KRA_BANDS v1: {kra[0][0] if kra else 'MISSING'}")
        found = {r[0] for r in self._rows("SELECT code FROM org_department")}
        missing = [c for c in seed.SEED_DEPARTMENTS if c not in found]
        out("  departments missing: " + (", ".join(missing) or "none"))
        out(
            "  -> performance 0008 refuses to run while anything above is a collision or "
            "missing (Round 3)."
        )

    def _groups(self, out, applied):
        out("== Groups (roles)")
        for name in ("Boss", "MIS Executive"):
            members = self._rows(
                "SELECT count(*) FROM accounts_user_groups ug JOIN auth_group g "
                "ON g.id = ug.group_id WHERE g.name = %s",
                [name],
            )[0][0]
            out(f"  {name} members: {members}")
        if ("accounts", "0014_boss_mis_roles_and_grants") in applied:
            return
        grants = importlib.import_module(
            "apps.accounts.migrations.0014_boss_mis_roles_and_grants"
        ).ROLE_PERMISSIONS
        for role, codes in sorted(grants.items()):
            live = {
                f"{r[0]}.{r[1]}"
                for r in self._rows(
                    "SELECT ct.app_label, p.codename FROM auth_group g "
                    "JOIN auth_group_permissions gp ON gp.group_id = g.id "
                    "JOIN auth_permission p ON p.id = gp.permission_id "
                    "JOIN django_content_type ct ON ct.id = p.content_type_id WHERE g.name = %s",
                    [role],
                )
            }
            removed = sorted(live - set(codes))
            if removed:
                out(f"  {role}: accounts 0014 would REMOVE {', '.join(removed)}")
        out("  (no line above = no grant would be removed by accounts 0014)")

    # --- Release-readiness facts (2 Nov 2026, read-only) ---------------------------------------

    def _release_prechecks(self, out, applied):
        from django.conf import settings

        out("== Release readiness (settings and rules; counts and codes only, no secrets)")
        out(f"  ACTION_CENTER_ENABLED: {getattr(settings, 'ACTION_CENTER_ENABLED', False)}")
        leave_requests = getattr(settings, "LEAVE_REQUESTS_ENABLED", False) is True
        out(f"  LEAVE_REQUESTS_ENABLED: {leave_requests}")
        out(f"  REDEMPTIONS_ENABLED: {getattr(settings, 'REDEMPTIONS_ENABLED', False)}")
        from apps.portfolio_changes import flags as portfolio_flags

        out(f"  PORTFOLIO_BASELINE_ENABLED: {portfolio_flags.baseline_enabled()}")
        out(f"  PORTFOLIO_CHANGES_ENABLED: {portfolio_flags.changes_enabled()}")
        out(f"  PORTFOLIO switching enabled (both flags): {portfolio_flags.switching_enabled()}")
        if portfolio_flags.unsupported_combination():
            out(
                "  WARNING - unsupported Portfolio configuration: PORTFOLIO_CHANGES_ENABLED is on "
                "while PORTFOLIO_BASELINE_ENABLED is off. Switching stays closed (every new "
                "switching endpoint fails closed)."
            )
        out(f"  KYC_GATE_STAGES: {sorted(getattr(settings, 'KYC_GATE_STAGES', ()) or ())}")
        out(
            f"  IAP_R12_COUNTING: {getattr(settings, 'IAP_R12_COUNTING', 'n/a')} "
            f"(VERIFIED_ONLY review due {getattr(settings, 'IAP_R12_REVIEW_DUE_ON', 'n/a')})"
        )
        if ("verification", "0001_initial") in applied and self._exists("verification_rule"):
            from apps.verification import rules
            from apps.verification.models import VerificationCategory

            modes = dict(self._rows("SELECT category, mode FROM verification_rule"))
            categories = VerificationCategory.values
            out(
                "  verification rules: "
                + ", ".join(f"{c}={modes.get(c, 'unseeded')}" for c in categories)
            )
            out(
                "  active named verifiers (all categories): "
                + str(
                    self._rows("SELECT count(*) FROM verification_assignment WHERE is_active")[0][0]
                )
            )
            # The PORTFOLIO category's staff are deliberately NOT counted or listed here: its
            # eligibility is audited separately, with its own authorization, before activation.
            out(
                "  eligible verifiers now: "
                + ", ".join(
                    f"{c}={len(rules.current_verifiers(c))}"
                    for c in categories
                    if c != rules.PORTFOLIO
                )
            )
        else:
            out("  verification rules: not available (verification.0001 is not applied)")
        before, target = (
            ("performance", "0012_target_override_approval"),
            ("performance", "0013_target_override_guard_hardening"),
        )
        if (
            before in applied
            and target not in applied
            and self._exists("performance_target_override")
        ):
            module = importlib.import_module(
                "apps.performance.migrations.0013_target_override_guard_hardening"
            )
            from apps.performance.models import EmployeeTargetOverride

            applied_at = (
                MigrationRecorder.Migration.objects.filter(app=before[0], name=before[1])
                .values_list("applied", flat=True)
                .first()
            )
            try:
                with transaction.atomic():  # a failing query must not poison the whole check
                    found = module.problems(EmployeeTargetOverride, applied_at)
                out(
                    "  performance 0013 data check (must be empty before migrating): "
                    + ("; ".join(found) or "no override breaks the governance rules")
                )
            except Exception as error:  # noqa: BLE001 - reported, never raised
                out(f"  performance 0013 data check could not run: {type(error).__name__}")

    # --- Package 0 / Release A / Release B required protections (read-only) ---------------------

    def _catalog(self):
        """The live schema facts check_required_protections needs (PostgreSQL catalogs only)."""
        tables = {
            r[0]
            for r in self._rows(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
            )
        }
        columns = {
            (r[0], r[1])
            for r in self._rows(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema()"
            )
        }
        permissions = {
            (r[0], r[1])
            for r in self._rows(
                "SELECT ct.app_label, p.codename FROM auth_permission p "
                "JOIN django_content_type ct ON ct.id = p.content_type_id"
            )
        }
        functions = {
            r[0]
            for r in self._rows(
                "SELECT proname FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = current_schema()"
            )
        }
        triggers = {
            (r[0], r[1]): (r[2], r[3], r[4])
            for r in self._rows(
                "SELECT c.relname, t.tgname, t.tgenabled, p.proname, t.tgtype FROM pg_trigger t "
                "JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_proc p ON p.oid = t.tgfoid "
                "WHERE NOT t.tgisinternal"
            )
        }
        indexes = {
            r[0]: (r[1], r[2])
            for r in self._rows(
                "SELECT indexname, tablename, indexdef FROM pg_indexes "
                "WHERE schemaname = current_schema()"
            )
        }
        constraints = {
            (r[0], r[1])
            for r in self._rows(
                "SELECT c.relname, con.conname FROM pg_constraint con "
                "JOIN pg_class c ON c.oid = con.conrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema()"
            )
        }
        leave_types = (
            {r[0] for r in self._rows("SELECT code FROM leave_type")}
            if "leave_type" in tables
            else set()
        )
        wanted = sorted(
            {f for markers in REQUIRED_FUNCTION_MARKERS.values() for f in markers}
            | set(FUNCTION_HISTORY)
        )
        function_sources = {
            r[0]: r[1]
            for r in self._rows(
                "SELECT proname, prosrc FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = current_schema() AND proname = ANY(%s)",
                [wanted],
            )
        }
        # read-only reconciliation: current verified annual / manual entitlements with no credit
        # (monthly ones wait for Phase 6; superseded and revoked ones need no credit of their own)
        missing_credits = []
        if "leave_entitlement" in tables and "leave_ledger_entry" in tables:
            missing_credits = [r[0] for r in self._rows(MISSING_CREDITS_SQL)]
        integrity, facts = {}, {}
        request_tables = {
            "leave_request",
            "leave_request_day",
            "leave_request_event",
            "leave_escalation",
            "leave_ledger_entry",
        }
        if request_tables <= tables:
            integrity = {
                name: [r[0] for r in self._rows(sql)]
                for name, (_, sql) in REQUEST_INTEGRITY_SQL.items()
            }
            mismatch = (
                self._rows(HR_MISMATCH_SQL)[0]
                if ({"org_employee", "org_department"} <= tables)
                else (0, 0)
            )
            facts = {
                "open_escalations": self._rows(OPEN_ESCALATIONS_SQL)[0][0],
                "hr_mismatch": (mismatch[0], mismatch[1]),
                "holders": {
                    r[0]: (r[1], r[2])
                    for r in self._rows(PERMISSION_HOLDERS_SQL, [list(REQUEST_PERMISSION_CODES)])
                },
            }
        return {
            "tables": tables,
            "columns": columns,
            "permissions": permissions,
            "request_integrity": integrity,
            "request_facts": facts,
            "functions": functions,
            "triggers": triggers,
            "indexes": indexes,
            "constraints": constraints,
            "leave_types": leave_types,
            "function_sources": function_sources,
            "ledger_missing_credits": missing_credits,
            "integration": self._integration_facts(tables),
        }

    def _integration_facts(self, tables):
        """Live facts for check_integration_release (SELECT only; every table is looked up first so
        that a missing one never poisons the read-only transaction)."""
        from apps.notifications.models import Notification
        from apps.verification import rules as verification_rules

        function_sources = {
            r[0]: r[1]
            for r in self._rows(
                "SELECT proname, prosrc FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = current_schema() AND proname = ANY(%s)",
                [sorted(INTEGRATION_FUNCTION_HISTORY)],
            )
        }
        group_grants = {}
        if {"auth_group", "auth_group_permissions", "auth_permission"} <= tables:
            wanted = [*INSURANCE_ROLE_GROUPS, ADMIN_GROUP]
            for (name,) in self._rows("SELECT name FROM auth_group WHERE name = ANY(%s)", [wanted]):
                group_grants[name] = set()
            for name, app_label, codename in self._rows(
                "SELECT g.name, ct.app_label, p.codename FROM auth_group g "
                "JOIN auth_group_permissions gp ON gp.group_id = g.id "
                "JOIN auth_permission p ON p.id = gp.permission_id "
                "JOIN django_content_type ct ON ct.id = p.content_type_id "
                "WHERE g.name = ANY(%s)",
                [wanted],
            ):
                group_grants[name].add(f"{app_label}.{codename}")
        options = (
            {(r[0], r[1]) for r in self._rows("SELECT kind, code FROM insurance_option")}
            if "insurance_option" in tables
            else set()
        )
        task_categories = (
            {r[0] for r in self._rows("SELECT code FROM tasks_category")}
            if "tasks_category" in tables
            else set()
        )
        rule_modes = (
            dict(self._rows("SELECT category, mode FROM verification_rule"))
            if "verification_rule" in tables
            else {}
        )
        departments = (
            {r[0] for r in self._rows("SELECT code FROM org_department")}
            if "org_department" in tables
            else set()
        )
        sla = {"tables": {"sla_rule", "sla_priority_rule"} <= tables, "mappings": {}, "rules": {}}
        if sla["tables"]:
            sla["mappings"] = {
                r[0]: (r[1], r[2])
                for r in self._rows("SELECT priority, rule_code, is_active FROM sla_priority_rule")
            }
            sla["rules"] = {
                r[0]: (r[1], r[2])
                for r in self._rows(
                    "SELECT code, duration_minutes, rule_type FROM sla_rule WHERE is_active"
                )
            }
        return {
            "function_sources": function_sources,
            "group_grants": group_grants,
            "options": options,
            "task_categories": task_categories,
            "notification_kinds": {v for v, _ in Notification._meta.get_field("kind").choices},
            "verification": {
                "rules": rule_modes,
                "departments": departments,
                "protected": set(verification_rules.protected_departments(PORTFOLIO_CATEGORY)),
            },
            "sla": sla,
        }

    def _required_protections(self, out, applied):
        """Print the Package 0 / Release A / Release B readiness section; return its problems."""
        out("== Required protections (Package 0, Release A, Release B, Leave Phase 1)")
        out("  (also covers Leave Phases 2, 3 and 4: entitlements, ledger and leave requests)")
        out("  (and Portfolio Phase 1: Product Master tables, permission, guards and category)")
        out("  (and Portfolio holdings baseline 2A: snapshot tables, guards, permissions)")
        out("  (Portfolio function bodies are compared with the latest applied migration's text)")
        if connection.vendor != "postgresql":
            out(
                f"  not checked: the database backend is {connection.vendor}, not PostgreSQL "
                "(triggers and partial indexes are PostgreSQL objects)"
            )
            return []
        catalog = self._catalog()
        problems = check_required_protections(applied, catalog, require_sla=self.require_sla)
        integration = catalog.get("integration") or {}
        for role, codes in extra_role_grants(integration).items():
            out(
                f"  NOTE - group {role} carries grants accounts 0023 did not give it (reported, "
                f"not a failure): {', '.join(codes)}"
            )
        if self.require_sla:
            out("  --require-sla: the four priority SLA mappings are checked strictly")
        for line in describe_priority_sla(integration):
            out(line)
        if LV_REQUEST in applied and catalog.get("request_facts"):
            for line in describe_request_facts(catalog["request_facts"]):
                out(line)
        for kind, text in problems:
            out(f"  NOT READY - {kind}: {text}")
        if not problems:
            out(
                "  all required migrations are applied and their tables, columns, permission, "
                "functions, triggers and indexes are in place"
            )
        return problems

    def _schema(self, out, applied):
        out("== Schema")
        out(f"  server: {self._rows('SELECT version()')[0][0][:60]}")
        present = {r[0] for r in self._rows("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")}
        missing = [t for t in BASELINE_TRIGGERS if t not in present]
        out("  baseline triggers missing: " + (", ".join(missing) or "none"))
        newer = [
            t for t, migration in NEW_TRIGGERS.items() if migration in applied and t not in present
        ]
        out("  triggers of applied newer migrations missing: " + (", ".join(newer) or "none"))
        exists = [t for t in NEW_TABLES if self._exists(t)]
        out("  tables of the new migrations that already exist: " + (", ".join(exists) or "none"))
        if self._exists("portfolio_holdings_legacy_provenance"):
            # facts only (never a failure): historical baselines kept with INCOMPLETE provenance
            total, verified = self._rows(
                "SELECT count(*), count(*) FILTER (WHERE s.status = 'VERIFIED') "
                "FROM portfolio_holdings_legacy_provenance l "
                "JOIN portfolio_holdings_snapshot s ON s.id = l.snapshot_id"
            )[0]
            out(
                f"  baseline snapshots with incomplete historical provenance: {total} "
                f"({verified} verified, kept unchanged; open ones cannot be verified)"
            )
        for table in LARGE_TABLES:
            if self._exists(table):
                out(f"  rows in {table}: {self._rows(f'SELECT count(*) FROM {table}')[0][0]}")
