import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";

import type { Me, RoleName } from "../api/types";

// Mirrors the backend role grants (apps/accounts/roles.py, migration 0014).

const PERMS: Record<RoleName, string[]> = {
  Employee: ["tasks.assign", "tasks.create_task"],

  "Operations Manager": [
    "org.view_team_employees",
    "recurring.manage_team_responsibilities",
    "tasks.assign",
    "tasks.create_task",
    "tasks.manage_team_tasks",
    "tasks.view_team_tasks",
    "overdue.review_team_cases",
  ],

  HR: [
    "calendars.manage_company_calendar", // Dec 2026: HR owns the Company Calendar (accounts 0025)
    "audit.view_audit_log",
    "org.manage_employees",
    "org.view_all_employees",
    "recurring.view_all_responsibilities",
    "recurring.manage_all_responsibilities",
    "tasks.assign",
    "tasks.create_task",
    "tasks.delete_task",
    "tasks.edit_all_tasks",
    "tasks.view_all_tasks",
    "overdue.view_all_cases",
    "overdue.review_all_cases",
    "performance.configure_kpis",
    "performance.manage_performance",
    "performance.finalize_performance",
    "performance.reopen_performance",
    "performance.configure_hr_kpis", // owner decision (accounts 0030): HR holds the HR KPI authority
    "performance.review_hr_performance",
    "crm.verify_iap_session", // N5 (27 Oct 2026; accounts 0015)
  ],

  Admin: [
    "accounts.manage_users",
    "verification.manage_verification_rules", // P2 (27 Oct 2026; accounts 0017)
    "audit.view_audit_log",
    "org.link_employee_login",
    "org.manage_departments",
    "org.manage_employees",
    "org.view_all_employees",
    "recurring.manage_all_responsibilities",
    "recurring.manage_schedules",
    "recurring.view_all_responsibilities",
    "sla.manage_sla_rules",
    "tasks.create_task",
    "tasks.delete_task",
    "tasks.manage_all_tasks",
    "tasks.manage_task_categories",
    "tasks.view_all_tasks",
    "overdue.view_all_cases",
    "overdue.review_all_cases",
    "performance.approve_kpi_config",
    "performance.reopen_performance",
    "leads.view_all_leads",
    "leads.view_lead_source",
    // 18 Oct (0014)
    "performance.configure_kpis",
    "clients.view_all_clients", "clients.manage_all_clients", "clients.reassign_client",
    "clients.deactivate_client", "clients.override_duplicate_mobile",
    "clients.approve_portfolio_review", "clients.manage_client_options", // K1: no clients.update_kyc
    "clients.recommend_portfolio_review", // 30 Oct 2026 (accounts 0020): Admin-only portfolio review
    "portfolio_changes.manage_products", // Portfolio redesign (Nov 2026; accounts 0021)
    "crm.view_all_activities", "crm.manage_crm_options", "crm.view_rm_dashboards",
    "incentives.view_incentives", "incentives.approve_incentive",
    "incentives.configure_incentives", // owner decision (accounts 0030): Admin configures incentives
    "incentives.mark_incentive_paid", "incentives.hold_incentive",
  ],

  "Digital Marketing Executive": [
    "leads.create_lead",
    "leads.edit_lead_details",
    "leads.override_duplicate",
    "leads.assign_lead",
    "leads.decide_closure",
    "leads.view_all_leads",
    "leads.view_lead_source",
    "recurring.view_own_responsibilities",
    "tasks.view_own_tasks",
    "tasks.assign",
    "tasks.create_task",
    "leads.import_leads",
  ],

  "Relationship Manager": [
    "leads.work_own_leads",
    "recurring.view_own_responsibilities",
    "tasks.view_own_tasks",
    "tasks.assign",
    "tasks.create_task",
    "clients.work_own_clients",
    "crm.work_own_activities",
    "incentives.view_own_incentives",
  ],

  Boss: [
    "accounts.manage_boss_role", "audit.view_audit_log",
    "performance.configure_kpis", "performance.configure_hr_kpis",
    "performance.approve_kpi_config", "performance.manage_performance",
    "performance.finalize_performance", "performance.reopen_performance",
    "performance.review_hr_performance",
    // 30 Oct 2026 (accounts 0020): the Boss has no portfolio-review permission.
    "clients.view_all_clients",
    "crm.view_all_activities", "crm.view_rm_dashboards",
    "incentives.view_incentives", "incentives.configure_incentives",
    "incentives.approve_incentive", "incentives.mark_incentive_paid", "incentives.hold_incentive",
  ],

  // P1 (27 Oct 2026; accounts 0016): MIS verifies only through its department (no role-wide grant).
  "MIS Executive": [
    "performance.enter_kpi_actuals", "clients.view_all_clients", "crm.view_all_activities",
  ],

  // Insurance (accounts 0023): the module permission plus own tasks / own responsibilities. The Insurance
  // pages open only when /auth/me reports insurance_access (the role), never from this list.
  Insurance: [
    "insurance.access_prospects", "recurring.view_own_responsibilities", "tasks.view_own_tasks", "tasks.create_task", "tasks.assign",
  ],
  // Effective only together with the Insurance role.
  "Insurance Manager": ["insurance.manage_renewals"],
  Loan: ["recurring.view_own_responsibilities", "tasks.assign", "tasks.create_task", "tasks.view_own_tasks"],
};


export function makeMe(role: RoleName, overrides: Partial<Me> = {}): Me {
  return {
    id: 1,
    email: "asha@example.com",
    first_name: "Asha",
    last_name: "Verma",
    full_name: "Asha Verma",
    roles: [role],
    is_active: true,
    last_login: null,
    date_joined: "2026-10-05T10:00:00+05:30",
    permissions: PERMS[role],
    ...overrides,
  };
}

export const anonymous = () =>
  HttpResponse.json(
    { code: "not_authenticated", message: "Sign in to continue.", fields: {} },
    { status: 401 },
  );

export function signedInAs(role: RoleName) {
  return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe(role)));
}

/** A signed-in user with exactly these permissions (for permissions no role holds yet, e.g. leave.*). */
export function signedInWithPerms(permissions: string[], role: RoleName = "HR") {
  return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe(role, { permissions })));
}

/** A user holding several roles (permissions are the union, as on the server). */
export function signedInAsRoles(...held: RoleName[]) {
  const permissions = [...new Set(held.flatMap((r) => PERMS[r]))].sort();
  return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe(held[0], { roles: held, permissions })));
}

/** An approver who does NOT prepare KRA configuration: Admin's grants without
 * performance.configure_kpis (Admin itself prepares non-HR plans since 18 Oct, D-02). Keeps the
 * "approve / activate / retire only" screens covered. */
export function signedInAsKraApproverOnly() {
  const permissions = PERMS.Admin.filter((p) => p !== "performance.configure_kpis");
  return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Admin", { permissions })));
}

export const SEEDED_DEPARTMENTS = ([
  ["HR", "Human Resources", false], ["INS", "Insurance", false], ["LOAN", "Loans", false],
  ["OPS", "Operations", true], ["RM", "Relationship Management", false],
] as const).map(([code, name, is_live], i) => ({ id: i + 1, code, name, is_live, created_at: "", updated_at: "" }));

export const server = setupServer(
  http.get("*/api/v1/auth/me/", anonymous),
  http.get("*/api/v1/auth/csrf/", () => HttpResponse.json({ detail: "CSRF cookie set." })),
  // Redemptions (Package 8): the review page asks for the items to declare; off by default (404).
  http.get("*/api/v1/redemptions/reviews/:id/items/", () =>
    HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 }),
  ),
  // Redemptions (Package 7): the menu asks whether the module is on; by default it is off (404).
  http.get("*/api/v1/redemptions/access/", () =>
    HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 }),
  ),
  // Portfolio Product Master (Nov 2026): the menu asks the server whether this person may manage it;
  // by default the baseline flag is off (404).
  http.get("*/api/v1/portfolio-products/access/", () =>
    HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 }),
  ),
  // Insurance (Nov 2026): the access answer of an ordinary Insurance user, who is not the Insurance
  // Manager. A test that needs the Manager registers its own handler with server.use, which is
  // matched before these base handlers.
  http.get("*/api/v1/insurance/access/", () => HttpResponse.json({ granted: true, renewal_manager: false })),
  // Portfolio Package 2: verified client holdings; by default the baseline flag is off (404), so the
  // client profile keeps showing the official-values table exactly as before.
  http.get("*/api/v1/clients/:id/holdings/", () =>
    HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 }),
  ),
  // Portfolio Package 3: the redesign's access answer; by default the feature is off (404), so the legacy
  // review screen and menu stay exactly as before.
  http.get("*/api/v1/portfolio-reviews/access/", () =>
    HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 }),
  ),
  // Package 4: the quarterly Portfolio Review Completion; by default the tracker flag is off (404), so
  // the RM dashboards stay exactly as before.
  http.get("*/api/v1/portfolio-review-completion/*", () =>
    HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 }),
  ),
  // Daily KRA progress: the menu asks what this login may open; by default nothing (no menu entry).
  http.get("*/api/v1/performance/daily/access/", () => HttpResponse.json({ self: false, employee_id: null, team: false })),
  // Digital Marketing self-performance widgets are present on Home and Daily Progress; give unrelated
  // role tests an empty personal response unless the test registers a more specific fixture.
  http.get("*/api/v1/performance/daily/me/summary/", () => HttpResponse.json({
    date: "2026-10-05",
    tasks: { completed_on_day: 0, completed_month_to_date: 0, open_now: 0, overdue_now: 0 },
    task_credit_status: "NO_TASK_CREDIT_KPIS",
    task_kpis: [],
  })),
  http.get("*/api/v1/performance/my/kra-scores/", () => HttpResponse.json([])),
  http.get("*/api/v1/performance/my/kra-acknowledgements/", () => HttpResponse.json([])),
  // RM Add Client: the clients page asks the server whether this login may add one; no by default.
  http.get("*/api/v1/clients/add-access/", () => HttpResponse.json({ can_add: false })),
  // CRM deferred-check intake: the transactions page asks for my submissions and the review queue,
  // the verification rules page for staffing; all empty by default.
  http.get("*/api/v1/crm/transaction-intakes/mine/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  http.get("*/api/v1/crm/transaction-intakes/review/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  http.get("*/api/v1/crm/transaction-intakes/staffing/", () => HttpResponse.json([])),
  // Insurance work: the reviewer queue, the manager's blocked items and management oversight;
  // nothing waiting by default (those sections then stay hidden or empty).
  http.get("*/api/v1/insurance/work/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  http.get("*/api/v1/insurance/work/summary/", () => HttpResponse.json({ open: 0, unassigned: 0, legacy_open: 0 })),
  http.get("*/api/v1/insurance/work/access-requests/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  http.get("*/api/v1/insurance/work-oversight/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  // Leave Phase 4: the menu asks whether the request module is on; by default it is off (404).
  http.get("*/api/v1/leave/requests/access/", () =>
    HttpResponse.json({ code: "leave_requests_disabled", message: "Not found.", fields: {} }, { status: 404 }),
  ),
  http.get("*/api/v1/users/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  // P3/P4 (27 Oct 2026): RM Home shows the upcoming schedule; the IAPs page lists scheduled sessions.
  http.get("*/api/v1/my-schedule/", () => HttpResponse.json([])),
  http.get("*/api/v1/crm/iap-schedule/", () => HttpResponse.json([])),
  // 27 Oct: User Management lists the departments (mirrors the seeded ones, org 0002).
  http.get("*/api/v1/departments/", () => HttpResponse.json(SEEDED_DEPARTMENTS)),
  // Lead Phase 3: Marketing/Admin closure-request queue (empty unless a test overrides it).
  http.get("*/api/v1/leads/closure-requests/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  http.get("*/api/v1/audit-log/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  // Phase 5.1: the Received view always shows today's generated daily activities.
  http.get("*/api/v1/tasks/daily-activities/", () =>
    HttpResponse.json({ date: "2026-10-05", server_time: "2026-10-05T05:30:00Z", activities: [] }),
  ),
  // Unread lead badge: the menu asks on every page; nothing unread by default. Opening a lead detail marks it read.
  http.get("*/api/v1/lead-inbox/summary/", () =>
    HttpResponse.json({ total: 0, dm: 0, business: 0, dm_ids: [], business_ids: [] }),
  ),
  http.post("*/api/v1/lead-inbox/:kind/:id/read/", () => new HttpResponse(null, { status: 204 })),
  // The notification bell in the app shell asks for these on every page.
  http.get("*/api/v1/notifications/unread-count/", () => HttpResponse.json({ unread: 0 })),
  http.get("*/api/v1/notifications/", () =>
    HttpResponse.json({ count: 0, next: null, previous: null, results: [] }),
  ),
  // Phase 7.4: Home asks for my KRA months; by default the login has no employee record.
  // Round 2: the month page loads its Review Log (empty unless a test says otherwise).
  http.get("*/api/v1/performance/months/:id/review-notes/", () => HttpResponse.json([])),
  // N7 (27 Oct 2026): the month page loads the informational governance indicators (none by default).
  http.get("*/api/v1/performance/months/:id/governance/", () => HttpResponse.json({
    status: "CALCULATED", pending_items: [], post_finalize_changes: [],
    source_changes: { checked: true, reason: "", calculated_at: null, changes: [] },
  })),
  // 23 Oct (item G): the plan-selection tab lists per-employee KPI targets (none by default).
  http.get("*/api/v1/performance/target-overrides/", () => HttpResponse.json([])),
  // Ending a target override is an end request a different approver decides (none by default).
  http.get("*/api/v1/performance/target-override-end-requests/", () => HttpResponse.json([])),
  // 24 Oct: the KRA component editor lists the implemented system metrics (none by default).
  http.get("*/api/v1/performance/metric-catalogue/", () => HttpResponse.json([])),
  // 24 Oct: the RM daily tracker (Home widget, My dashboard); no employee record by default.
  http.get("*/api/v1/crm/dashboard/me/day/", () =>
    HttpResponse.json(
      { code: "no_employee_record", message: "No employee record is linked to your login.", fields: {} },
      { status: 404 },
    ),
  ),
  http.get("*/api/v1/performance/my/kra-months/", () =>
    HttpResponse.json(
      { code: "no_employee_record", message: "You do not have an employee record yet.", fields: {} },
      { status: 404 },
    ),
  ),
);
