import { PERM } from "../api/types";

/** Leave Management phase 1: any leave configuration permission opens the policy screens. */
export const LEAVE_CONFIG_PERMS = [
  PERM.viewLeaveConfiguration, PERM.configureLeavePolicy, PERM.activateLeavePolicy,
  PERM.configureLeaveYear, PERM.activateLeaveYear,
];

/** Leave Management phase 2: any entitlement permission opens the entitlement screen. */
export const ENTITLEMENT_PERMS = [
  PERM.viewEmployeeEntitlement, PERM.enterEmployeeEntitlement, PERM.verifyEmployeeEntitlement,
];

/** Leave Management phase 3: the separately registered view_leave_balance opens the balances screen. */
export const BALANCE_PERMS = [PERM.viewLeaveBalance];

/**
 * Dec 2026: four tabs are hidden from the Admin menu (hide only: nothing is deleted and every route keeps working).
 * Set this to false to show them to Admin again.
 */
export const HIDE_ADMIN_ONLY_TABS = true;

/** True for an Admin who is not the Boss: the tabs flagged `hideForAdmin` are not listed for them. */
export function hidesAdminOnlyTabs(roles: readonly string[]): boolean {
  return HIDE_ADMIN_ONLY_TABS && roles.includes("Admin") && !roles.includes("Boss");
}

/** Dec 2026: menu entries removed department by department (the pages and their permissions are untouched). */
const OPS = ["OPS"];
const VERIFICATION_HIDDEN_DEPARTMENTS = ["OPS", "INS", "LOAN"];

export interface NavItem { label: string; to: string; perm?: string;
  anyPerms?: string[];
  /** Insurance screens: shown only when the server reports insurance access (/auth/me insurance_access). */
  insuranceAccess?: boolean;
  /** Roles that never see the item even when they inherit its permission (a Boss also holds Admin). */
  excludeRoles?: string[];
  /** Shown only to users who hold at least one of these roles. */
  anyRoles?: string[];
  /** Hidden for users who hold this permission (the RM Workspace replaces the entry for them). */
  hideWithPerm?: string;
  /** Shown only to members of one of these departments (codes, as /auth/me reports them). */
  departments?: string[];
  /** A different label for members of these departments. */
  departmentLabel?: { departments: string[]; label: string };
  /**
   * Hidden (menu only; the route and its permission stay as they are) for members of these departments.
   * Applies to every role alike, an Admin included (business rule, Dec 2026): an Admin filed in OPS, HR,
   * INS or LOAN follows that department's menu; a Super Admin with NO department keeps every entry
   * (no department means nothing is hidden).
   */
  hideForDepartments?: string[];
  /**
   * Hidden (menu only; the route, the module, its APIs and its permissions all stay) for an ADMIN who is not also the
   * Boss (a Boss holds the Admin role too and keeps the entry). Switched off by HIDE_ADMIN_ONLY_TABS below.
   */
  hideForAdmin?: boolean;
  /** The label shown to everyone who does NOT hold the Admin role (the Boss holds Admin too and keeps `label`). */
  nonAdminLabel?: string;
  /** Extra path prefixes that highlight this item (detail pages reached from it). */
  activeFor?: string[]; }
export const NAV_ITEMS: NavItem[] = [
  { label: "Home", to: "/" },
  { label: "My profile", to: "/profile" },
  { label: "Tasks", to: "/tasks", anyPerms: [PERM.createTask, PERM.viewAllTasks, PERM.viewTeamTasks, PERM.viewOwnTasks] },
  { label: "My overdue cases", to: "/overdue-cases" },
  { label: "Overdue review queue", to: "/overdue-cases/review", anyPerms: [PERM.reviewTeamOverdueCases, PERM.reviewAllOverdueCases], hideForDepartments: OPS },
  { label: "Responsibilities", to: "/responsibilities", anyPerms: [PERM.viewAllResponsibilities, PERM.manageTeamResponsibilities, PERM.manageAllResponsibilities, PERM.viewOwnResponsibilities] },
  { label: "Schedules", to: "/schedules", anyPerms: [PERM.viewAllResponsibilities, PERM.manageTeamResponsibilities, PERM.manageAllResponsibilities], hideForDepartments: OPS },
  { label: "Employees", to: "/employees", anyPerms: [PERM.viewAllEmployees, PERM.viewTeamEmployees], hideForDepartments: OPS },
  { label: "KRA performance", to: "/performance/months", anyPerms: [PERM.managePerformance, PERM.finalizePerformance, PERM.reopenPerformance] },
  { label: "KRA configuration", to: "/performance/config", anyPerms: [PERM.configureKpis, PERM.approveKpiConfig], hideForDepartments: ["HR"] },
  { label: "Leave policy", to: "/leave/policy", anyPerms: LEAVE_CONFIG_PERMS },
  { label: "Leave entitlements", to: "/leave/entitlements", anyPerms: ENTITLEMENT_PERMS },
  { label: "Leave balances", to: "/leave/balances", anyPerms: BALANCE_PERMS },
  { label: "Departments", to: "/departments", perm: PERM.manageDepartments },
  { label: "Users", to: "/admin/users", perm: PERM.manageUsers },
  { label: "Verification rules", to: "/admin/verification-rules", perm: PERM.manageVerificationRules },
  { label: "Audit log", to: "/admin/audit", perm: PERM.viewAuditLog },
  { label: "Login history", to: "/admin/login-history", perm: PERM.viewAuditLog },
  // Dec 2026: HR maintains the Company Calendar; Admin and Boss read it (the server enforces who may change it).
  { label: "Company calendar", to: "/admin/calendar", anyRoles: ["HR", "Admin", "Boss"] },
  { label: "Option lists", to: "/admin/option-lists", anyPerms: [PERM.manageClientOptions, PERM.manageCrmOptions] },
  { label: "CFS Monitor", to: "/admin/operations", anyPerms: [PERM.manageAllTasks, PERM.manageTeamTasks], hideForDepartments: OPS },
  { label: "Command center", to: "/admin/command-center", perm: PERM.manageAllTasks },

  {label: "Lead Management", to: "/leads", anyPerms: [PERM.viewAllLeads],},
  // RM Workspace: one entry for DM Assigned leads and Business Leads (replaces "My leads" and "Business leads" for an RM).
  { label: "Leads", to: "/rm-workspace", perm: PERM.workOwnLeads, activeFor: ["/my-leads", "/business-leads"] },
  // 18 Oct coordinated implementation
  { label: "Lead Rotation", to: "/leads/rotation", perm: PERM.importLeads, activeFor: ["/leads/import"] },
  { label: "Completion reviews", to: "/completion-reviews", anyPerms: [PERM.manageTeamTasks, PERM.manageAllTasks, PERM.editAllTasks], hideForDepartments: OPS },
  { label: "Clients", to: "/clients", anyPerms: [PERM.workOwnClients, PERM.viewAllClients, PERM.deptVerifyKyc] },
  { label: "Review schedule", to: "/clients/review-schedule", perm: PERM.workOwnClients, excludeRoles: ["Boss"],
    departmentLabel: { departments: ["RM"], label: "Review Portfolio Summary" } },
  { label: "Portfolio reviews", to: "/clients/reviews", anyPerms: [PERM.approvePortfolioReview, PERM.recommendPortfolioReview], excludeRoles: ["Boss"] },
  // Hidden from the Loan role's menu; the route itself stays open to every verifier (department capability included).
  { label: "Transaction verification", to: "/crm/transactions", anyPerms: [PERM.verifyTransaction, PERM.deptVerifyTransactions], excludeRoles: ["Loan"], hideForDepartments: VERIFICATION_HIDDEN_DEPARTMENTS },
  // Dec 2026: an RM works from "My pipeline" (lead pipeline, client opportunities, pending closure); the older
  // Pipeline list stays for the people who only view every RM's activity, so nobody sees two entries.
  { label: "My pipeline", to: "/crm/rm-pipeline", perm: PERM.workOwnActivities },
  { label: "RM Pipeline", to: "/crm/pipeline", anyPerms: [PERM.viewAllActivities], hideWithPerm: PERM.workOwnActivities },
  { label: "Source analytics", to: "/leads/source-analytics", perm: PERM.viewLeadSource },
  { label: "IAPs", to: "/crm/iaps", anyPerms: [PERM.workOwnActivities, PERM.viewAllActivities] },
  { label: "IAP verification", to: "/crm/iap-review", perm: PERM.verifyIapSession, hideForDepartments: ["HR"] },
  // HR Performance (H05-H07): HR submits, Admin verifies, the Boss reads. Role-based; the server enforces it.
  // HR IAP event workflow (Dec 2026): HR works Pre-IAP Leads and the IAP Recorder; Admin and Boss read.
  { label: "IAP Management", to: "/hr-iap", anyRoles: ["HR"], excludeRoles: ["Boss"] },
  { label: "HR IAP events", to: "/hr-iap", anyRoles: ["Admin", "Boss"], hideForAdmin: true },
  { label: "HR IAP settings", to: "/admin/hr-iap", anyRoles: ["Admin", "Boss"] },
  // HR Hiring (H10, Dec 2026): HR works assigned requirements; Admin manages; Boss reads.
  { label: "Hiring Workspace", to: "/hr-hiring", anyRoles: ["HR"], excludeRoles: ["Boss"], activeFor: ["/hr-hiring/requirements"] },
  { label: "Hiring requirements", to: "/hr-hiring", anyRoles: ["Admin", "Boss"], activeFor: ["/hr-hiring/requirements"] },
  { label: "H10 hiring matrix", to: "/admin/hr-hiring/matrix", anyRoles: ["Admin", "Boss"], hideForAdmin: true },
  { label: "SLA reason review", to: "/reason-review", anyRoles: ["HR", "Admin", "Boss"] },
  { label: "My IAP submissions", to: "/hr-performance", anyRoles: ["HR"], excludeRoles: ["Boss"], hideForDepartments: ["HR"] },
  { label: "HR IAP submissions", to: "/hr-performance/review", anyRoles: ["Admin", "Boss"], hideForAdmin: true },
  { label: "My dashboard", to: "/crm/my-dashboard", perm: PERM.workOwnActivities },
  { label: "My schedule", to: "/crm/my-schedule", perm: PERM.workOwnActivities },
  { label: "RM dashboards", to: "/crm/rm-dashboards", perm: PERM.viewRmDashboards },
  { label: "KPI actuals", to: "/performance/actuals", perm: PERM.enterKpiActuals },
  { label: "Incentives", to: "/incentives", anyPerms: [PERM.viewIncentives, PERM.viewOwnIncentives] },

  // 19 Dec 2026: employee accounts see this page as "Leads"; Admin accounts keep "CFS Pipeline". Role based, by the signed-in user.
  { label: "CFS Pipeline", nonAdminLabel: "Leads", to: "/business-leads", hideWithPerm: PERM.workOwnLeads },
  // Department-scoped like the server's can_view_loan_clients (the LOAN department); the role alone never adds it.
  { label: "Loan clients", to: "/loan-clients", departments: ["LOAN"] },

  // Insurance: visible only when the server confirms Insurance access (exact Insurance role).
  { label: "Insurance Work", to: "/insurance/work", insuranceAccess: true },
  { label: "Insurance Follow-ups", to: "/insurance/follow-ups", insuranceAccess: true },
  { label: "Insurance Clients", to: "/insurance/clients", insuranceAccess: true },
  { label: "Insurance Policies", to: "/insurance/policies", insuranceAccess: true },
  { label: "Insurance Renewals", to: "/insurance/renewals", insuranceAccess: true },
  { label: "Renewal calendar", to: "/insurance/renewals/calendar", insuranceAccess: true },
  { label: "Insurers", to: "/insurance/insurers", insuranceAccess: true },
];

/** Items highlighted only on their own page, never on deeper paths. */
const EXACT_ONLY = new Set(["/", "/overdue-cases"]);

const trimSlash = (path: string) => (path.length > 1 ? path.replace(/\/+$/, "") : path);

/** Returns the single most specific navigation path that matches the current location. */
export function activeNavPath(pathname: string, items: NavItem[]): string | null {
  const path = trimSlash(pathname);
  let best: string | null = null;
  let bestScore = -1;
  for (const item of items) {
    const { to } = item;
    const own = EXACT_ONLY.has(to) ? path === to : path === to || path.startsWith(`${to}/`);
    const extra = (item.activeFor ?? []).some((x) => path === x || path.startsWith(`${x}/`));
    // activeFor (detail pages reached from an item) outranks a plain prefix match on the same path
    const score = extra ? 10_000 + to.length : own ? to.length : -1;
    if (score > bestScore) { best = to; bestScore = score; }
  }
  return best;
}

export interface NavAccess {
  /** The server's insurance_access flag for the signed-in user. */
  insuranceAccess?: boolean;
  /** The signed-in user's role names (for excludeRoles). */
  roles?: readonly string[];
  /** The signed-in user's department code (for departments / departmentLabel). */
  departmentCode?: string;
}
/**
 * `rolesOrAccess` keeps the existing call contract (a roles array) and also accepts a NavAccess
 * object. Insurance items never show unless `insuranceAccess === true`.
 */
export function visibleNavItems(hasPerm: (perm: string) => boolean, rolesOrAccess: readonly string[] | NavAccess = []): NavItem[] {
  const access: NavAccess = Array.isArray(rolesOrAccess) ? { roles: rolesOrAccess as readonly string[] } : (rolesOrAccess as NavAccess);
  const roles = access.roles ?? [];
  const dept = access.departmentCode?.toUpperCase() ?? "";
  return NAV_ITEMS.filter((item) => (!item.perm || hasPerm(item.perm)) && !(item.hideWithPerm && hasPerm(item.hideWithPerm)) && (!item.anyPerms || item.anyPerms.some(hasPerm))
    && (!item.insuranceAccess || access.insuranceAccess === true)
    && !(item.excludeRoles ?? []).some((role) => roles.includes(role))
    && (!item.anyRoles || item.anyRoles.some((role) => roles.includes(role)))
    && (!item.departments || item.departments.includes(dept))
    && !item.hideForDepartments?.includes(dept)
    && !(item.hideForAdmin && hidesAdminOnlyTabs(roles)))
    .map((item) => {
      const labelled = item.departmentLabel?.departments.includes(dept) ? { ...item, label: item.departmentLabel.label } : item;
      return labelled.nonAdminLabel && !roles.includes("Admin") ? { ...labelled, label: labelled.nonAdminLabel } : labelled;
    });
}
