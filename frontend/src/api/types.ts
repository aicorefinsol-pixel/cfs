// Frontend types for the Phase 1, 2 and 3 APIs.


/** The roles an Admin can assign or filter by. Boss is retired (accounts 0030/0031): it is not here. */
export const ASSIGNABLE_ROLE_NAMES = [
  "Employee",
  "Operations Manager",
  "HR",
  "Admin",
  "Digital Marketing Executive",
  "Relationship Manager",
  // 18 Oct: MIS Executive. (Boss was retired in Nov 2026 and is no longer assignable.)
  "MIS Executive",
  "Insurance",
  // Insurance Manager reassigns renewal cases and assigns unassigned clients.
  "Insurance Manager",
  // Loan: own Tasks and own Responsibilities (read only).
  "Loan",
] as const;
/** Retired roles. They can still appear in historical data (an old account, an old saved plan
 * default) and in the API's own records, so the type keeps them; they are never offered. */
export const RETIRED_ROLE_NAMES = ["Boss"] as const;
export const ROLE_NAMES = [...ASSIGNABLE_ROLE_NAMES, ...RETIRED_ROLE_NAMES] as const;
export type RoleName = (typeof ROLE_NAMES)[number];

export const PERM = {
  manageUsers: "accounts.manage_users",
  viewAuditLog: "audit.view_audit_log",
  viewAllEmployees: "org.view_all_employees",
  viewTeamEmployees: "org.view_team_employees",
  manageEmployees: "org.manage_employees",
  linkEmployeeLogin: "org.link_employee_login",
  manageDepartments: "org.manage_departments",
  createTask: "tasks.create_task",
  assignTask: "tasks.assign",
  viewAllTasks: "tasks.view_all_tasks",
  viewTeamTasks: "tasks.view_team_tasks",
  viewOwnTasks: "tasks.view_own_tasks",
  manageTeamTasks: "tasks.manage_team_tasks",
  manageAllTasks: "tasks.manage_all_tasks",
  manageSlaRules: "sla.manage_sla_rules",
  editAllTasks: "tasks.edit_all_tasks",
  deleteTask: "tasks.delete_task",
  manageTaskCategories: "tasks.manage_task_categories",
  viewAllResponsibilities: "recurring.view_all_responsibilities",
  manageTeamResponsibilities: "recurring.manage_team_responsibilities",
  manageAllResponsibilities: "recurring.manage_all_responsibilities",
  viewOwnResponsibilities: "recurring.view_own_responsibilities",
  manageSchedules: "recurring.manage_schedules",
  manageCompanyCalendar: "calendars.manage_company_calendar",
  // Phase 9 overdue cases (employees see their own cases without a permission).
  viewAllOverdueCases: "overdue.view_all_cases",
  reviewTeamOverdueCases: "overdue.review_team_cases",
  reviewAllOverdueCases: "overdue.review_all_cases",
  // Phase 7.4: KRA months are read by HR (manage / finalize / reopen) and Admin (reopen).
  managePerformance: "performance.manage_performance",
  finalizePerformance: "performance.finalize_performance",
  reopenPerformance: "performance.reopen_performance",
  // Phase 7.5A: KRA configuration. HR prepares drafts; Admin activates and retires.
  configureKpis: "performance.configure_kpis",
  approveKpiConfig: "performance.approve_kpi_config",
  // Leave Management phase 1 (policy foundation). Granted to no role yet; the server enforces them.
  viewLeaveConfiguration: "leave.view_leave_configuration",
  configureLeavePolicy: "leave.configure_leave_policy",
  activateLeavePolicy: "leave.activate_leave_policy",
  configureLeaveYear: "leave.configure_leave_year",
  activateLeaveYear: "leave.activate_leave_year",
  // Leave Management phase 2 (employee entitlements). Granted to no role yet; the server enforces them.
  viewEmployeeEntitlement: "leave.view_employee_entitlement",
  enterEmployeeEntitlement: "leave.enter_employee_entitlement",
  verifyEmployeeEntitlement: "leave.verify_employee_entitlement",
  // Leave Management phase 4 (leave requests). Registered, granted to no role yet; the server enforces them.
  submitLeaveRequest: "leave.submit_leave_request",
  reviewLeaveRequest: "leave.review_leave_request",
  reviewHrLeaveRequest: "leave.review_hr_leave_request",
  reviewAdminBossLeaveRequest: "leave.review_admin_boss_leave_request",
  viewLeaveRequests: "leave.view_leave_requests",
  revokeLeaveRequest: "leave.revoke_leave_request",
  viewLeaveEscalations: "leave.view_leave_escalations",
  resolveLeaveEscalations: "leave.resolve_leave_escalations",
  configureLeaveReminderSettings: "leave.configure_leave_reminder_settings",
  // Leave Management phase 3 (the balance ledger). Granted to no role yet; the server enforces them.
  viewLeaveBalance: "leave.view_leave_balance",
  correctConsumedLeave: "leave.correct_consumed_leave",

  // Lead Management
  createLead: "leads.create_lead",
  editLeadDetails: "leads.edit_lead_details",
  overrideDuplicate: "leads.override_duplicate",
  assignLead: "leads.assign_lead",
  decideLeadClosure: "leads.decide_closure",
  viewAllLeads: "leads.view_all_leads",
  viewLeadSource: "leads.view_lead_source",
  workOwnLeads: "leads.work_own_leads",
  importLeads: "leads.import_leads",

  // 18 Oct coordinated implementation
  manageBossRole: "accounts.manage_boss_role",
  configureHrKpis: "performance.configure_hr_kpis",
  reviewHrPerformance: "performance.review_hr_performance",
  enterKpiActuals: "performance.enter_kpi_actuals",
  workOwnClients: "clients.work_own_clients",
  viewAllClients: "clients.view_all_clients",
  manageAllClients: "clients.manage_all_clients",
  reassignClient: "clients.reassign_client",
  deactivateClient: "clients.deactivate_client",
  overrideDuplicateMobile: "clients.override_duplicate_mobile",
  approvePortfolioReview: "clients.approve_portfolio_review",
  // Admin-only portfolio review (30 Oct 2026): the Admin recommends / returns a submitted proposal.
  // A Boss holder inherits it through Admin but is refused (the Boss has no part in the workflow).
  recommendPortfolioReview: "clients.recommend_portfolio_review",
  manageClientOptions: "clients.manage_client_options",
  updateKyc: "clients.update_kyc",
  workOwnActivities: "crm.work_own_activities",
  viewAllActivities: "crm.view_all_activities",
  verifyTransaction: "crm.verify_transaction",
  // N4 (27 Oct 2026): department-wide verifiers (Operations / Insurance / Loan); see Me.department_capabilities.
  deptVerifyTransactions: "department.verify_transactions",
  deptVerifyKyc: "department.verify_kyc",
  // N5 (27 Oct 2026): HR verifies or rejects the evidence of RM IAP sessions.
  verifyIapSession: "crm.verify_iap_session",
  // P2 (27 Oct 2026): Admin configures who verifies which business.
  manageVerificationRules: "verification.manage_verification_rules",
  manageCrmOptions: "crm.manage_crm_options",
  viewRmDashboards: "crm.view_rm_dashboards",
  viewOwnIncentives: "incentives.view_own_incentives",
  viewIncentives: "incentives.view_incentives",
  configureIncentives: "incentives.configure_incentives",
  approveIncentive: "incentives.approve_incentive",
  markIncentivePaid: "incentives.mark_incentive_paid",
  holdIncentive: "incentives.hold_incentive",
} as const;

export interface User {
  id: number;
  email: string;
  first_name: string;
  last_name: string;
  full_name: string;
  roles: RoleName[];
  is_active: boolean;
  last_login: string | null;
  date_joined: string;
  /** User Management departments (27 Oct 2026): the linked employee record and its persisted
   * department (null when the login has no employee record). Access is derived on the server. */
  employee_id?: number | null;
  department?: UserDepartment | null;
}

export interface UserDepartment { id: number; code: string; name: string; }

export interface Me extends User {
  permissions: string[];
  /** True only when the user has exact Insurance access (active login, linked employee, Insurance role). */
  insurance_access?: boolean;
  /** N4 (27 Oct 2026): actions derived from the user's department (e.g. "department.verify_kyc"). */
  department_capabilities?: string[];
  /** N4: KPI buckets whose transactions this user may verify (role or department). */
  transaction_verify_buckets?: string[];
}
export interface Paginated<T> { count: number; next: string | null; previous: string | null; results: T[]; }
export interface Role { name: RoleName; permissions: string[]; }
export interface AuditEntry { id: number; occurred_at: string; actor_user: number | null; actor_email: string | null; action: string; entity_type: string; entity_id: string; old_value: unknown; new_value: unknown; ip: string | null; request_id: string | null; context: Record<string, unknown>; }
/** Dec 2026: one row of the sign-in trail (successful login, failed login or sign-out). */
export interface LoginHistoryEntry { id: number; occurred_at: string; outcome: "SUCCESS" | "FAILED" | "SIGN_OUT"; email: string | null; user_id: number | null; ip: string | null; user_agent: string; }
export interface UserCreateInput { email: string; first_name: string; last_name: string; roles: RoleName[]; password: string; department?: number | null; }
export interface UserUpdateInput { email?: string; first_name?: string; last_name?: string; roles?: RoleName[]; is_active?: boolean; department?: number; }

export interface Department { id: number; code: string; name: string; is_live: boolean; created_at: string; updated_at: string; }
export interface DepartmentInput { code: string; name: string; is_live?: boolean; }
export interface EmployeeRef { id: number; full_name: string; }
export interface LoginRef { id: number; email: string; is_active: boolean; }
export interface Employee { id: number; employee_code: string | null; full_name: string; email: string; department: { id: number; code: string; name: string }; reporting_manager: EmployeeRef | null; designation: string; date_of_joining: string | null; date_of_leaving?: string | null; is_active: boolean; user: LoginRef | null; version: number; created_at: string; updated_at: string; }
export interface EmployeeInput { full_name: string; email: string; department: number; employee_code?: string | null; reporting_manager?: number | null; designation?: string; date_of_joining?: string | null; }
export interface EmployeeUpdateInput extends Partial<EmployeeInput> { version: number; is_active?: boolean; date_of_leaving?: string | null; }
export interface DailyLogin { work_date: string; first_login_at: string; }

// --- Phase 3: tasks (the backend decides everything; React only displays it) ---
export const TASK_STATUSES = ["PENDING", "IN_PROGRESS", "BLOCKED", "COMPLETED", "CANCELLED"] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];
export const TASK_PRIORITIES = ["LOW", "MEDIUM", "HIGH", "URGENT"] as const;
export type TaskPriority = (typeof TASK_PRIORITIES)[number];
export const TASK_TYPES = ["ADHOC", "REGULAR", "INCENTIVE"] as const; // RECURRING is scheduler-only
export type TaskType = (typeof TASK_TYPES)[number] | "RECURRING";
export const RECEIVED_SOURCES = ["EMAIL", "API", "IMPORT", "MANUAL", "SYSTEM"] as const;
export type ReceivedSource = (typeof RECEIVED_SOURCES)[number];
export type VerificationStatus = "NOT_REQUIRED" | "PENDING" | "VERIFIED" | "REJECTED";
export type TaskAction =
  | "edit" | "change_department" | "delete" | "reassign" | "cancel" | "acknowledge" | "start" | "complete"
  | "block" | "unblock" | "verify" | "reject_verification" | "comment" | "attach";
export type TaskView = "received" | "sent" | "all";

export interface UserRef { id: number; email: string; full_name: string; }
export interface DepartmentRef { id: number; code: string; name: string; }

// --- SLA (calculated by the backend; React only displays these values) ---
export type SlaState = "NOT_STARTED" | "ON_TRACK" | "WARNING" | "CRITICAL" | "OVERDUE";
export interface SlaClock {
  kind: "ACK" | "RESOLUTION"; rule_code: string; rule_name: string; rule_version: number;
  rule_type: string; clock: string; trigger: string; duration_minutes: number | null;
  start_at: string | null; due_at: string | null; state: SlaState; elapsed_pct: number | null;
  remaining_seconds: number | null; warning_at: string | null; critical_at: string | null;
  overdue_at: string | null; stopped_at: string | null; stop_reason: string | null;
  outcome: "MET" | "MISSED" | null; waiting_for: string | null;
}
export interface TaskSla { resolution: SlaClock | null; resolution_note: string | null; acknowledgment: SlaClock | null; }
export interface TemplateRef { id: number; code: string; name: string; }
export interface CategoryRef { id: number; code: string; name: string; }
export interface TaskCategory extends CategoryRef { is_active: boolean; created_at: string; updated_at: string; }
export interface TaskTemplate {
  id: number; code: string; name: string; department: DepartmentRef; trigger: string;
  fixed_time: string | null; resolution_rule_code: string; sla_rule_name: string | null;
  sla_note: string | null; acknowledgment_required: boolean; verification_required: boolean;
}
export interface AppNotification {
  id: number; kind: "SLA_WARNING" | "SLA_CRITICAL" | "SLA_OVERDUE" | string; title: string; body: string;
  task: number | null; task_reference: string | null; created_at: string; read_at: string | null;
  email_status: string;
  /** Leave Phase 4: the leave request this notification is about (null for every other kind). */
  leave_request?: number | null;
  /** True when that leave request is the recipient's own (opens My leave, not Leave review). */
  leave_request_own?: boolean;
}

export type TaskSource = "MANUAL" | "SCHEDULED";
export interface ResponsibilityRef { id: number; code: string; name: string; }
export interface ScheduleRef { id: number; title: string; frequency: string; }
export interface Task {
  id: number; reference: string; title: string; description: string; task_type: TaskType;
  /** Phase 5: SCHEDULED = generated from a responsibility; MANUAL = created / assigned by a user. */
  source: TaskSource; responsibility: ResponsibilityRef | null; schedule: ScheduleRef | null;
  occurrence_date: string | null; generated_at: string | null;
  template: TemplateRef | null; category: CategoryRef | null; trigger_at: string | null; sla: TaskSla;
  priority: TaskPriority; status: TaskStatus; department: DepartmentRef; created_by: UserRef;
  assigned_to: EmployeeRef; assigned_by: UserRef; assigned_at: string;
  received_at: string | null; received_at_source: ReceivedSource | null;
  acknowledgment_required: boolean; acknowledged_at: string | null; started_at: string | null;
  completed_at: string | null; completed_by: UserRef | null; completion_source: string | null;
  verification_required: boolean; verification_status: VerificationStatus; rework_count: number;
  blocked_reason: string; blocked_at: string | null; cancelled_reason: string; cancelled_at: string | null;
  version: number; created_at: string; updated_at: string; allowed_actions: TaskAction[];
}
export interface TaskAssignment { id: number; from_employee: EmployeeRef | null; to_employee: EmployeeRef; assigned_by: UserRef; assigned_at: string; note: string; }
export interface TaskVerification { cycle_no: number; submitted_at: string; decision: "VERIFIED" | "REJECTED"; rejection_reason: string; remarks: string; decided_by: UserRef; decided_at: string; rework_seconds: number | null; }
export interface TaskDetail extends Task {
  assignments: TaskAssignment[]; verifications: TaskVerification[];
  /** Generated tasks: when the occurrence was scheduled; null for manual tasks. Optional for
   * responses from servers older than the scheduling fix. */
  scheduled_at?: string | null;
  /** The resolution SLA was already overdue when the task was generated (system-caused).
   * null = not a generated task, or not recorded (generated before this was tracked). */
  arrived_overdue?: boolean | null;
  /** The acknowledgement SLA was already overdue when the task was generated. */
  ack_arrived_overdue?: boolean | null;
  /** The work response submitted with the latest completion (required to complete); null until
   * the task is first completed, and for tasks completed before responses were required. */
  work_response?: TaskComment | null;
  /** D-31: the three fields of the latest work response (null for older single-text ones). */
  work_report?: TaskWorkReport | null;
  /** D-32: completion review requests on this task, newest first. */
  completion_reviews?: CompletionReview[];
}
export interface TaskWorkReport { work_completed: string; outcome: string; remarks: string; created_at?: string; }
export type CompletionReviewStatus = "PENDING" | "APPROVED" | "REJECTED";
export interface CompletionReview {
  id: number; task_id?: number; task_title?: string;
  requested_by?: UserRef; requested_at: string; claimed_completed_at: string; reason: string;
  work_completed: string; outcome: string; remarks: string; evidence_id?: number | null;
  status: CompletionReviewStatus; decided_by?: UserRef | null; decided_at: string | null; decision_note: string;
}
/** WORK_RESPONSE: the assignee's report of the work performed, submitted with a completion. */
export type CommentKind = "COMMENT" | "WORK_RESPONSE";
export interface TaskComment { id: number; author: UserRef; body: string; kind?: CommentKind; created_at: string; }
export interface TaskAttachment { id: number; original_filename: string; size_bytes: number; sha256: string; uploaded_by: UserRef; created_at: string; can_delete?: boolean; }
export interface AssigneeOption { id: number; full_name: string; department: DepartmentRef; }
export interface TaskCreateInput {
  title: string; description?: string; department: number; category: number;
  template?: number | null; task_type?: TaskType | null;
  priority?: TaskPriority; assigned_to: number; trigger_at?: string | null;
  received_at?: string | null; received_at_source?: ReceivedSource | null;
  acknowledgment_required?: boolean | null; verification_required?: boolean | null;
}
export interface SlaPreviewInput {
  template?: number | null; assigned_to?: number | null; acknowledgment_required?: boolean | null;
  trigger_at?: string | null;
  /** Phase 5.2: a configured priority SLA rule applies to manually raised tasks. */
  priority?: TaskPriority | null;
}

// --- Phase 5: responsibilities, schedules, occurrences, Company Calendar ---
export interface ResponsibilityOwner {
  id: number; employee: EmployeeRef; effective_from: string; effective_to: string | null;
  note: string; assigned_by: UserRef; created_at: string;
  /** Phase 5.2: set when a same-day correction replaced this (mistaken) period. */
  superseded_at?: string | null; superseded_by?: UserRef | null;
}
/** What a Digital Marketing Executive / Relationship Manager gets for a responsibility they own:
 * no other owners, owner history, schedule count, deadline or management flags. */
export interface OwnResponsibility {
  id: number; code: string; name: string; description: string; department: DepartmentRef;
  category: CategoryRef; priority: TaskPriority; is_active: boolean;
  /** The date the signed-in user's current ownership started. */
  my_effective_from: string | null;
}
export interface Responsibility {
  id: number; code: string; name: string; description: string; department: DepartmentRef;
  category: CategoryRef; template: TemplateRef | null; priority: TaskPriority; is_active: boolean;
  current_owner: ResponsibilityOwner | null; version: number; created_at: string; updated_at: string;
  /** Phase A (server-decided): active, not-ended schedules (0 = nothing will be generated). */
  active_schedule_count: number;
  /** Phase A (server-decided): may the signed-in user manage it (scope included). */
  can_manage: boolean;
  /** Responsibility deadline (SLA) in minutes, set by HR / Admin; null = none (existing SLA applies). */
  deadline_minutes?: number | null;
  /** Server-decided: may the signed-in user define the deadline (HR / Admin, active only). */
  can_manage_deadline?: boolean;
  /** Server-decided: may the signed-in user assign, change or end the owner (HR / Admin only). */
  can_manage_owner?: boolean;
  /** Server-decided: Admin only, and not already deleted (soft delete; history is kept). */
  can_delete?: boolean;
  deleted_at?: string | null;
}
/** Today's immediate generation outcome for one schedule, as the server reported it. */
export interface TodayGeneration {
  schedule_id: number | null; occurrence_date: string;
  /** existing = today's task exists; task_deleted = generated earlier, then deleted (not generated
   * again); skipped / missed / failed = not generated (see detail). */
  result: "generated" | "recovered" | "existing" | "task_deleted" | "skipped" | "missed" | "failed" | "not_due";
  detail?: string | null;
}
/** POST /responsibilities/{id}/owners/: the new owner row plus what happened to today's work. */
export interface OwnerAssignmentResult extends ResponsibilityOwner {
  /** Today's open tasks moved from the previous owner (only when the new owner starts today). */
  transferred_tasks?: { id: number; reference: string; title: string }[];
  /** Today's immediate generation outcome per schedule (only when the new owner starts today). */
  today_generation?: TodayGeneration[];
}
/** POST /responsibilities/setup/: the created responsibility plus today's generation outcome. */
export interface ResponsibilitySetupResult extends Responsibility { today_generation?: TodayGeneration[]; }
export interface ResponsibilityInput {
  code: string; name: string; description?: string; department: number; category: number;
  template?: number | null; priority?: TaskPriority;
}
export type Frequency = "DAILY" | "MONTHLY" | "WEEKLY" | "ONCE"; // Phase B: WEEKLY, ONCE
export type NonWorkingDayPolicy = "SKIP" | "NEXT_WORKING_DAY" | "PREVIOUS_WORKING_DAY";
export interface RecurringSchedule {
  id: number; responsibility: ResponsibilityRef; title: string; description: string;
  frequency: Frequency; run_time: string; day_of_month: number | null;
  non_working_day_policy: NonWorkingDayPolicy; is_active: boolean; effective_from: string;
  effective_to: string | null; version: number; created_at: string; updated_at: string;
  /** Phase A (server-decided): may the signed-in user edit it. */
  can_manage: boolean;
  /** Phase B: WEEKLY weekdays (0=Monday .. 6=Sunday) and the ONCE date (always sent by the API). */
  weekdays?: number[]; run_date?: string | null;
}
/** Phase A: schedule fields for setup and "Add schedule" (DAILY / MONTHLY only). */
export interface ScheduleInput {
  title?: string; description?: string; frequency: Frequency; run_time: string;
  day_of_month?: number | null; non_working_day_policy?: NonWorkingDayPolicy;
  /** Omitted for ONCE: the server derives that window from run_date (Phase B). */
  effective_from?: string; effective_to?: string | null;
  weekdays?: number[]; run_date?: string | null; // Phase B
}
export interface ScheduleCreateInput extends ScheduleInput { responsibility: number; title: string; }
/** Phase A: POST /responsibilities/setup/ — responsibility + optional owner + first schedule. */
export interface ResponsibilitySetupInput extends ResponsibilityInput {
  owner?: { employee: number; effective_from: string; note?: string } | null;
  schedule: ScheduleInput;
  /** Optional responsibility deadline (SLA) in minutes; HR / Admin only. */
  deadline_minutes?: number | null;
}
export type OccurrenceStatus = "GENERATED" | "SKIPPED" | "MISSED" | "FAILED";
export interface ScheduleOccurrence {
  id: number; schedule: number; schedule_title: string; responsibility: ResponsibilityRef;
  occurrence_date: string; status: OccurrenceStatus;
  task: { id: number; reference: string; status: string } | null; assignee: EmployeeRef | null;
  generated_at: string | null; detail: string; created_at: string;
}
export type CalendarDayKind = "HOLIDAY" | "SPECIAL_WORKING_DAY";
export interface CalendarDay { id: number; date: string; kind: CalendarDayKind; name: string; created_at: string; }
export interface CompanyCalendar {
  code: string; name: string; weekly_off_weekdays: number[]; saturday_working_occurrences: number[];
  saturday_rule?: { text: string; pattern: Record<string, number[]>; note: string };
  days: CalendarDay[];
}

// --- Phase 5.1: daily activities and Admin (Boss) monitoring ---
export type CompletionResult = "ON_TIME" | "LATE" | "NO_DEADLINE";
export interface DailyActivity {
  task_id: number; reference: string; title: string; responsibility: ResponsibilityRef | null;
  occurrence_date: string | null;
  /** Kept for older clients: the SLA start, or the schedule time while not started. Prefer
   * scheduled_at (the occurrence time) and sla_start_at (the effective SLA start). */
  scheduled_start: string | null; deadline: string | null;
  /** When the occurrence was scheduled (recorded at generation). */
  scheduled_at?: string | null;
  /** When the resolution SLA runs from (a hold moves it); null while not started. */
  sla_start_at?: string | null;
  /** Resolution SLA already overdue when generated (system-caused); null = not recorded. */
  arrived_overdue?: boolean | null;
  /** Acknowledgement SLA already overdue when generated; null = not recorded. */
  ack_arrived_overdue?: boolean | null;
  status: TaskStatus; sla_state: SlaState | null; sla_note: string | null;
  /** Seconds to the deadline when the server answered (negative = overdue). */
  remaining_seconds: number | null; completed_at: string | null;
  completion_result: CompletionResult | null; is_overdue: boolean; assignee: EmployeeRef;
}
export interface DailyActivityList { date: string; server_time: string; activities: DailyActivity[]; }
export interface WorkCounts { total: number; completed: number; pending: number; overdue: number; completed_late: number; }
export interface MonitoredEmployee extends EmployeeRef { department: DepartmentRef; }
export interface EmployeeWorkSummary { employee: MonitoredEmployee; daily_activity: WorkCounts; assigned_tasks: WorkCounts; }
export interface OperationsSummary { date: string; server_time: string; employees: EmployeeWorkSummary[]; }
/** Operations Manager team view: the same summary for their own department (forced by the server). */
export interface TeamOperationsSummary extends OperationsSummary { department: DepartmentRef; }
export interface AssignedTaskRow {
  task_id: number; reference: string; title: string; priority: TaskPriority;
  raised_by: UserRef; department: DepartmentRef; category: CategoryRef | null; assigned_at: string;
  assigned_by: UserRef; deadline: string | null; status: TaskStatus; sla_state: SlaState | null;
  completed_at: string | null; completion_result: CompletionResult | null; completed_on_day: boolean; is_overdue: boolean;
}
export interface EmployeeDailyActivities { date: string; server_time: string; employee: MonitoredEmployee; counts: WorkCounts; activities: DailyActivity[]; }
export interface EmployeeAssignedTasks { date: string; server_time: string; employee: MonitoredEmployee; counts: WorkCounts; tasks: AssignedTaskRow[]; }

// --- Phase 6A: Admin (Boss) Command Center (read-only) ---
/** Never assumed healthy: HEALTHY, FAILED, NEVER_RUN or UNKNOWN. */
export type HealthStatus = "HEALTHY" | "FAILED" | "NEVER_RUN" | "UNKNOWN";
export interface SchedulerJob {
  job: string; name: string; status: HealthStatus; detail: string; last_started_at: string | null;
  last_finished_at: string | null; last_success_at: string | null; last_summary: Record<string, number>;
}
export interface SlaCounts {
  not_started: number; on_track: number; warning: number; critical: number; overdue: number;
  completed_on_time: number; completed_late: number;
}
export interface RecentEvent { id: number; action: string; entity_type: string; entity_id: string; actor: UserRef | null; occurred_at: string; }
export interface CommandCenterSummary {
  date: string; server_time: string; scheduler: SchedulerJob[];
  todays_occurrences: { generated: number; skipped: number; missed: number; failed: number };
  operations: { daily_activity: WorkCounts; assigned_tasks: WorkCounts };
  sla: { daily_activity: SlaCounts; assigned_tasks: SlaCounts };
  overview: CommandCenterOverview;
  employees: CommandCenterEmployee[]; recent_events: RecentEvent[];
}
export interface HealthCheck { name: string; status: HealthStatus; detail: string; }
export interface CommandCenterHealth { checked_at: string; overall: HealthStatus; checks: HealthCheck[]; }

// --- Phase 6B: read-only operational monitoring ---
/** Factual states of open work (not a score): OVERDUE, CRITICAL, WARNING, BLOCKED, ON_TRACK, NO_ACTIVE_WORK. */
export type AttentionState = "OVERDUE" | "CRITICAL" | "WARNING" | "BLOCKED" | "ON_TRACK" | "NO_ACTIVE_WORK";
export type WorkSource = "SCHEDULED" | "MANUAL";
export interface CommandCenterEmployee extends EmployeeWorkSummary { attention: AttentionState[]; }
export interface CommandCenterOverview {
  employees: { total_active: number; with_work: number };
  daily_activities: { scheduled: number; completed: number; pending: number; in_progress: number; blocked: number; overdue: number };
  assigned_tasks: { total: number; active: number; completed: number; pending: number; in_progress: number; blocked: number; overdue: number };
  sla: { on_track: number; warning: number; critical: number; overdue: number };
}
export interface CommandCenterFilters {
  date?: string; department?: string; employee?: string; source?: WorkSource | ""; status?: TaskStatus | ""; sla_state?: SlaState | "";
}
export interface SlaAttentionItem {
  employee: MonitoredEmployee; task_id: number; reference: string; title: string; source: WorkSource;
  status: TaskStatus; deadline: string | null; sla_state: SlaState; remaining_seconds: number | null;
}
export interface SlaAttention {
  date: string; server_time: string; critical: SlaAttentionItem[]; warning: SlaAttentionItem[]; overdue: SlaAttentionItem[];
  on_track: SlaAttentionItem[]; not_started: SlaAttentionItem[];
}
export interface CommandCenterEmployeeDetail {
  date: string; server_time: string; employee: MonitoredEmployee; attention: AttentionState[];
  daily_activities: (DailyActivity & { source: WorkSource })[];
  assigned_tasks: (AssignedTaskRow & { source: WorkSource; remaining_seconds: number | null })[];
}

// --- Phase 9: overdue cases (exact backend contract: apps/overdue/api/serializers.py) ---
/** One controlled vocabulary for the employee's reason and the reviewer's authoritative cause. */
export const OVERDUE_CAUSES = ["DEPENDENCY", "EMPLOYEE", "SYSTEM", "CLIENT", "OTHER"] as const;
export type OverdueCause = (typeof OVERDUE_CAUSES)[number];
export type OverdueStatus = "OPEN" | "REASON_SUBMITTED" | "REVIEWED" | "CLARIFICATION_REQUIRED";
/** Dec 2026: the reviewer's decision on a submitted reason ("" on cases reviewed before it existed). */
export type OverdueReviewDecision = "ACCEPTED" | "REJECTED" | "CLARIFICATION_REQUIRED";
export type OverdueHistoryKind = "REASON_SUBMITTED" | "REASON_RESUBMITTED" | "ACCEPTED" | "REJECTED" | "CLARIFICATION_REQUESTED";
export interface OverdueHistoryEvent {
  id: number; kind: OverdueHistoryKind; actor: { id: number; email: string }; category: OverdueCause | "";
  text: string; case_version: number; created_at: string;
}
export type OverdueOpenedVia = "TICK" | "COMPLETION" | "REPAIR";
/** The overdue API's user reference has no full_name (unlike UserRef). */
export interface OverdueUserRef { id: number; email: string; }
export interface OverdueEmployeeRef extends EmployeeRef { employee_code: string | null; }
export interface OverdueCase {
  id: number; status: OverdueStatus; opened_at: string; opened_via: OverdueOpenedVia;
  // Facts copied when the case opened (read-only). The employee is the assignee at breach time.
  task_id: number; task_reference: string; task_title: string; employee: OverdueEmployeeRef;
  department: DepartmentRef; task_creator: OverdueUserRef; task_assigned_at: string;
  priority: TaskPriority; category_name: string; sla_start_at: string; sla_due_at: string;
  sla_rule_code: string; sla_rule_name: string; overdue_at: string; completed_at: string | null;
  /** Server-computed: frozen at completion, otherwise counted to now. */
  overdue_minutes: number;
  // The employee's reason (never the final cause). "" until submitted.
  reason_category: OverdueCause | ""; explanation: string; submitted_at: string | null; submitted_by: OverdueUserRef | null;
  // The reviewer's authoritative cause. "" until reviewed.
  cause: OverdueCause | ""; review_remark: string; reviewed_at: string | null; reviewed_by: OverdueUserRef | null;
  /** ACCEPTED or REJECTED once reviewed; "" before, and on cases reviewed before decisions existed. */
  review_decision?: OverdueReviewDecision | "";
  /** Append-only history: every reason submission, resubmission and reviewer decision (oldest first). */
  history?: OverdueHistoryEvent[];
  version: number;
  /** Server-decided for the signed-in user (scope, ownership, no self-review). */
  can_submit: boolean; can_review: boolean;
}
/** Backend list filters (apps/overdue/filters.py) plus StandardPagination's page / page_size. */
export interface OverdueCaseFilters {
  status?: OverdueStatus; employee?: number; department?: number; date_from?: string; date_to?: string;
  cause?: OverdueCause; reason_category?: OverdueCause; task?: number; priority?: TaskPriority;
  page?: number; page_size?: number;
}
export interface OverdueReasonInput { version: number; reason_category: OverdueCause; explanation: string; }
export interface OverdueReviewInput { version: number; cause: OverdueCause; remark: string; }
export interface OverdueDecisionInput { version: number; decision: OverdueReviewDecision; remark?: string; cause?: OverdueCause; }

// --- Phase 7.4: KRA performance (exact backend contract: apps/performance/api/kra_report_serializers.py) ---
/** What an employee sees of one of their KRA months (no raw status is ever sent). */
export type KraEmployeeState = "PROVISIONAL" | "PENDING_REVIEW" | "FINALIZED";
/** Decimals travel as strings with 6 places; the UI shows 2 (section 13). */
export interface KraMyMonthRow {
  id: number; year: number; month: number; state: KraEmployeeState;
  /** Only for PROVISIONAL and FINALIZED months; null otherwise. */
  final_total: string | null; max_points_applicable: string | null; band: string | null;
  /** 10-point score (N/A rescaled); null when not shown or nothing applies. */
  scaled_total?: string | null;
}
export interface KraMyHistory {
  employee: { id: number; full_name: string; date_of_joining: string | null };
  current: { year: number; month: number };
  months: KraMyMonthRow[];
}
export interface KraMyComponent {
  label: string; applicable: boolean; na_label: string | null; achievement_pct: string | null;
  on_time_count: number; late_count: number; overdue_count: number;
}
/** 29 Oct 2026: stored actual vs target of a measured KPI (null / "" for task and HR-scored KPIs). */
export interface KraMeasuredFields {
  actual_value?: string | null; target_value?: string | null; unit?: string; direction?: string;
  target_basis?: string; target_source?: string; eligible_working_days?: number | null;
}
export interface KraMyKpi extends KraMeasuredFields {
  name: string; weight: string; not_applicable: boolean; na_label: string | null;
  achievement_pct: string | null; benchmark_pct?: string | null; auto_points: string | null; final_points: string | null;
  components: KraMyComponent[];
}
export interface KraMyDeduction { rule: string; kpi: string; component: string; points: string; }
/** PENDING_REVIEW months carry only id / year / month / state. */
export interface KraMyMonth {
  id: number; year: number; month: number; state: KraEmployeeState;
  auto_total?: string; final_total?: string; max_points_applicable?: string; band?: string;
  scaled_total?: string | null;
  kpis?: KraMyKpi[]; deductions?: KraMyDeduction[];
  /** FINALIZED months only (round 2, policy s11): when I acknowledged it; null = not yet. */
  acknowledged_at?: string | null;
}
export type KraAnnualExclusion = "NO_RECORD" | "NOT_FINALIZED" | "LEGACY_SCALE" | "NOTHING_APPLICABLE";
export interface KraMyAnnual {
  year: number; applicable_months: number; annual_total: string | null; annual_average: string | null;
  /** P-20 (round 2): the annual average classified with the plan's annual band table; "" = nothing counted. */
  annual_band?: string;
  maximum_total: string;
  months: { id: number; month: number; final_total: string; max_points_applicable: string; scaled_total?: string; band: string }[];
  excluded: { month: number; reason: KraAnnualExclusion }[];
}
/** The existing legacy (0-100) report row (apps/performance/api/serializers.py), fields used here. */
export interface LegacyPerformanceRow {
  id: number; employee: { id: number; employee_id: string; full_name: string };
  year: number; month: number; status: string; overall_score: string | null; performance_band: string;
}
export interface KraListRow {
  id: number;
  employee: { id: number; employee_code: string | null; full_name: string };
  /** The department recorded when the month was calculated. */
  department: { id: number; code: string; name: string } | null;
  year: number; month: number; status: string; provisional: boolean; reopen_count: number;
  max_points_applicable: string | null; auto_total: string | null; adjustment_total: string | null;
  deduction_total: string | null; final_total: string | null; band: string; band_ceiling: string;
  /** 10-point score (N/A rescaled); null when nothing applies. */
  scaled_total?: string | null;
  finalized_at: string | null;
}
export interface KraListFilters {
  year?: number; month?: number; employee?: number; department?: number;
  band?: string; provisional?: "true" | "false"; page?: number; page_size?: number;
}
/** The HR / Admin month detail (apps/performance/api/review_serializers.py KraRevMonthSerializer). */
export interface KraReviewComponent {
  component_id: number; label: string; source_type: string; applicable: boolean; na_reason: string;
  normalized_share: string | null; achievement_pct: string | null; manual_achievement_pct: string | null;
  entered_by: number | null; entered_at: string | null;
  on_time_count: number; late_count: number; overdue_count: number; excluded_count: number;
  deduction_points: string;
  /** HR's reason for the latest manual score / N/A of this component ("" when none). */
  hr_reason: string;
}
export interface KraReviewKpi extends KraMeasuredFields {
  kpi_id: number; code: string; name: string; weight: string; not_applicable: boolean; na_reason: string;
  achievement_pct?: string | null; benchmark_pct?: string | null;
  auto_points: string | null; adjustment_points: string; deduction_points: string; final_points: string | null;
  points_before_deductions?: string;
  /** At least one component of this KPI was marked not applicable by HR. */
  hr_marked_na?: boolean;
  adjustment_applied?: boolean; latest_adjustment_id?: number | null;
  components?: KraReviewComponent[];
  adjustments?: {
    id: number; before_points: string; adjustment_points: string; after_points: string;
    reason: string; actor: number; created_at: string;
  }[];
}
export interface KraReviewApplication {
  id: number; rule_id?: number; rule_code: string; rule_name: string; kind: string; scope: string; kpi_id: number | null;
  component_id: number | null; percent: string | null; ceiling_band: string; evidence: string; reason: string;
  applied_by?: number; applied_at: string; reverses: number | null; reversed_by: number | null; active: boolean;
}
export interface KraReviewLine {
  scope: string; rule_id?: number; rule_code: string; rule_name: string; kpi_id?: number | null; kpi: string;
  component_id?: number | null; component: string; rate_pct: string | null; effective: boolean;
  /** After the 50% month cap. */
  points: string;
  /** Before the 50% month cap. */
  eligible_points?: string;
  application_ids?: number[]; ceiling_band?: string;
}
/** The 50% month deduction cap (approved 16 Oct 2026). */
export interface KraReviewCap {
  limit_pct: string; base_points: string; limit_points: string; eligible_points: string; applied: boolean;
  /** false: the month was finalized before the cap rule and is shown exactly as stored. */
  in_force?: boolean;
}
export interface KraReviewRule {
  id: number; code: string; name: string; kind: "PERCENT_RANGE" | "BAND_CEILING" | string;
  scope: "COMPONENT" | "KPI" | "OVERALL" | string; min_pct: string | null; max_pct: string | null;
}
export interface KraReviewBlocker {
  kind: "UNDECIDED_GAP" | "MANUAL_ENTRY_MISSING" | string; component: string;
  occurrence_id?: number; component_id?: number; message: string;
}
export interface KraReviewMonth {
  id: number; employee: number; year: number; month: number; status: string; version: number;
  employee_name?: string;
  /** The month belongs to the signed-in user: every review action is refused (403). */
  is_own_month?: boolean;
  /** N1: an HR employee's month (D-03); review actions need performance.review_hr_performance. */
  requires_boss_authority?: boolean;
  plan_version: number | null; cutoff_at: string | null; provisional: boolean;
  max_points_applicable: string | null; auto_total: string | null; adjustment_total: string | null;
  deduction_total: string | null; final_total: string | null;
  /** Score on the 10-point scale (N/A KPIs excluded from the denominator); null when nothing applies. */
  scaled_total?: string | null;
  band: string; band_ceiling: string;
  deduction_cap?: KraReviewCap; deduction_rules?: KraReviewRule[];
  reopen_count: number; reviewed_by?: number | null; reviewed_at: string | null;
  finalized_by?: number | null; finalized_at: string | null;
  kpis: KraReviewKpi[];
  deduction_applications: KraReviewApplication[];
  deduction_lines: KraReviewLine[];
  blockers: KraReviewBlocker[];
  /** Item M: the employee's acknowledgement of each finalization round (round = reopen count). */
  current_acknowledged_at?: string | null;
  acknowledgements?: KraReviewAcknowledgement[];
}
export interface KraReviewAcknowledgement { finalization_round: number; acknowledged_at: string; final_total: string | null; band: string; }

/** Phase 7.5A KRA configuration (apps/performance/api/config_serializers.py). Choice values are
 * plain strings validated by the backend; decimals travel as strings and are never computed on. */
export type KpiCfgStatus = "DRAFT" | "ACTIVE" | "RETIRED";
export type KpiCfgModel = "LEGACY_WEIGHTED" | "KRA_POINTS";
export interface KpiCfgKpi { id: number; code: string; name: string; description: string; is_active: boolean; }
export interface KpiCfgVersionedRef { id: number; code: string; version: number; name: string; status: KpiCfgStatus; }
export interface KpiCfgPlanRef {
  id: number; configuration: string; version: number; name: string; status: KpiCfgStatus; calculation_model: KpiCfgModel;
}
export interface KpiCfgComponent {
  id: number; plan_line: number; position: number; source_type: string;
  responsibility: { id: number; code: string; name: string } | null; label: string;
  contribution_share: string; task_scope: string; manual_match: string; verification_policy: string;
  /** METRIC components only: the system metric (performance/metric-catalogue/) that measures it. */
  metric_code?: string;
  /** Optional per-component target / direction / benchmark (Insurance child KPIs). Blank target = judged against the line. */
  target_value?: string | null; direction?: string; scoring_rule?: KpiCfgVersionedRef | null;
}
/** One implemented system metric (GET /performance/metric-catalogue/). */
export interface KpiCfgMetric {
  code: string; unit: string; label: string; description?: string; period?: string;
  day_measurable?: boolean; day_note?: string;
}
export interface KpiCfgLine {
  id: number; plan_version: number; kpi: { id: number; code: string; name: string }; name: string;
  display_name: string; weight: string; scoring_rule: KpiCfgVersionedRef | null; position: number;
  components: KpiCfgComponent[];
  // Policy targets (18 Oct): used by system-measured (METRIC) and MIS-entered (MANUAL_ACTUAL) lines.
  target_value?: string | null; target_basis?: string; target_is_placeholder?: boolean; target_note?: string;
  group_label?: string; evidence_required?: boolean;
  /** HR H05 line only: typed IAP parameters (HR IAP event workflow); null/absent on every other line. */
  iap_params?: { min_attendees: number | null; monthly_target: number | null; definition_version: number } | null;
}
export interface KpiCfgDeductionRule {
  id: number; plan_version: number; code: string; name: string; kind: string; scope: string;
  min_pct: string | null; max_pct: string | null;
  ceiling_band: { id: number; name: string; min_points: string } | null;
  stacking: string; cap_pct: string | null; uncapped: boolean; priority: number | null; description: string;
}
export interface KpiCfgPlan {
  id: number; configuration: string; version: number; name: string; calculation_model: KpiCfgModel;
  status: KpiCfgStatus; effective_from: string; effective_to: string | null; band_scheme: KpiCfgVersionedRef | null;
  credit_on_time: string | null; credit_late: string | null; credit_overdue: string | null;
  deduction_stacking_method: string; created_at: string; activated_at: string | null;
  retired_at: string | null; retire_reason: string;
}
export interface KpiCfgPlanDetail extends KpiCfgPlan {
  lines: KpiCfgLine[]; deduction_rules: KpiCfgDeductionRule[];
  /** N1: an HR-department plan family (D-02); changing it needs performance.configure_hr_kpis. */
  is_hr_restricted?: boolean;
  /** Dec 2026: who the plan is for (read-only); the Add component dialog uses it to offer only the
   * relevant responsibilities. Absent on older servers. */
  plan_context?: KpiCfgPlanContext;
}
export interface KpiCfgPlanContext {
  departments: { id: number; code: string; name: string }[]; roles: string[]; employees: { id: number; full_name: string }[];
}
export interface KpiCfgReadiness {
  plan_id: number; status: KpiCfgStatus; calculation_model: KpiCfgModel; ready: boolean;
  problems: string[]; checked_on: string;
}
export interface KpiCfgStep { min_achievement_pct: string; score_pct: string; }
export interface KpiCfgScoringRule {
  id: number; code: string; version: number; name: string; status: KpiCfgStatus; effective_from: string;
  effective_to: string | null; below_min_score_pct: string | null; steps: KpiCfgStep[];
  activated_at: string | null; retired_at: string | null; retire_reason: string;
}
export interface KpiCfgBand { id: number; name: string; min_points: string; position: number; }
export interface KpiCfgBandScheme {
  id: number; code: string; version: number; name: string; status: KpiCfgStatus; effective_from: string;
  effective_to: string | null; bands: KpiCfgBand[]; activated_at: string | null; retired_at: string | null;
  retire_reason: string;
}
export interface KpiCfgPlanDefault {
  id: number; department: { id: number; code: string; name: string }; role: string; configuration: string;
  effective_from: string; effective_to: string | null; created_at: string; ended_at: string | null;
}
export interface KpiCfgOverride {
  id: number; employee: { id: number; full_name: string }; plan_version: KpiCfgPlanRef;
  effective_from: string; effective_to: string | null; reason: string; created_at: string;
}
/** Item G: one employee's own target for one KPI (precedence: this > the plan line's target). */
export type KpiCfgTargetOverrideStatus = "PROPOSED" | "APPROVED" | "REJECTED";
export interface KpiCfgTargetOverride {
  id: number; employee: { id: number; full_name: string }; kpi: { id: number; code: string; name: string };
  target_value: string; effective_from: string; effective_to: string | null; reason: string;
  created_by: number; created_at: string; ended_by: number | null; ended_at: string | null;
  /** 29 Oct 2026: maker-checker. Only an APPROVED override is used by the KRA engine. */
  status: KpiCfgTargetOverrideStatus; decided_by: number | null; decided_at: string | null; decision_note: string;
  /** The plan version the override was bound to; null / "" = an older override never bound to one. */
  plan_version: number | null; bound_target_basis: "" | "PER_MONTH" | "PER_WORKING_DAY";
}
/** Ending an approved target override needs a request that a different approver decides. */
export type KpiCfgEndRequestStatus = "PROPOSED" | "APPROVED" | "REJECTED" | "WITHDRAWN";
export interface KpiCfgTargetOverrideEndRequest {
  id: number;
  override: number;
  employee: { id: number; full_name: string };
  kpi: { id: number; code: string; name: string };
  target_value: string;
  override_effective_from: string;
  override_effective_to: string | null;
  last_day: string;
  reason: string;
  requested_by: number; requested_at: string;
  status: KpiCfgEndRequestStatus;
  decided_by: number | null; decided_at: string | null; decision_note: string;
  withdrawn_by: number | null; withdrawn_at: string | null; withdrawal_reason: string;
}
/** 29 Oct 2026: one KPI's target in every version of a plan family, with its audited changes. */
export interface KpiCfgTargetHistoryVersion {
  version: number; status: KpiCfgStatus; effective_from: string; effective_to: string | null;
  activated_at: string | null; retired_at: string | null; in_plan: boolean;
  target_value: string | null; target_basis: string; target_is_placeholder: boolean | null; target_note: string;
  weight: string | null;
}
export interface KpiCfgTargetHistoryEvent {
  at: string; actor: number | null; action: "line_created" | "line_updated" | "line_placeholder_cleared" | string;
  version: number | null; old: Record<string, unknown> | null; new: Record<string, unknown> | null; approval_reference: string;
}
export interface KpiCfgTargetHistory {
  configuration: string; kpi: string; unit: string; direction: string;
  versions: KpiCfgTargetHistoryVersion[]; events: KpiCfgTargetHistoryEvent[];
  overrides: Record<KpiCfgTargetOverrideStatus, number>;
}
export interface KpiCfgResolution {
  employee: { id: number; full_name: string }; date: string; state: "RESOLVED" | "NO_PLAN" | "AMBIGUOUS_ROLE";
  source: "OVERRIDE" | "DEFAULT" | null; reason: string; roles: string[]; plan_version: KpiCfgPlanRef | null;
  override_id: number | null; default_id: number | null; matching_default_ids: number[];
}

// --- Lead Management ---

export const LEAD_SOURCES = [
  { code: "META_ADS", label: "Meta Ads" },
  { code: "GOOGLE_ADS", label: "Google Ads" },
  { code: "WEBSITE", label: "Website" },
  { code: "REFERRAL", label: "Referral" },
  { code: "IAP", label: "IAP" },
  { code: "WALK_IN", label: "Walk-in" },
  { code: "OTHER", label: "Other" },
] as const;

/** A source a person may choose when creating or filtering leads (LEAD_SOURCES). */
export type SelectableLeadSourceCode = (typeof LEAD_SOURCES)[number]["code"];
/** A source the API may report. RM_INTERNAL_ENTRY is display only, never selectable. */
export type LeadSourceCode = SelectableLeadSourceCode | "RM_INTERNAL_ENTRY";

export type LeadStage = "UNASSIGNED" | "ASSIGNED" | "CONVERTED" | "CLOSED";

export interface LeadSourceInfo {
  code: LeadSourceCode;
  label: string;
  detail?: string;
}

export interface LeadRow {
  closure_pending?: boolean;
  id: number;
  ref: string;
  name: string;
  organization_name?: string;
  phone: string;
  email: string;
  city: string;
  product_interest: string;
  stage: LeadStage;
  assigned_rm: number | null;
  assigned_rm_name: string | null;
  rm_inactive_reason: string | null;
  version: number;
  created_at: string;
  source?: LeadSourceInfo;
}

export interface LeadEvent {
  id: number;
  action: string;
  actor: string;
  reason: string;
  changes: Record<string, unknown>;
  created_at: string;
}

export interface LeadAssignmentHistory {
  id: number;
  rm: number;
  rm_name: string;
  assigned_at: string;
  ended_at: string | null;
  reason: string;
}

export const CALL_OUTCOMES = [
  "CONNECTED_INTERESTED", "CONNECTED_NOT_INTERESTED", "NO_ANSWER", "BUSY_CALL_BACK", "WRONG_NUMBER", "SWITCHED_OFF",
] as const;
export type CallOutcome = (typeof CALL_OUTCOMES)[number];

/** One logged call. The server sets logged_by and logged_at; the client can never send them. */
export interface LeadCallHistory {
  id: number;
  called_at: string;
  logged_at: string;
  outcome: CallOutcome;
  outcome_label: string;
  notes: string;
  next_followup_at: string | null;
  logged_by: string;
  /** Item I: a call marked as a duplicate stays in the history but counts for nothing. */
  voided?: boolean;
  duplicate_of?: number | null;
  void_reason?: string;
  voided_at?: string | null;
}

export interface CallVoidInput { duplicate_of: number; reason: string; }

export interface CallLogInput {
  outcome: CallOutcome;
  notes?: string;
  called_at?: string;
  next_followup_at?: string | null;
}

export interface FollowupItem {
  lead_id: number;
  ref: string;
  name: string;
  phone: string;
  city: string;
  call_id: number;
  next_followup_at: string;
  last_outcome: CallOutcome | null;
  last_outcome_label: string | null;
}

export interface FollowupQueue {
  as_of: string;
  counts: { overdue: number; today: number; upcoming: number };
  overdue: FollowupItem[];
  today: FollowupItem[];
  upcoming: FollowupItem[];
}

/** Not Interested closure request, as an RM sees it: who asked is only "You" or "Previous RM". */
export interface ClosureRmView {
  id: number;
  status: "PENDING" | "APPROVED" | "REJECTED";
  reason: string;
  requested_at: string;
  requested_by: "You" | "Previous RM";
  decision_note: string;
  decided_at: string | null;
}

/** The same request for Marketing / Admin, with the real people. */
export interface ClosureRecord {
  id: number;
  status: "PENDING" | "APPROVED" | "REJECTED";
  reason: string;
  requested_at: string;
  requested_by: string;
  decided_at: string | null;
  decided_by: string | null;
  decision_note: string;
}

export interface ClosureQueueItem {
  request_id: number;
  lead_id: number;
  ref: string;
  name: string;
  phone: string;
  assigned_rm_name: string | null;
  version: number;
  reason: string;
  requested_by: string;
  requested_at: string;
}

export interface ClosureDecisionInput {
  decision: "APPROVE" | "REJECT";
  version: number;
  note?: string;
}

export interface LeadDetail extends LeadRow {
  closure_requests?: ClosureRecord[];
  marketing_remarks: string;
  assigned_at: string | null;
  events: LeadEvent[];
  assignments: LeadAssignmentHistory[];
  call_history: LeadCallHistory[];
  next_followup_at: string | null;
}

export interface MyLead {
  closure_pending?: ClosureRmView | null;
  last_closure_rejection?: ClosureRmView | null;
  id: number;
  ref: string;
  name: string;
  phone: string;
  email: string;
  city: string;
  product_interest: string;
  stage: LeadStage;
  assigned_at: string | null;
  call_history: LeadCallHistory[];
  next_followup_at: string | null;
}

export interface LeadCreateInput {
  name: string;
  /** Mandatory for every new lead (Dec 2026). */
  organization_name: string;
  phone: string;
  email?: string;
  city?: string;
  product_interest?: string;
  marketing_remarks?: string;
  source: SelectableLeadSourceCode;
  source_detail?: string;
  override_reason?: string;
}

export interface LeadUpdateInput {
  version: number;
  reason: string;
  override_reason?: string;
  name?: string;
  organization_name?: string;
  phone?: string;
  email?: string;
  city?: string;
  product_interest?: string;
  marketing_remarks?: string;
}

export interface LeadFilters {
  page?: number;
  /** The backend reads `q` (and `search` as an alias since 18 Oct). */
  q?: string;
  search?: string;
  stage?: LeadStage | "";
  assigned_rm?: number | string;
  /** Only honoured for holders of leads.view_lead_source. */
  source?: string;
  /** CONVERTED leads are hidden unless asked for (or a stage filter is set). */
  include_converted?: boolean | "";
}

export interface AssignableLeadRm {
  id: number;
  full_name: string;
}

export interface LeadDuplicate {
  id: number;
  ref: string;
  name: string;
  stage: LeadStage;
  assigned_rm: number | null;
}

// --- 18 Oct: closure evidence, lead import -------------------------------------------------
export type DenialEvidenceKind = "CALL_RECORDING" | "MESSAGE" | "OTHER";
export const DENIAL_EVIDENCE_LABEL: Record<DenialEvidenceKind, string> = {
  CALL_RECORDING: "Call recording", MESSAGE: "Message (WhatsApp / SMS / e-mail)", OTHER: "Other record",
};
export interface ClosureRequestInput { reason: string; evidence_kind: DenialEvidenceKind | ""; evidence_ref: string; denied_at?: string | null; }
export interface LeadImportRow { row: number; status: "OK" | "ERROR" | "DUPLICATE_IN_FILE" | "DUPLICATE_EXISTING"; errors: string[]; duplicate_of: string | null; name: string; }
export interface LeadImportResult { total: number; counts: Record<string, number>; rows: LeadImportRow[]; created?: { row: number; lead: number; ref: string }[]; }

// --- Clients ----------------------------------------------------------------------------------
export type KycStatus = "UNKNOWN" | "PENDING" | "COMPLETED";
export interface ChoiceRef { code: string; label: string; }
export interface ClientChoice { id: number; kind: "CLIENT_TYPE" | "POTENTIAL"; code: string; label: string; sort_order: number; is_active: boolean; }
export interface ClientRow {
  id: number; client_code: string; name: string; mobile: string; email: string; city: string;
  client_type: ChoiceRef | null; potential: ChoiceRef | null; kyc_status: KycStatus;
  assigned_rm: number; assigned_rm_name: string; is_active: boolean; onboarded_at: string; version: number;
}
export interface ClientDetail extends ClientRow {
  pan: string | null; kyc_completed_on: string | null; remarks: string; mobile_override: boolean;
  source_lead: string | null; allowed_actions: string[]; review_due_on: string | null; // P5: null for KYC-only readers
  /** K2 (28 Oct 2026): why new business cannot be submitted now (KYC not completed); null = allowed. */
  submit_blocked_reason?: string | null;
}
export type PortfolioMetric = "AUM" | "SIP" | "INSURANCE_PREMIUM" | "LOAN_SANCTIONED" | "LOAN_OUTSTANDING";
export type MetricState = "KNOWN" | "UNKNOWN" | "NOT_APPLICABLE";
export interface PortfolioRow { metric: PortfolioMetric; label: string; state: MetricState; amount: string | null; as_of_date: string | null; entered_amount: string | null; entered_frequency: string; recorded: boolean; }
export interface PortfolioInput { state: MetricState; amount?: string | null; frequency?: string; as_of_date: string; reason: string; }
/** Phase 4 (31 Oct 2026): read-only history behind the Client Context. */
export interface PortfolioChangeRow {
  id: number; metric: PortfolioMetric; old_state: string; old_amount: string | null; old_as_of_date: string | null;
  new_state: string; new_amount: string | null; new_as_of_date: string; new_source_amount: string | null;
  new_source_frequency: string; reason: string; actor: string; created_at: string;
}
export interface ReviewHistoryRow {
  id: number; status: ReviewStatus; review_date: string; submitted_at: string | null; decided_at: string | null;
  decision_remarks: string; proposer_name: string; decided_by_name: string; revisions_count: number;
}
export interface ActivityContextRow {
  id: number; kind_name: string; is_meeting: boolean; mode: string; occurred_at: string; purpose: string; outcome: string;
  rm: number; rm_name: string; corrected: boolean;
}

/** Phase 3 (31 Oct 2026): GET /crm/flows/ - recorded, verified business transactions by the
 * approved classification. Not AUM and not portfolio valuation. Outflows are never recorded. */
export interface FlowTransaction {
  id: number; client: number; client_code: string; rm: number; rm_name: string; category: string; category_name: string;
  transaction_date: string; amount: string; annualized_amount: string; external_ref: string; verified_at: string | null;
  reversed_at: string | null; verification_lag_days: number | null;
}
export interface FlowSection {
  label: string; definition: string; total: string; count: number;
  by_category: { category: string; category_name: string; total: string; count: number }[];
  by_client: { client: number; client_code: string; client_name: string; total: string; count: number }[];
  by_rm: { rm: number; rm_name: string; total: string; count: number }[];
  transactions: FlowTransaction[]; transactions_truncated: boolean;
  premium_total?: string; annualized_premium_total?: string; monthly_run_rate_total?: string;
}
/** Package 4 (Phase 5): redemption outflow recording coverage. NOT_RECORDED is never zero; PARTIAL crosses the recording start. */
export type OutflowCoverage = "NOT_RECORDED" | "PARTIAL" | "RECORDED";
export interface FlowOutflowRow {
  id: number; request: number; client: number; client_code: string; rm: number; rm_name: string; category: string; category_name: string;
  execution_date: string; amount: string; reference: string; status: string; verified_at: string | null; voided_at: string | null;
}
export interface FlowOutflows {
  status: OutflowCoverage; label: string; note: string; total: string | null; count?: number | null; recording_start?: string;
  by_category?: { category: string; category_name: string; total: string; count: number }[];
  by_client?: { client: number; client_code: string; client_name: string; total: string; count: number }[];
  by_rm?: { rm: number; rm_name: string; total: string; count: number }[];
  transactions?: FlowOutflowRow[]; transactions_truncated?: boolean;
}
export interface FlowNetFlow {
  status: "UNAVAILABLE" | "PARTIAL" | "AVAILABLE"; label: string; value: string | null;
  inflows?: string; outflows?: string | null; categories?: string[]; basis?: string;
}
export interface FlowPeriod {
  label: string; start_date: string; end_date: string;
  investment_inflows: { total: string; count: number }; sip_run_rate: { total: string; count: number };
  insurance_booked: { total: string; count: number }; loan_booked: { total: string; count: number };
  unclassified_business: { total: string; count: number };
  outflows?: { status: OutflowCoverage; total: string | null; count: number | null };
  net_flow?: { status: FlowNetFlow["status"]; value: string | null };
}
export interface FlowReport {
  scope: { start_date: string; end_date: string; as_of: string | null; client: number | null; rm: number | null; category: string | null; group_by: string | null; basis: string; rm_attribution: string };
  notice: string;
  investment_inflows: FlowSection; sip_run_rate: FlowSection; insurance_booked: FlowSection; loan_booked: FlowSection; unclassified_business: FlowSection;
  outflows: FlowOutflows;
  net_flow: FlowNetFlow;
  periods?: FlowPeriod[];
}
export interface FlowParams { start_date?: string; end_date?: string; client?: number; rm?: number; category?: string; as_of?: string; group_by?: "month" | "quarter" }

/** 31 Oct 2026: one client's portfolio-review position (GET /clients/review-schedule/). */
export type ReviewScheduleState = "due" | "overdue" | "in_progress" | "submitted";
export interface ReviewScheduleRow {
  client: number; client_code: string; client_name: string; assigned_rm: number | null; assigned_rm_name: string;
  last_approved_review_date: string | null; due_on: string; days_overdue: number;
  state: ReviewScheduleState | "not_due"; open_review: number | null; open_review_status: string;
  counts_in_current_r13_month: boolean; reviewed_this_month: boolean; allowed_action: "start" | "resume" | "view";
}
export type ReviewStatus = "DRAFT" | "SUBMITTED" | "RECOMMENDED" | "RETURNED" | "APPROVED" | "REJECTED";
/** Release B (30 Oct 2026): what the signed-in user may do on a review (the server re-checks). */
export interface ReviewCapabilities {
  can_edit_draft: boolean; can_submit: boolean; can_revise: boolean; can_recommend: boolean;
  can_return: boolean; can_final_decide: boolean;
  /** Single-Admin workflow: accept directly; `can_recommend` is always false (step retired). */
  can_accept?: boolean; is_legacy_recommended?: boolean;
}
export interface ProposalLine {
  metric: PortfolioMetric; old_state: string; old_amount: string | null; old_as_of_date: string | null;
  old_source_amount: string | null; old_source_frequency: string; new_state: MetricState; new_amount: string | null;
  new_as_of_date: string; new_source_amount: string | null; new_source_frequency: string; reason: string; evidence_reference: string;
}
/** 19 Dec 2026: the RM's Date - As of, Reason and Attachment for one round (no official values). */
export interface ReviewSummary {
  id: number; as_of_date: string; reason: string; nothing_changes: boolean; attachment_name: string;
  ops_task_id: number | null; ops_task_note: string; created_at: string;
}
export interface ReviewRevision {
  summary?: ReviewSummary | null;
  id: number; number: number; status: "DRAFT" | "SUBMITTED"; notes: string; confirms_no_change: boolean;
  base_portfolio_version: number | null; created_by: string; created_at: string; submitted_by: string;
  submitted_at: string | null; version: number; lines: ProposalLine[];
}
export interface ReviewDecision {
  id: number; revision_number: number | null; /** New decisions are all ADMIN; BOSS rows are history. */ stage: "BOSS" | "ADMIN"; action: "RECOMMEND" | "RETURN" | "APPROVE" | "REJECT";
  comment: string; recommendation: string; field_comments: Record<string, string>; observed_portfolio_version: number;
  actor: string; created_at: string;
}
export interface PortfolioReviewDetail extends PortfolioReview {
  official: PortfolioRow[]; portfolio_version: number; stale: boolean; revisions: ReviewRevision[]; decisions: ReviewDecision[];
}
export interface ProposalLineInput {
  metric: PortfolioMetric; state: MetricState; amount?: string | null; frequency?: string; as_of_date: string;
  reason: string; evidence_reference?: string;
}
export interface SnapshotValue { metric: PortfolioMetric; state: MetricState; amount: string | null; as_of_date: string | null; source_amount: string | null; source_frequency: string; }
export interface PortfolioReview {
  id: number; client: number; client_code: string; status: ReviewStatus; review_date: string; notes: string; submitted_at: string | null; decided_at: string | null; decision_remarks: string; version: number; snapshot: SnapshotValue[]; can_decide: boolean;
  revisions_count?: number; proposer_name?: string; capabilities?: ReviewCapabilities;
}
export interface ClientEventRow { id: number; action: string; actor: string; reason: string; changes: Record<string, unknown>; created_at: string; }
export interface ConvertPrefill { lead: number; lead_ref: string; version: number; name: string; mobile: string; email: string; city: string; }
export interface ConvertInput { version: number; name: string; mobile: string; email?: string; pan?: string; city?: string; client_type?: string; potential?: string; remark?: string; }
export type AcquisitionSource = "SELF_GENERATED" | "REFERRAL" | "OTHER";
export interface ClientIntakeInput { name: string; mobile: string; email?: string; city?: string; acquisition_source: AcquisitionSource; referral_name?: string; remarks?: string; idempotency_key: string; }
export interface ClientIntakeResult { id: number; client_code: string; name: string; }

export interface ConvertResult { id: number; client_code: string; name: string; converted_at: string; assigned_rm: number; assigned_rm_name: string; }

// --- CRM ------------------------------------------------------------------------------------
export type TransactionStatus = "SUBMITTED" | "VERIFIED" | "REJECTED" | "REVERSED";
export interface ProductCategory { id: number; code: string; name: string; kpi_bucket: string; sort_order: number; is_active: boolean; }
export interface ActivityKind { id: number; code: string; name: string; is_meeting: boolean; is_call: boolean; sort_order: number; is_active: boolean; }
export interface ChoiceOption { value: string; label: string; }
export interface CrmOptions { product_categories: ProductCategory[]; activity_kinds: ActivityKind[]; meeting_modes: ChoiceOption[]; iap_types: ChoiceOption[]; iap_steps: ChoiceOption[]; iap_min_attendees: number; }
export interface RmActivityRow { id: number; client: number; client_code: string; client_name: string; rm: number; rm_name: string; kind: string; kind_name: string; is_meeting: boolean; mode: string; occurred_at: string; logged_at: string; purpose: string; outcome: string; people_met: string; location: string; notes: string; next_followup_at: string | null; opportunity: number | null; corrects: number | null; corrected: boolean; }
export interface ActivityInput { client: number; kind: string; occurred_at?: string | null; mode?: string; purpose?: string; outcome?: string; people_met?: string; location?: string; notes?: string; next_followup_at?: string | null; opportunity?: number | null; }
export interface TransactionRow {
  id: number; client: number; client_code: string; client_name: string; rm: number; rm_name: string; product_category: string; product_category_name: string; kpi_bucket: string; transaction_date: string; amount: string; frequency: string; annualized_amount: string; external_ref: string; description: string; status: TransactionStatus; submitted_at: string; verified_at: string | null; evidence_ref: string; decision_note: string; commission_estimate: string | null; commission_credited: string | null; counts_for_kpi: boolean; version: number;
  /** P1 (27 Oct 2026): KYC gate at verification (server hint; the server enforces it). */
  client_kyc_status?: string; verify_blocked_reason?: string | null;
  /** Insurance processing of this business, as simply as a CRM user needs it. */
  insurance_status?: "PROCESSING" | "VERIFIED" | "ACTION_NEEDED" | null;
}
// P-03 / P-21 (round 2)
export interface EligibleActualEmployee { id: number; full_name: string; department: string; department_name: string; plan: string; }
/** One evidence-backed actual (append-only; a correction supersedes an earlier entry). */
export interface KpiActualEntryRow {
  id: number; employee: number; year: number; month: number; component: number; component_label: string;
  actual_value: string; evidence_ref: string; note: string; entered_by: string; entered_at: string; supersedes: number | null;
}
export interface EligibleActualComponent { component: number; label: string; kpi_code: string; kpi_name: string; line: string; unit: string; target_value: string | null; target_basis: string; current_value: string | null; current_evidence_ref: string; current_entered_at: string | null; }
export interface EligibleActualComponents { employee: number; year: number; month: number; plan: string; month_finalized: boolean; components: EligibleActualComponent[]; }
export interface ReviewNote { id: number; discussion: string; corrective_action: string; action_owner: number | null; due_date: string | null; created_by: string; created_at: string; }
export interface ReviewNoteInput { discussion: string; corrective_action?: string; action_owner?: number | null; due_date?: string | null; }
export interface OpportunityRow { id: number; rm: number; rm_name: string; client: number | null; client_code: string | null; lead: number | null; lead_ref: string | null; product_category: string; product_category_name: string; potential_value: string | null; expected_close: string | null; stage: "OPEN" | "WON" | "LOST"; notes: string; opened_at: string; last_activity_at: string | null; closed_at: string | null; close_reason: string; version: number; }
export interface OpportunityInput { product_category: string; client?: number | null; lead?: number | null; potential_value?: string | null; expected_close?: string | null; notes?: string; }
export type IapDecision = "VERIFIED" | "REJECTED";
/** N5: decision / decision_reason / decided_at are HR's decision (null until decided); corrects / corrected_by link a rejected session and its one correction. */
export interface IapSessionRow { id: number; held_on: string; attendee_count: number; attendance_evidence_ref: string; lead_list_evidence_ref: string; notes: string; filed_at: string; counts_for_kpi: boolean; decision?: IapDecision | null; decision_reason?: string | null; decided_at?: string | null; corrects?: number | null; corrected_by?: number | null; }
export interface IapReviewSessionRow extends IapSessionRow { iap: number; company: string; rm_name: string; }

// N7 (27 Oct 2026): informational KRA governance indicators of a month (never blocking).
export interface KraGovernance {
  status: string;
  pending_items: { kind: string; count: number; ids: number[]; message: string }[];
  source_changes: {
    checked: boolean; reason: string; calculated_at?: string | null;
    changes: { component_id: number; component: string; stored_actual: string | null; current_actual: string | null; stored_na_reason: string; current_na_reason: string }[]
  };
  post_finalize_changes: { kind: "COUNTED_NO_LONGER_VERIFIED" | "VERIFIED_AFTER_FINALIZATION"; transaction_id: number; status: string; external_ref: string; transaction_date: string }[];
  /** P1 (27 Oct 2026): interim R12 mode vs the VERIFIED_ONLY shadow (stored figures). */
  r12_shadow?: {
    component: string; mode: string; count: number; verified_only_count: number; difference: number; not_counted_under_verified_only: number[];
    /** P6: target date of the VERIFIED_ONLY review (informational; the mode never switches by itself). */
    review_due_on?: string | null
  } | null;
}

// P2 (27 Oct 2026): Admin -> Verification rules.
export type VerificationMode = "DEPARTMENT" | "ASSIGNED";
export interface VerificationVerifier { employee: number; name: string; department: string; }
export interface VerificationAssignment { id: number; employee: number; name: string; department: string | null; eligible: boolean; ineligible_reason: string | null; added_by: string | null; added_at: string; added_reason: string; }
export interface VerificationRule {
  category: string; label: string; protected_departments: { code: string; name: string }[]; mode: VerificationMode; version: number;
  updated_by: string | null; updated_at: string | null; last_reason: string; current_verifiers: VerificationVerifier[];
  assignments: VerificationAssignment[]; role_note: string;
}
export interface VerificationHistoryRow { id: number; occurred_at: string; actor: string | null; action: string; category: string; old: unknown; new: unknown; reason: string; }

// P3/P4 (27 Oct 2026): My Schedule - appointments and scheduled IAP sessions (own only).
export type MeetingModeCode = "IN_PERSON" | "VIDEO" | "TELEPHONIC";
export interface ScheduleEvent {
  kind: "APPOINTMENT" | "IAP"; id: number; title: string; starts_at: string; ends_at: string; status: string; mode: string; location: string;
  client: { id: number; code: string; name: string } | null; lead: { id: number; name: string } | null;
  iap: { id: number; company: string; filed_session: number | null } | null; version: number;
}
export interface Appointment {
  id: number; client: { id: number; code: string; name: string } | null; lead: { id: number; name: string } | null;
  starts_at: string; ends_at: string; purpose: string; mode: MeetingModeCode; location: string; notes: string;
  status: "SCHEDULED" | "COMPLETED" | "CANCELLED"; cancel_reason: string; created_at: string; version: number;
}
export interface AppointmentInput { client?: number | null; lead?: number | null; starts_at: string; ends_at: string; purpose: string; mode: MeetingModeCode; location?: string; notes?: string; }
export interface IapScheduled {
  id: number; iap: number; company: string; starts_at: string; ends_at: string; topic: string; venue: string; mode: MeetingModeCode;
  expected_attendees: number | null; notes: string; status: "SCHEDULED" | "CANCELLED" | "FILED"; cancel_reason: string;
  filed_session: number | null; created_at: string; version: number;
  /** Digital Marketing "Prepare IAP Pamphlet" task created when the session was scheduled. */
  dm_task?: { id: number; reference: string; status: string } | null;
  /** The attendance-sheet handover to Digital Marketing, with its R12 result. */
  handover?: IapHandover | null;
}
export interface IapHandover {
  id: number; submitted_at: string; original_filename: string; size_bytes: number; session: number;
  r12_counts: boolean; r12_reason: string; download_url: string;
  r12_snapshot: {
    available?: boolean; points?: string | number | null; actual?: string | number | null; weight?: string | number | null;
    month?: string; note?: string; reason?: string; status?: string
  };
}
export interface IapHandoverInput { version: number; held_on: string; attendee_count: number; file: File; notes?: string; confirm_distinct?: boolean; }
export interface IapScheduleInput { starts_at: string; ends_at: string; topic?: string; venue?: string; mode?: MeetingModeCode; expected_attendees?: number | null; notes?: string; }
export interface IapFileInput {
  version: number; held_on: string; attendee_count: number; attendance_evidence_ref: string; lead_list_evidence_ref: string; notes?: string;
  /** P6: the RM confirms this was a different session from those filed that day without a plan. */
  confirm_distinct?: boolean;
}

// N6 (27 Oct 2026): RM Daily Action Center cards (read-only).
export interface FirstCallRow { lead: number; name: string; assigned_at: string; due_at: string; state: "DUE" | "OVERDUE"; }
export interface AwaitingFirstCall { limit_seconds: number; counts: { total: number; due: number; overdue: number }; results: FirstCallRow[]; }
// WorkCounts (declared above for the operations monitor) has the same shape: reused.
export interface MyWork { date: string; responsibilities: WorkCounts; tasks: WorkCounts; }
export interface IapRow { id: number; rm: number; rm_name: string; company: string; iap_type: string; address: string; staff_strength: number | null; contact_name: string; contact_designation: string; contact_mobile: string; contact_email: string; current_step: string; first_contacted_on: string | null; next_followup_at: string | null; created_at: string; version: number; sessions: IapSessionRow[]; }
export interface IapInput { company: string; iap_type?: string; address?: string; staff_strength?: number | null; contact_name?: string; contact_designation?: string; contact_mobile?: string; contact_email?: string; first_contacted_on?: string | null; }
export interface IapSessionInput { held_on: string; attendee_count: number; attendance_evidence_ref: string; lead_list_evidence_ref: string; notes?: string; corrects?: number | null; }
export interface TransactionInput {
  client: number; product_category: string; transaction_date: string; amount: string; frequency?: string; external_ref: string; description?: string; commission_estimate?: string | null;
  /** One per opened form. Used only by the deferred-check intake. */
  idempotency_key?: string;
}
// --- deferred-check intake (users with Digital Marketing access submit for independent review) ---
/** The 202 answer to such a submission: the same for every one. */
export interface IntakeReceipt { id: string; message: string; }
export type IntakeState = "PENDING" | "ACCEPTED" | "NOT_ACCEPTED";
export interface MyIntakeRow { id: string; state: IntakeState; state_label: string; client: number; client_code: string; product_category_name: string; transaction_date: string; amount: string; external_ref: string; submitted_at: string; }
/** Reviewer-only (unrestricted verifiers). */
export interface ReviewIntakeRow { id: string; client: number; client_code: string; client_name: string; client_kyc_status: string; rm: number; rm_name: string; submitted_by_name: string; submitted_at: string; product_category: string; product_category_name: string; kpi_bucket: string; opportunity: number | null; transaction_date: string; amount: string; frequency: string; annualized_amount: string; external_ref: string; description: string; commission_estimate: string | null; status: IntakeState; decided_by_name: string | null; decided_at: string | null; evidence_ref: string; reviewer_note: string; refusal_code: "" | "REVIEWER_REFUSED" | "DUPLICATE_REFERENCE"; business_transaction: number | null; accept_blocked_reason: string | null; version: number; }
export interface IntakeDecisionInput { version: number; decision: "ACCEPT" | "REFUSE"; evidence_checked?: boolean; evidence_ref?: string; note?: string; }
export interface IntakeStaffingRow { category: string; label: string; eligible_reviewers: number; pending: number; }
export interface MetricRow { code: string; label: string; unit: string; actual: string | null; na_reason: string; detail: Record<string, unknown>; }
export interface RmSummary { employee: number; employee_name: string; year: number; month: number; period_state?: "FUTURE" | "CURRENT" | "CLOSED"; metrics: MetricRow[]; transactions: Record<TransactionStatus, number>; open_opportunities: number; note: string; kra?: KraPreview | null; }

// --- Live KRA preview (29 Oct 2026; part of GET /crm/dashboard/me/ and /crm/dashboard/rms/) ----
// Computed by the KRA engine on request; never the official score (that is the stored month).
export type KraPreviewLineStatus = "SCORED" | "NOT_APPLICABLE" | "TARGET_AWAITING_APPROVAL" | "TARGET_MISSING" | "PLAN_NOT_RESOLVED";
export interface KraPreviewTarget {
  state: "APPROVED" | "OVERRIDE" | "PLACEHOLDER" | "MISSING" | "REFERENCE_ONLY"; source: string | null; placeholder: boolean;
  value: string | null; effective: string | null; eligible_working_days: number | null;
}
export interface KraPreviewLine {
  kpi: string | null; metric_code: string; label: string; weight: string | null; unit: string | null; metric_unit: string | null;
  direction: "HIGHER" | "LOWER" | null; basis: "PER_MONTH" | "PER_WORKING_DAY" | null; target: KraPreviewTarget;
  actual: string | null; na_reason: string; pending_cases?: number | null;
  achievement_pct: string | null; score_pct: string | null; points: string | null; status: KraPreviewLineStatus; status_reason: string;
}
export interface KraPreview {
  official: false; note: string; cutoff: string; provisional: boolean;
  plan: {
    state: string; source: string | null; reason: string; configuration: string | null; version: number | null; version_status: string | null;
    effective_from: string | null; reference: { configuration: string; version: number; status: string; effective_from: string } | null
  } | null;
  lines: KraPreviewLine[];
  total: {
    state: "PREVIEW" | "SCORE_PENDING" | "NOT_AVAILABLE"; reason: string; points_before_deductions: string | null;
    applicable_max: string | null; scaled_before_deductions: string | null; band: string | null
  };
}

// --- RM daily KPI tracker (24 Oct 2026; GET /crm/dashboard/me/day/) ---------------------------
// Every figure, target and status comes from the backend (KRA plan / employee override, company
// calendar). Decimals travel as strings; the frontend never computes a target.
export type RmDayStatus =
  | "NOT_STARTED" | "IN_PROGRESS" | "ACHIEVED" | "BELOW_TARGET" | "WITHIN_TARGET" | "ABOVE_TARGET"
  | "NOT_APPLICABLE" | "TARGET_NOT_CONFIGURED" | "NOT_MEASURED_FOR_DAY" | "NOT_A_WORKING_DAY"
  | "NOT_EMPLOYED" | "MONTHLY_TARGET_ONLY" | "NO_ELIGIBLE_WORKING_DAYS";
export type RmTargetState = "CONFIGURED" | "NO_ACTIVE_PLAN" | "NOT_IN_PLAN" | "PLACEHOLDER" | "NO_TARGET_VALUE";
export interface RmDayMetric {
  code: string; label: string; unit: string; direction: "HIGHER" | "LOWER" | null;
  day: {
    measurable: boolean; reason: string; actual: string | null; na_reason: string; target: string | null;
    remaining: string | null; progress_pct: string | null; status: RmDayStatus
  };
  month_to_date: {
    actual: string | null; na_reason: string; target_to_date: string | null; monthly_target: string | null;
    remaining: string | null; progress_pct: string | null; pending: number | null; status: RmDayStatus
  };
  target: {
    state: RmTargetState; source: "PLAN" | "OVERRIDE" | null; override_id: number | null;
    basis: "PER_MONTH" | "PER_WORKING_DAY" | null; value: string | null; note: string
  };
}
export interface RmDayCountRow { outcome?: string; kind?: string; label: string; count: number; }
export interface RmDaySummary {
  date: string; today: string; timezone: string; period_state: "FUTURE" | "TODAY" | "PAST";
  is_working_day: boolean; employed_on_date: boolean; generated_at: string;
  month: { year: number; month: number; working_days: number; eligible_working_days: number; eligible_working_days_to_date: number };
  plan: { state: "ACTIVE" | "NO_PLAN" | "AMBIGUOUS_ROLE" | "NOT_KRA"; name: string | null; version: number | null; reason: string };
  metrics: RmDayMetric[];
  activity: {
    lead_calls: { total: number; distinct_leads: number; connected: number; by_outcome: RmDayCountRow[] };
    client_activities: { total: number; calls: number; meetings_logged: number; qualifying_meetings: number; by_kind: RmDayCountRow[] };
    transactions: Record<TransactionStatus, number>;
  } | null;
  follow_ups: {
    open_at_start: { due_on_day: number; overdue: number };
    action_recorded_on_day: { due_on_day: number; overdue: number };
    completion_tracked: boolean;
    queue: { overdue: number; today: number; upcoming: number } | null;
  } | null;
}

// --- Incentives -----------------------------------------------------------------------------
export type StatementStatus = "CALCULATED" | "ON_HOLD" | "APPROVED" | "PAID";
export interface IncentiveStatement { id: number; employee: number; employee_name: string; year: number; month: number; plan: number; plan_code: string; plan_version: number; status: StatementStatus; kra_score: string | null; eligible: boolean; ineligible_reason: string; total_amount: string; lines: Record<string, unknown>[]; calculated_at: string; approved_at: string | null; hold_reason: string; version: number; payment: { id: number; amount: string; paid_on: string; payment_ref: string; recorded_at: string } | null; }
export interface IncentivePlan { id: number; code: string; version: number; name: string; status: "DRAFT" | "ACTIVE" | "RETIRED"; effective_from: string; effective_to: string | null; min_kra_score: string | null; requires_finalized_kra: boolean; activation_bonus: string; has_placeholder_values: boolean; notes: string; slabs: { id: number; kpi_bucket: string; basis: string; min_amount: string; max_amount: string | null; rate_pct: string }[]; minimums: { id: number; kpi_bucket: string; measure: string; threshold: string }[]; activation_problems: string[]; }

// --- Insurance Prospects ----------------------------------------------------

export type ProspectStatus =
  | "NEW"
  | "CONTACTED"
  | "INTERESTED"
  | "QUOTED"
  | "CONVERTED"
  | "NOT_INTERESTED"
  | "ON_HOLD";

export const PROSPECT_STATUSES: { code: ProspectStatus; label: string }[] = [
  { code: "NEW", label: "New" },
  { code: "CONTACTED", label: "Contacted" },
  { code: "INTERESTED", label: "Interested" },
  { code: "QUOTED", label: "Quoted" },
  { code: "CONVERTED", label: "Converted" },
  { code: "NOT_INTERESTED", label: "Not Interested" },
  { code: "ON_HOLD", label: "On Hold" },
];

export interface InsuranceOption {
  id: number;
  code: string;
  label: string;
  requires_details: boolean;
}

export interface InsuranceEmployee {
  id: number;
  full_name: string;
  is_active: boolean;
}

export interface InsuranceOptions {
  insurance_types: InsuranceOption[];
  source_categories: InsuranceOption[];
  statuses: { code: ProspectStatus; label: string }[];
}

export interface ProspectFilters {
  q?: string;
  status?: ProspectStatus;
  insurance_type?: number;
  responsible?: string;
  page?: number;
  page_size?: number;
}

export interface ProspectRow {
  id: number;
  serial: string;
  name: string;
  insurance_type: InsuranceOption;
  insurance_type_details: string;
  source_category: InsuranceOption;
  estimated_premium: string | null;
  status: ProspectStatus;
  status_label: string;
  responsible_employee: InsuranceEmployee | null;
  /** The original source employee (permanent). Null on legacy prospects. */
  source_employee?: InsuranceEmployee | null;
  /** True only after a VERIFIED conversion (policy issued); a status label alone is not one. */
  is_converted?: boolean;
  conversion?: ProspectConversion | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface ProspectConversion {
  id: number;
  client: { id: number; name: string };
  policy: { id: number; policy_number: string };
  source_employee: InsuranceEmployee | null;
  processing_employee: InsuranceEmployee | null;
  converted_by_name: string | null;
  converted_at: string;
  policy_issued_on: string;
  first_year_premium: string;
  evidence_ref: string;
}

export interface ProspectDetail extends ProspectRow {
  source_details: string;
  estimated_premium_input: string | null;
  initial_remarks: string;
  created_by_name: string | null;
  updated_by_name: string | null;
}

export interface ProspectInput {
  name: string;
  insurance_type: number;
  insurance_type_details?: string;
  source_category: number;
  source_details?: string;
  estimated_premium?: string | null;
  initial_remarks?: string;
  status?: ProspectStatus;
  responsible_employee?: number | null;
  confirm_duplicate?: boolean;
}

export interface ProspectUpdateInput extends Partial<ProspectInput> {
  version: number;
}

export interface ProspectEvent {
  id: number;
  kind: string;
  kind_label: string;
  old_status: ProspectStatus | null;
  new_status: ProspectStatus | null;
  changes: Record<string, unknown>;
  actor_name: string | null;
  created_at: string;
}

export type InsuranceContactMode =
  | "CALL" | "MEETING" | "EMAIL" | "WHATSAPP" | "OTHER";

export type InsuranceContactOutcome =
  | "CONNECTED" | "NO_ANSWER" | "INTERESTED"
  | "CALLBACK_REQUIRED" | "NOT_INTERESTED" | "OTHER";

export interface InsuranceContact {
  id: number;
  contacted_at: string;
  mode: InsuranceContactMode;
  mode_label: string;
  outcome: InsuranceContactOutcome;
  outcome_label: string;
  notes: string;
  next_followup_at: string | null;
  logged_by_name: string | null;
  created_at: string;
}

export interface InsuranceContactInput {
  contacted_at: string;
  mode: InsuranceContactMode;
  outcome: InsuranceContactOutcome;
  notes: string;
  next_followup_at?: string | null;
}

export interface DuplicateProspect {
  id: number;
  serial: string;
  name: string;
}


export type InsuranceFollowUpStatus =
  | "PENDING"
  | "COMPLETED"
  | "CANCELLED";

export interface InsuranceFollowUp {
  id: number;
  prospect: number;
  prospect_serial: string;
  prospect_name: string;
  scheduled_at: string;
  assigned_employee: number | null;
  assigned_employee_name: string | null;
  status: InsuranceFollowUpStatus;
  status_label: string;
  is_overdue: boolean;
  created_by: number | null;
  created_at: string;
  completed_contact: number | null;
  completed_by: number | null;
  completed_at: string | null;
  cancelled_by: number | null;
  cancelled_at: string | null;
}

export interface InsuranceFollowUpCompleteInput {
  contacted_at: string;
  mode: InsuranceContactMode;
  outcome: InsuranceContactOutcome;
  notes: string;
  next_followup_at?: string | null;
}

// --- Daily KRA progress (Nov 2026; backend apps/performance/daily_progress.py) ---
// Every number arrives as a decimal STRING already rounded by the backend; React only formats text.
export type DailyPlanState = "ACTIVE" | "NO_PLAN" | "AMBIGUOUS_ROLE" | "NOT_KRA";
export type DailyDayKind = "WORKING_DAY" | "HALF_DAY_LEAVE" | "FULL_DAY_LEAVE" | "NON_WORKING_DAY" | "NOT_EMPLOYED";
export type DailyKpiStatus = "OK" | "NO_ELIGIBLE_UNITS" | "TARGET_NOT_CONFIGURED" | "ACTUAL_NOT_AVAILABLE";
export type DailyUnsupportedReason =
  | "MONTH_ONLY_MEASURE" | "NOT_ADDITIVE_RATIO_OR_PERCENT" | "LOWER_IS_BETTER" | "TASK_CREDIT_KPI"
  | "MIS_ENTERED_ACTUAL" | "HR_ENTERED_SCORE" | "NO_SYSTEM_METRIC" | "UNKNOWN_METRIC";

export interface DailyAccess { self: boolean; employee_id: number | null; team: boolean; }
export interface DailyPlan { state: DailyPlanState; name: string | null; version: number | null; reason: string; version_id?: number; }
export interface DailyLeaveFact { source: string; id?: number; start?: string; end?: string; date?: string; slot?: string; reduction?: string; days?: string;[key: string]: unknown; }
export interface DailyCalendar {
  calendar_code: string; is_working_day: boolean; day_kind: DailyDayKind; calendar_class: string;
  weight: string; total_eligible_units: string; cumulative_units: string; leave_on_date: DailyLeaveFact[];
}
export interface DailyTarget {
  state: string; source: string | null; override_id: number | null; basis: string | null;
  value: string | null; monthly_target: string | null; note: string;
}
export interface DailyRemark { id: number; text: string; version: number; updated_at: string; }
export interface DailyDayFigures { target: string | null; actual: string | null; achievement_pct: string | null; variance: string | null; na_reason: string | null; }
export interface DailyMtdFigures { expected: string | null; actual: string | null; achievement_pct: string | null; variance: string | null; na_reason: string | null; }
interface DailyLineHeader { kpi_id: number; kpi_code: string; kpi_name: string; metric_code: string; remark: DailyRemark | null; can_remark: boolean; }
export interface DailyKpiLine extends DailyLineHeader {
  support: "SUPPORTED"; unit: string; direction: string; target: DailyTarget; status: DailyKpiStatus;
  total_eligible_units?: string | null; weight?: string | null; cumulative_units?: string | null; daily_unit_target?: string | null;
  daily?: DailyDayFigures; month_to_date?: DailyMtdFigures;
}
export interface DailyUnsupportedLine extends DailyLineHeader {
  support: "UNSUPPORTED"; reason_code: DailyUnsupportedReason | string; reason: string; target: DailyTarget | null;
}

export interface DailyTaskCreditComponent {
  component_id: number;
  label: string;
  contribution_share: string;
  normalized_share: string | null;
  task_count: number;
  applicable_count: number;
  on_time_count: number;
  late_count: number;
  overdue_count: number;
  excluded_count: number;
  earned_credit: string | null;
  achievement_pct: string | null;
}

export interface DailyTaskCreditFigures {
  achievement_pct: string | null;
  score_pct: string | null;
  components: DailyTaskCreditComponent[];
}

export interface DailyTaskKpiLine extends DailyLineHeader {
  support: "TASK_CREDITS";
  status: "CALCULATED" | "NO_APPLICABLE_TASKS" | string;
  daily: DailyTaskCreditFigures;
  month_to_date: DailyTaskCreditFigures;
}

export interface DailyTaskCreditEvidence {
  component_id: number;
  task_id: number | null;
  occurrence_id: number | null;
  business_date: string;
  reference: string | null;
  outcome: string;
  na_reason: string | null;
  credit: string | null;
  deadline_at: string | null;
  completed_at: string | null;
}

export interface DailyClosedTaskKpi {
  kpi_id: number;
  kpi_code: string;
  kpi_name: string;
  metric_code: string;
  support: "TASK_CREDITS";
  status: string;
  daily: DailyTaskCreditFigures;
  month_to_date: DailyTaskCreditFigures;
  evidence: {
    daily: DailyTaskCreditEvidence[];
    month_to_date: DailyTaskCreditEvidence[];
  };
}
export interface DailyClosedKpi {
  kpi_code: string; status: DailyKpiStatus; monthly_target?: string | null; total_eligible_units?: string | null;
  weight?: string | null; cumulative_units?: string | null; daily_unit_target?: string | null;
  daily?: DailyDayFigures; month_to_date?: DailyMtdFigures;
}
export interface DailyDifference { kpi: string | null; field: string; date?: string; closed: unknown; now: unknown; }
export interface DailyClosedSnapshot {
  revision: number; captured_at: string; digest: string; formula_version: string; differs: boolean;
  differences: DailyDifference[]; correction_reason: string;
  results: {
    kpis: DailyClosedKpi[];
    task_kpis?: DailyClosedTaskKpi[];
    unsupported: { kpi_code: string; reason_code: string; reason: string }[];
  };
}
export interface DailySnapshotRevision {
  revision: number; captured_at: string; correction_reason: string; supersedes_revision: number | null;
  digest: string; formula_version: string; is_latest: boolean;
}
export interface DailyRemarkVersion {
  kpi_id: number; version: number; remark: string; previous_remark: string | null; saved_at: string;
}
export interface DailyProgressView {
  date: string; is_today: boolean; formula_version: string;
  employee: { id: number; full_name: string; department: string };
  plan: DailyPlan; calendar: DailyCalendar | null;
  kpis: DailyKpiLine[];
  task_kpis?: DailyTaskKpiLine[];
  unsupported_kpis: DailyUnsupportedLine[];
  generated_at: string; month_locked: boolean; closed_snapshot: DailyClosedSnapshot | null;
  snapshot_history: DailySnapshotRevision[]; remark_history: DailyRemarkVersion[];
}
export interface DailySelfTaskFigures {
  achievement_pct: string | null;
  task_count: number;
  on_time_count: number;
  late_count: number;
  overdue_count: number;
}
export interface DailySelfTaskKpi {
  kpi_code: string;
  kpi_name: string;
  daily: DailySelfTaskFigures;
  month_to_date: DailySelfTaskFigures;
}
export interface DailySelfSummary {
  date: string;
  tasks: {
    completed_on_day: number;
    completed_month_to_date: number;
    overdue_now: number;
    open_now: number;
  };
  task_credit_status: "AVAILABLE" | "NO_ACTIVE_PLAN" | "NO_TASK_CREDIT_KPIS" | "UNAVAILABLE";
  task_kpis: DailySelfTaskKpi[];
}
export interface DailyTeamKpi {
  kpi_code: string; status: DailyKpiStatus; daily_target: string | null; daily_actual: string | null;
  month_to_date_expected: string | null; month_to_date_actual: string | null; month_to_date_achievement_pct: string | null;
}
export interface DailyTeamTaskKpi {
  kpi_code: string;
  status: string;
  daily_achievement_pct: string | null;
  daily_task_count: number;
  daily_on_time_count: number;
  daily_late_count: number;
  daily_overdue_count: number;
  month_to_date_achievement_pct: string | null;
  month_to_date_task_count: number;
  month_to_date_on_time_count: number;
  month_to_date_late_count: number;
  month_to_date_overdue_count: number;
}
export interface DailyTeamRow {
  employee_id: number; full_name: string; department: string; plan_state: DailyPlanState;
  unsupported_kpis: number;
  kpis: DailyTeamKpi[];
  task_kpis?: DailyTeamTaskKpi[];
}
export interface DailyTeamView { date: string; formula_version: string; employees: DailyTeamRow[]; }
export interface DailyRemarkInput { date: string; kpi: number; remark: string; version?: number | null; }
export interface DailyRemarkSaved { id: number; business_date: string; kpi: number; remark: string; version: number; updated_at: string; }

// RM pipeline (Dec 2026): one parent per lead / client, product proposals under it.
export type PipelineProduct = "SIP" | "LUMPSUM" | "INSURANCE" | "LOAN";
export type PipelineBucket = "overdue" | "today" | "upcoming" | "other";
export type PipelineLifecycle = "ACTIVE" | "NOT_INTERESTED_PENDING" | "NOT_INTERESTED" | "CONVERTED" | "WON" | "LOST";
export type PipelineOutcome = "CONVERT" | "NOT_INTERESTED" | "WON" | "LOST";
export interface PipelineRow { id: number; kind: "DM_LEAD" | "CLIENT"; lifecycle: PipelineLifecycle; allowed_outcomes: PipelineOutcome[]; name: string; lead_id: number | null; client_id: number | null; product: string; status: string; products: PipelineProduct[]; followup_at: string | null; followup_source: string; bucket: PipelineBucket; overdue_seconds: number; last_activity_at: string | null; rm_id: number; opened_at: string; potential_value: string | null; }
export interface PipelinePendingRow { id: number; kind: "DM_LEAD"; lifecycle: "NOT_INTERESTED_PENDING"; name: string; lead_id: number; requested_at: string | null; reason: string; }
export interface PipelineGoal { at: string; note: string; goal_name?: string; purpose?: string; target_amount?: string | null; target_date?: string | null; horizon_years?: string | null; preferences?: string; }
export interface PipelineList { as_of: string; counts: Record<PipelineBucket, number> & { lead_pipeline?: number; client_opportunities?: number; pending_closure?: number }; items: PipelineRow[]; pending_closure: PipelinePendingRow[]; }
export interface PipelineProposal { id: number; product: PipelineProduct; expected_amount: string | null; notes: string; proposed_at: string; response: "PENDING" | "INTERESTED" | "CALLBACK" | "NOT_INTERESTED"; responded_at: string | null; interest_level: string; objection: string; next_followup_at: string | null; request_id: number | null; request_status: string; version: number; }
/** 19 Dec 2026: one planned / held / not-held meeting of a pipeline item (history = the whole list). */
export interface PipelineMeeting { id: number; starts_at: string; ends_at: string; purpose: string; mode: string; location: string; status: "SCHEDULED" | "COMPLETED" | "CANCELLED" | "NOT_HELD"; reason: string; rescheduled_from: number | null; version: number; }
export interface PipelineKpiBlock { metric_code: string; kpi: string | null; label: string | null; weight: string | number | null; unit: string | null; target: string | number | null; actual: string | number | null; achievement_pct: string | number | null; score_pct: string | number | null; points: string | number | null; status: string | null; status_reason: string; }
export interface PipelineScoreItem { id: number; at?: string; starts_at?: string; status?: string; score_status?: string; reason: string; metric?: string; product?: string; response?: string; }
export interface PipelineScoring {
  official: false; note: string; month: string; plan_resolved: boolean; plan: { reason?: string; name?: string } | null;
  calls: { kpi: PipelineKpiBlock | null; items: PipelineScoreItem[] };
  meetings: { kpi: PipelineKpiBlock | null; items: PipelineScoreItem[] };
  proposals: { kpi: null; configured: boolean; reason: string; items: PipelineScoreItem[] };
}
export interface PipelineDetail { meetings?: PipelineMeeting[]; id: number; stage: string; lifecycle: PipelineLifecycle; kind: "DM_LEAD" | "CLIENT"; allowed_outcomes: PipelineOutcome[]; origin: string; lead_id: number | null; client_id: number | null; name: string; interested_at: string | null; version: number; followup_at: string | null; bucket: PipelineBucket; last_activity_at: string | null; goal_planning: PipelineGoal[]; proposals: PipelineProposal[]; calls: { source: string; id: number; at: string; logged_at: string; outcome: string; next_followup_at: string | null }[]; events: { kind: string; at: string; note: string }[]; }
export interface BusinessEventView { date: string; product: string; amount: string; basis: string; route: string; reference: string; }
export interface ProductTotal { product: string; basis: string; events: number; amount: string; }
export interface SourceJourney { lead: number; ref: string; stage: string; source: string | null; campaign: string; dm_employee: string; current_rm: string | null; client_relationship_id: string | null; first_verified_business: (BusinessEventView & { lead_id: number; client_relationship_id: string | null }) | null; verified_business: { events: number; reversed_events: number; by_product: ProductTotal[]; subsequent: BusinessEventView[] }; steps: { step: string; at: string | null; by: string | null; detail: Record<string, unknown> }[]; note: string; }
export interface SourceAnalyticsRow { key: string; leads: number; assigned: number; contacted: number; interested: number; product_proposals: number; converted: number; first_verified_business: number; reversed_events: number; first_business_date_earliest: string | null; first_business_date_latest: string | null; avg_days_lead_to_first_business: number | null; first_business_by_product: ProductTotal[]; all_verified_by_product: ProductTotal[]; }
export interface SourceAnalytics { dimension: string; total_leads: number; total_rows: number; page: number; page_size: number; filters: { start: string | null; end: string | null; source: string | null; rm: number | null }; note: string; rows: SourceAnalyticsRow[]; }
export interface CalendarDayStatus { date: string; weekday: number; working: boolean; status: "WORKING" | "WEEKLY_OFF" | "HOLIDAY" | "SPECIAL_WORKING_DAY"; base_working: boolean; entry_id: number | null; name: string; kind: CalendarDayKind | null; saturday_occurrence: number | null; }
export interface CalendarMonth { year: number; month: number; saturdays_in_month: number; saturday_rule: string; counts: { working: number; holidays: number; special_working_days: number; weekly_off: number }; days: CalendarDayStatus[]; upcoming: { id: number; date: string; name: string; kind: CalendarDayKind }[]; }
export interface CalendarChange { id: number; date: string; kind: "HOLIDAY" | "SPECIAL_WORKING_DAY"; name: string; rescheduled: { moved: number; suppressed: number; kept: number } | null; }

/** Dec 2026: the RM IAP attendance-sheet handover as the Digital Marketing user sees it on the pamphlet task. */
export interface IapTaskHandover { company: string; rm_name: string; held_on: string; attendee_count: number; submitted_at: string; original_filename: string; size_bytes: number; download_url: string; }
