"""Role names and Phase 1 permission codes: the single source for code and tests.

The latest role-seed migration (currently 0030, built on 0014 plus later grant changes) keeps a
frozen copy of the grants of every role it knows; a test checks they match this module. The Boss
role is retired (see BOSS below): it is no longer defined here, and the frozen copy keeps the
legacy Boss group only because the applied history (0014) created it.
Changing a role's permissions needs a new migration and business approval.
"""

EMPLOYEE = "Employee"
OPERATIONS_MANAGER = "Operations Manager"
HR = "HR"
ADMIN = "Admin"
# Lead Management (approved C-4): exactly two roles, both held on top of Employee.
DIGITAL_MARKETING_EXECUTIVE = "Digital Marketing Executive"
RELATIONSHIP_MANAGER = "Relationship Manager"
# RETIRED (Nov 2026 owner decision): the Boss role is no longer a defined role. It is not in
# ROLE_NAMES, has no default grants in ROLE_PERMISSIONS, is never created or repopulated by a
# fresh-install definition, and no one may be given it through user management. HR now holds the
# HR KPI configuration and HR performance review permissions, Admin the incentive configuration
# and the final Portfolio Review decision; accounts.manage_boss_role stays granted to nobody.
# The name remains ONLY so the retained guards (is_boss, _require_boss_authority, the portfolio
# "never a Boss" decision rule) and the historical migrations keep working for a legacy group.
BOSS = "Boss"
# Approved D-05: enters evidence-backed KPI actuals and verifies transactions; nothing else.
MIS_EXECUTIVE = "MIS Executive"
# Insurance (Nov 2026; accounts 0023): an independently assignable role, never a department rule and
# never implied by Admin or Boss. It opens only the Insurance records ASSIGNED to the user (see
# apps/insurance/access.py and scope.py).
INSURANCE = "Insurance"
# Renewal management on top of the Insurance role. It never widens what the user may see beyond the
# Insurance scope (owner decision on team-wide visibility is still open).
INSURANCE_MANAGER = "Insurance Manager"
# The Loan role: the Employee role's own-task and own-responsibility pages, nothing else.
LOAN = "Loan"

ROLE_NAMES = (
    EMPLOYEE,
    OPERATIONS_MANAGER,
    HR,
    ADMIN,
    DIGITAL_MARKETING_EXECUTIVE,
    RELATIONSHIP_MANAGER,
    MIS_EXECUTIVE,
    INSURANCE,
    INSURANCE_MANAGER,
    LOAN,
)

PERM_MANAGE_USERS = "accounts.manage_users"
PERM_VIEW_AUDIT_LOG = "audit.view_audit_log"
PERM_ACCESS_INSURANCE_PROSPECTS = "insurance.access_prospects"
PERM_MANAGE_INSURANCE_RENEWALS = "insurance.manage_renewals"

# Phase 2 org permissions (approved Q7/Q8; codes live in apps/org/perms.py).
PERM_VIEW_ALL_EMPLOYEES = "org.view_all_employees"
PERM_VIEW_TEAM_EMPLOYEES = "org.view_team_employees"
PERM_MANAGE_EMPLOYEES = "org.manage_employees"
PERM_LINK_EMPLOYEE_LOGIN = "org.link_employee_login"
PERM_MANAGE_DEPARTMENTS = "org.manage_departments"

# Phase 3 task permissions (codes live in apps/tasks/perms.py). tasks.assign was granted to
# no role in Phase 3; the approved Phase 4 decision grants it to every task-creating role.
PERM_CREATE_TASK = "tasks.create_task"
PERM_ASSIGN_TASK = "tasks.assign"
PERM_VIEW_ALL_TASKS = "tasks.view_all_tasks"
PERM_VIEW_TEAM_TASKS = "tasks.view_team_tasks"
PERM_MANAGE_TEAM_TASKS = "tasks.manage_team_tasks"
PERM_MANAGE_ALL_TASKS = "tasks.manage_all_tasks"

# Phase 4 task assignment & hand-off.
PERM_EDIT_ALL_TASKS = "tasks.edit_all_tasks"
PERM_DELETE_TASK = "tasks.delete_task"
PERM_MANAGE_TASK_CATEGORIES = "tasks.manage_task_categories"

# Phase 5 responsibilities, recurring schedules and the Company Calendar.
PERM_VIEW_ALL_RESPONSIBILITIES = "recurring.view_all_responsibilities"
PERM_MANAGE_TEAM_RESPONSIBILITIES = "recurring.manage_team_responsibilities"
PERM_MANAGE_ALL_RESPONSIBILITIES = "recurring.manage_all_responsibilities"
PERM_MANAGE_SCHEDULES = "recurring.manage_schedules"
PERM_MANAGE_COMPANY_CALENDAR = "calendars.manage_company_calendar"

# Phase 6 SLA foundation: supersede SLA rules, set company work_end / login fallback time.
PERM_MANAGE_SLA_RULES = "sla.manage_sla_rules"

# Phase 9 overdue cases (approved Q4). Employees answer their own cases without a permission.
PERM_VIEW_ALL_OVERDUE_CASES = "overdue.view_all_cases"
PERM_REVIEW_TEAM_OVERDUE_CASES = "overdue.review_team_cases"
PERM_REVIEW_ALL_OVERDUE_CASES = "overdue.review_all_cases"

# Phase 7.1 performance (codes live in apps/performance/perms.py; approved P11: HR owns the
# monthly review, Admin approves configuration; the Operations Manager has none of these).
PERM_CONFIGURE_KPIS = "performance.configure_kpis"
PERM_APPROVE_KPI_CONFIG = "performance.approve_kpi_config"
PERM_MANAGE_PERFORMANCE = "performance.manage_performance"
PERM_FINALIZE_PERFORMANCE = "performance.finalize_performance"
PERM_REOPEN_PERFORMANCE = "performance.reopen_performance"

# Lead Management (codes live in apps/leads/perms.py). Source visibility (C-1) is only
# view_lead_source: Digital Marketing Executive and Admin. HR and RM never hold it. Admin is
# view-only by default (approved O-12).
PERM_CREATE_LEAD = "leads.create_lead"
PERM_EDIT_LEAD_DETAILS = "leads.edit_lead_details"
PERM_OVERRIDE_DUPLICATE = "leads.override_duplicate"
PERM_ASSIGN_LEAD = "leads.assign_lead"
PERM_DECIDE_CLOSURE = "leads.decide_closure"
PERM_VIEW_ALL_LEADS = "leads.view_all_leads"
PERM_VIEW_LEAD_SOURCE = "leads.view_lead_source"
PERM_WORK_OWN_LEADS = "leads.work_own_leads"
PERM_VIEW_OWN_TASKS = "tasks.view_own_tasks"
PERM_VIEW_OWN_RESPONSIBILITIES = "recurring.view_own_responsibilities"
PERM_IMPORT_LEADS = "leads.import_leads"

# HR KPI authority (owner decision: HR holds the two HR permissions; D-02/D-03 originally named
# Boss), the retired Boss-management permission (granted to no role) and the MIS role (D-05).
PERM_MANAGE_BOSS_ROLE = "accounts.manage_boss_role"
PERM_CONFIGURE_HR_KPIS = "performance.configure_hr_kpis"
PERM_REVIEW_HR_PERFORMANCE = "performance.review_hr_performance"
PERM_ENTER_KPI_ACTUALS = "performance.enter_kpi_actuals"

# Clients and portfolio (codes live in apps/clients/perms.py).
PERM_WORK_OWN_CLIENTS = "clients.work_own_clients"
PERM_VIEW_ALL_CLIENTS = "clients.view_all_clients"
PERM_MANAGE_ALL_CLIENTS = "clients.manage_all_clients"
PERM_REASSIGN_CLIENT = "clients.reassign_client"
PERM_DEACTIVATE_CLIENT = "clients.deactivate_client"
PERM_OVERRIDE_DUPLICATE_MOBILE = "clients.override_duplicate_mobile"
PERM_APPROVE_PORTFOLIO_REVIEW = "clients.approve_portfolio_review"
PERM_RECOMMEND_PORTFOLIO_REVIEW = "clients.recommend_portfolio_review"  # Release B (accounts 0019)
PERM_MANAGE_CLIENT_OPTIONS = "clients.manage_client_options"
PERM_UPDATE_KYC = "clients.update_kyc"
PERM_ADD_OWN_CLIENT = "clients.add_own_client"  # RM Add Client (accounts 0025, RM role only)

# CRM: activities, meetings, IAPs, pipeline and transactions (codes in apps/crm/perms.py).
PERM_WORK_OWN_ACTIVITIES = "crm.work_own_activities"
PERM_VIEW_ALL_ACTIVITIES = "crm.view_all_activities"
PERM_VERIFY_TRANSACTION = "crm.verify_transaction"
PERM_MANAGE_VERIFICATION_RULES = "verification.manage_verification_rules"  # P2 (27 Oct 2026)
# Portfolio redesign (Nov 2026): Admin only. A Boss also holds Admin, so every check is paired
# with an explicit non-Boss test (portfolio_changes.access.can_manage_products).
PERM_MANAGE_PRODUCTS = "portfolio_changes.manage_products"
# Portfolio holdings baseline (Phase 2A, Nov 2026): Admin only, never a Boss (explicit non-Boss
# checks in portfolio_holdings.access). RESOLVE covers acknowledging AND manual resolution.
PERM_APPROVE_PILOT_SCOPE = "portfolio_holdings.approve_pilot_scope"
PERM_RESOLVE_BASELINE_ESCALATIONS = "portfolio_holdings.resolve_baseline_escalations"
PERM_VERIFY_IAP_SESSION = "crm.verify_iap_session"  # N5 (27 Oct 2026): HR verifies IAP evidence
PERM_MANAGE_CRM_OPTIONS = "crm.manage_crm_options"
PERM_VIEW_RM_DASHBOARDS = "crm.view_rm_dashboards"

# Incentives (codes in apps/incentives/perms.py).
PERM_VIEW_OWN_INCENTIVES = "incentives.view_own_incentives"
PERM_VIEW_INCENTIVES = "incentives.view_incentives"
PERM_CONFIGURE_INCENTIVES = "incentives.configure_incentives"
PERM_APPROVE_INCENTIVE = "incentives.approve_incentive"
PERM_MARK_INCENTIVE_PAID = "incentives.mark_incentive_paid"
PERM_HOLD_INCENTIVE = "incentives.hold_incentive"

# Role pairs one user may not hold together (approved O-11), so that role assignment cannot
# defeat the source-confidentiality rule. Enforced when a combination is newly created.
EXCLUSIVE_ROLE_PAIRS = (
    (RELATIONSHIP_MANAGER, DIGITAL_MARKETING_EXECUTIVE),
    (HR, DIGITAL_MARKETING_EXECUTIVE),
    (HR, ADMIN),
    # Legacy pairs of the retired Boss role (inert: Boss can no longer be assigned).
    (BOSS, HR),
    (BOSS, RELATIONSHIP_MANAGER),
    (BOSS, DIGITAL_MARKETING_EXECUTIVE),
    # MIS verifies RM business and enters actuals HR reviews: never the same person.
    (MIS_EXECUTIVE, RELATIONSHIP_MANAGER),
    (MIS_EXECUTIVE, DIGITAL_MARKETING_EXECUTIVE),
    (MIS_EXECUTIVE, HR),
)

ROLE_PERMISSIONS = {
    # Phase 4: every task-creating role may assign across users and departments.
    EMPLOYEE: (PERM_CREATE_TASK, PERM_ASSIGN_TASK),
    # Team-scoped audit access (approved choice C) arrives in the next Phase 2 step.
    OPERATIONS_MANAGER: (
        PERM_VIEW_TEAM_EMPLOYEES,
        PERM_CREATE_TASK,
        PERM_VIEW_TEAM_TASKS,
        PERM_MANAGE_TEAM_TASKS,
        PERM_ASSIGN_TASK,
        PERM_MANAGE_TEAM_RESPONSIBILITIES,
        PERM_REVIEW_TEAM_OVERDUE_CASES,
    ),
    # Phase 4: HR views, creates, edits, reassigns and deletes any task; it does NOT cancel,
    # block/unblock or verify (those stay with the manage_*_tasks permissions).
    HR: (
        PERM_VIEW_AUDIT_LOG,
        PERM_VIEW_ALL_EMPLOYEES,
        PERM_MANAGE_EMPLOYEES,
        PERM_VIEW_ALL_TASKS,
        PERM_CREATE_TASK,
        PERM_ASSIGN_TASK,
        PERM_EDIT_ALL_TASKS,
        PERM_DELETE_TASK,
        PERM_VIEW_ALL_RESPONSIBILITIES,
        PERM_MANAGE_ALL_RESPONSIBILITIES,  # Phase A (D1): HR manages organisation-wide
        PERM_VIEW_ALL_OVERDUE_CASES,
        PERM_REVIEW_ALL_OVERDUE_CASES,
        PERM_CONFIGURE_KPIS,
        PERM_MANAGE_PERFORMANCE,
        PERM_FINALIZE_PERFORMANCE,
        PERM_REOPEN_PERFORMANCE,
        PERM_VERIFY_IAP_SESSION,  # N5 (27 Oct 2026; accounts 0015, additive)
        # Dec 2026 (accounts 0025): HR owns the company calendar; Admin and Boss read it only.
        PERM_MANAGE_COMPANY_CALENDAR,
        # Owner decision (accounts 0030, additive): HR configures the HR department's KPI plans and
        # reviews HR employees' months. The review permission keeps HR out of department-derived
        # verifier access (org.department_access.SEPARATED_PERMISSIONS), as for HR's other KRA
        # permissions.
        PERM_CONFIGURE_HR_KPIS,
        PERM_REVIEW_HR_PERFORMANCE,
    ),
    ADMIN: (
        PERM_MANAGE_USERS,
        PERM_VIEW_AUDIT_LOG,
        PERM_VIEW_ALL_EMPLOYEES,
        PERM_MANAGE_EMPLOYEES,
        PERM_LINK_EMPLOYEE_LOGIN,
        PERM_MANAGE_DEPARTMENTS,
        PERM_CREATE_TASK,
        PERM_VIEW_ALL_TASKS,
        PERM_MANAGE_ALL_TASKS,
        PERM_MANAGE_SLA_RULES,
        PERM_DELETE_TASK,
        PERM_MANAGE_TASK_CATEGORIES,
        PERM_VIEW_ALL_RESPONSIBILITIES,
        PERM_MANAGE_ALL_RESPONSIBILITIES,
        PERM_MANAGE_SCHEDULES,
        PERM_VIEW_ALL_OVERDUE_CASES,
        PERM_REVIEW_ALL_OVERDUE_CASES,
        PERM_APPROVE_KPI_CONFIG,
        PERM_REOPEN_PERFORMANCE,
        PERM_VIEW_ALL_LEADS,
        PERM_VIEW_LEAD_SOURCE,
        # D-02: Admin configures (and activates) NON-HR plans; HR-department plans need
        # configure_hr_kpis, held by HR (accounts 0030).
        PERM_CONFIGURE_KPIS,
        # Clients (Stage B: Admin manages all clients; D-21 approves portfolio reviews).
        PERM_VIEW_ALL_CLIENTS,
        PERM_MANAGE_ALL_CLIENTS,
        PERM_REASSIGN_CLIENT,
        PERM_DEACTIVATE_CLIENT,
        PERM_OVERRIDE_DUPLICATE_MOBILE,
        PERM_APPROVE_PORTFOLIO_REVIEW,
        # 30 Oct 2026 (accounts 0020): Admin-only portfolio review - the Admin also recommends or
        # returns a submitted proposal (a Boss holder is refused by the service and the database).
        PERM_RECOMMEND_PORTFOLIO_REVIEW,
        PERM_MANAGE_CLIENT_OPTIONS,
        # K1 (28 Oct 2026; accounts 0018): no clients.update_kyc - KYC is recorded only by the
        # Operations department verifiers; Admin manages WHO verifies (Verification rules).
        PERM_VIEW_ALL_ACTIVITIES,
        PERM_MANAGE_CRM_OPTIONS,
        PERM_VIEW_RM_DASHBOARDS,
        PERM_VIEW_INCENTIVES,
        PERM_CONFIGURE_INCENTIVES,  # owner decision (accounts 0030, additive): was Boss only
        PERM_APPROVE_INCENTIVE,
        PERM_MARK_INCENTIVE_PAID,
        PERM_HOLD_INCENTIVE,
        PERM_MANAGE_VERIFICATION_RULES,  # P2 (27 Oct 2026; accounts 0017, additive)
        PERM_MANAGE_PRODUCTS,  # Portfolio redesign (Nov 2026; accounts 0021, additive)
        PERM_APPROVE_PILOT_SCOPE,  # Portfolio holdings baseline (Phase 2A; accounts 0022)
        PERM_RESOLVE_BASELINE_ESCALATIONS,  # (Phase 2A; accounts 0022)
    ),
    DIGITAL_MARKETING_EXECUTIVE: (
        PERM_CREATE_LEAD,
        PERM_EDIT_LEAD_DETAILS,
        PERM_OVERRIDE_DUPLICATE,
        PERM_ASSIGN_LEAD,
        PERM_DECIDE_CLOSURE,
        PERM_VIEW_ALL_LEADS,
        PERM_VIEW_LEAD_SOURCE,
        PERM_VIEW_OWN_TASKS,
        PERM_VIEW_OWN_RESPONSIBILITIES,
        PERM_CREATE_TASK,
        PERM_ASSIGN_TASK,
        PERM_IMPORT_LEADS,
    ),
    RELATIONSHIP_MANAGER: (
        PERM_WORK_OWN_LEADS,
        PERM_VIEW_OWN_TASKS,
        PERM_VIEW_OWN_RESPONSIBILITIES,
        PERM_CREATE_TASK,
        PERM_ASSIGN_TASK,
        PERM_WORK_OWN_CLIENTS,
        PERM_WORK_OWN_ACTIVITIES,
        PERM_VIEW_OWN_INCENTIVES,
        PERM_ADD_OWN_CLIENT,
    ),
    # No BOSS entry: the role is retired (see BOSS above). Its former duties belong to HR (HR KPI
    # configuration and review), Admin (incentive configuration, Portfolio Review decisions).
    # D-05: evidence-backed KPI actuals; read access to the clients and activities it checks. No
    # configuration, finalization or user rights. P1 (27 Oct 2026; accounts 0016): transaction
    # verification and KYC are no longer role-wide - an MIS employee verifies only through the
    # department rule (an MIS Executive filed under Operations verifies Operations' buckets and
    # KYC), so no MIS login can cross the Operations / Insurance / Loan boundary.
    MIS_EXECUTIVE: (
        PERM_ENTER_KPI_ACTUALS,
        PERM_VIEW_ALL_CLIENTS,
        PERM_VIEW_ALL_ACTIVITIES,
    ),
    # Insurance (accounts 0023, additive): the module permission plus the common own-task pages and
    # the Employee role's two task permissions (create a task; assign it to any active employee).
    # No client, audit, user or Boss permission.
    INSURANCE: (
        PERM_ACCESS_INSURANCE_PROSPECTS,
        PERM_VIEW_OWN_RESPONSIBILITIES,
        PERM_VIEW_OWN_TASKS,
        PERM_CREATE_TASK,
        PERM_ASSIGN_TASK,
    ),
    # Effective only together with the Insurance role (apps/insurance/access.py).
    INSURANCE_MANAGER: (PERM_MANAGE_INSURANCE_RENEWALS,),
    # Own tasks, own responsibilities (read only), and the Employee role's two task permissions.
    LOAN: (
        PERM_VIEW_OWN_TASKS,
        PERM_VIEW_OWN_RESPONSIBILITIES,
        PERM_CREATE_TASK,
        PERM_ASSIGN_TASK,
    ),
}
