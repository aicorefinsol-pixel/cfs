"""Performance permission codes (Phase 7.1). Grants: apps/accounts/roles.py."""

CONFIGURE_KPIS = "performance.configure_kpis"  # HR: drafts, plan defaults, employee overrides
APPROVE_KPI_CONFIG = "performance.approve_kpi_config"  # Admin: activate / retire configuration
MANAGE_PERFORMANCE = "performance.manage_performance"  # HR: monthly review (Phase 7.2/7.3)
FINALIZE_PERFORMANCE = "performance.finalize_performance"  # HR (Phase 7.3)
REOPEN_PERFORMANCE = "performance.reopen_performance"  # HR, Admin (Phase 7.3)
CONFIGURE_HR_KPIS = "performance.configure_hr_kpis"  # HR: the HR department's plans (D-02)
REVIEW_HR_PERFORMANCE = "performance.review_hr_performance"  # HR: HR employees' months (D-03)
ENTER_KPI_ACTUALS = "performance.enter_kpi_actuals"  # MIS Executive: evidence-backed actuals
# Package 0 / A1: recording a final R08-style business decision (status + decision-register
# reference) on a plan line. Intended ONLY for the named approver's verified account; it is in
# NO role grant (apps/accounts/roles.py is untouched) and is assigned to a user as a separate,
# deliberate data step. It is not the activation authority (APPROVE_KPI_CONFIG stays that).
RECORD_KPI_BUSINESS_DECISION = "performance.record_kpi_business_decision"

# Package 0: constant only. No permission row exists for it (that needs a migration) and no role
# is granted it (apps/accounts/roles.py is untouched), so nothing enforces it yet.
VIEW_PARAMS_INTEGRITY = "performance.view_params_integrity"  # read the params integrity report

# The department whose plans and months need the HR permissions (org seed 0002).
HR_DEPARTMENT_CODE = "HR"

# Who may read the KRA configuration.
CONFIG_READERS = (CONFIGURE_KPIS, APPROVE_KPI_CONFIG, CONFIGURE_HR_KPIS)
# Who may ask which plan applies to an employee.
RESOLUTION_READERS = (CONFIGURE_KPIS, APPROVE_KPI_CONFIG, MANAGE_PERFORMANCE)
# Phase 7.3: who may read KRA months, blockers, leave / task exceptions and annual figures
# (HR, and Admin read-only). Writes: MANAGE_PERFORMANCE, finalize: FINALIZE_PERFORMANCE,
# reopen: REOPEN_PERFORMANCE.
REVIEW_READERS = (MANAGE_PERFORMANCE, FINALIZE_PERFORMANCE, REOPEN_PERFORMANCE)
