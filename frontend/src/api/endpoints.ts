import { api, apiUpload } from "./apiClient";
import type { CalendarChange, CalendarMonth, PipelineDetail, PipelineList, PipelineMeeting, PipelineScoring, PipelineProduct, PipelineProposal, SourceAnalytics, SourceJourney } from "./types";
import type { DailyAccess, DailyProgressView, DailyRemarkInput, DailyRemarkSaved, DailySelfSummary, DailyTeamView } from "./types";
import type { LoginHistoryEntry } from "./types";
import type { ActivityContextRow, PortfolioChangeRow, ReviewHistoryRow, FlowParams, FlowReport, ReviewScheduleRow, ReviewScheduleState, AppNotification, AssigneeOption, AuditEntry, CommandCenterEmployeeDetail, CommandCenterFilters, CommandCenterHealth, CommandCenterSummary, SlaAttention, DailyActivityList, EmployeeAssignedTasks, EmployeeDailyActivities, OperationsSummary, OwnerAssignmentResult, ResponsibilitySetupResult, TeamOperationsSummary, CalendarDayKind, CompanyCalendar, DailyLogin, Department, DepartmentInput, Employee, EmployeeInput, EmployeeUpdateInput, Me, OverdueCase, OverdueCaseFilters, OverdueDecisionInput, OverdueReasonInput, OverdueReviewInput, Paginated, OwnResponsibility, RecurringSchedule, Responsibility, ResponsibilityInput, ResponsibilityOwner, ResponsibilitySetupInput, Role, ScheduleCreateInput, ScheduleOccurrence, Task, TaskAttachment, TaskComment, TaskCategory, TaskCreateInput, TaskDetail, TaskSla, TaskTemplate, TaskView, SlaPreviewInput, User, UserCreateInput, UserUpdateInput,AssignableLeadRm,
CallLogInput,
CallVoidInput,
ClosureDecisionInput,
ClosureQueueItem,
ClosureRmView,
FollowupQueue,
LeadCallHistory,
LeadCreateInput,
LeadDetail,
LeadFilters,
LeadRow,
LeadSourceInfo,
LeadUpdateInput,
MyLead,
ActivityInput, ClientChoice, ClientDetail, ClientEventRow, ClientRow, ClosureRequestInput,
CompletionReview, ClientIntakeInput, ClientIntakeResult, ConvertInput, ConvertPrefill, ConvertResult, CrmOptions, IncentivePlan,
IncentiveStatement, LeadImportResult, PortfolioReview, PortfolioReviewDetail, PortfolioRow, ProposalLineInput,
RmActivityRow, RmDaySummary, RmSummary, TransactionInput, TransactionRow, IntakeDecisionInput, IntakeReceipt, IntakeStaffingRow, MyIntakeRow, ReviewIntakeRow, EligibleActualEmployee, EligibleActualComponents, KpiActualEntryRow, ReviewNote, ReviewNoteInput, ActivityKind, ProductCategory, AwaitingFirstCall, MyWork, Appointment, AppointmentInput, IapFileInput, IapHandoverInput, IapTaskHandover, IapScheduleInput, IapScheduled, ScheduleEvent, VerificationHistoryRow, VerificationMode, VerificationRule, VerificationVerifier, IapDecision, IapInput, IapReviewSessionRow, IapRow, IapSessionInput, IapSessionRow, OpportunityInput, OpportunityRow,
InsuranceContact,
InsuranceContactInput,
InsuranceEmployee,
InsuranceOptions,
InsuranceFollowUp,
InsuranceFollowUpCompleteInput,
ProspectDetail,
ProspectEvent,
ProspectFilters,
ProspectInput,
ProspectRow,
ProspectUpdateInput,
} from "./types";

export const authApi = {
  me: () => api<Me>("/auth/me/"),
  login: (email: string, password: string) => api<Me>("/auth/login/", { method: "POST", body: { email, password } }),
  logout: () => api<void>("/auth/logout/", { method: "POST" }),
  changePassword: (current_password: string, new_password: string) => api<void>("/auth/password-change/", { method: "POST", body: { current_password, new_password } }),
};
// --- Insurance Prospects ---
export const insuranceApi = {
  options: () =>
    api<InsuranceOptions>("/insurance/options/"),

  responsibleOptions: () =>
    api<InsuranceEmployee[]>("/insurance/responsible-options/"),

  list: (filters: ProspectFilters = {}) =>
    api<Paginated<ProspectRow>>("/insurance/prospects/", {
      query: { ...filters },
    }),

  get: (id: number) =>
    api<ProspectDetail>(`/insurance/prospects/${id}/`),

  create: (input: ProspectInput) =>
    api<ProspectDetail>("/insurance/prospects/", {
      method: "POST",
      body: input,
    }),

  update: (id: number, input: ProspectUpdateInput) =>
    api<ProspectDetail>(`/insurance/prospects/${id}/`, {
      method: "PATCH",
      body: input,
    }),

  history: (id: number) =>
    api<ProspectEvent[]>(`/insurance/prospects/${id}/history/`),

  contacts: (id: number) =>
    api<InsuranceContact[]>(`/insurance/prospects/${id}/contacts/`),

  addContact: (id: number, input: InsuranceContactInput) =>
    api<InsuranceContact>(`/insurance/prospects/${id}/contacts/`, {
      method: "POST",
      body: input,
    }),

  followUps: (queue: string, page = 1, page_size = 50) =>
    api<Paginated<InsuranceFollowUp>>("/insurance/follow-ups/", {
      query: { queue, page, page_size },
    }),

  completeFollowUp: (id: number, input: InsuranceFollowUpCompleteInput) =>
    api<InsuranceFollowUp>(`/insurance/follow-ups/${id}/complete/`, {
      method: "POST",
      body: input,
    }),

  cancelFollowUp: (id: number) =>
    api<InsuranceFollowUp>(`/insurance/follow-ups/${id}/cancel/`, {
      method: "POST",
    }),
};

export interface UserListParams { page?: number; search?: string; role?: string; is_active?: string; department?: string; }
// P3/P4 (27 Oct 2026): My Schedule (RM only, own bookings only).
export const scheduleApi = {
  feed: (from: string, to: string) => api<ScheduleEvent[]>("/my-schedule/", { query: { from, to } }),
  book: (input: AppointmentInput) => api<Appointment>("/crm/appointments/", { method: "POST", body: input }),
  appointment: (id: number) => api<Appointment>(`/crm/appointments/${id}/`),
  reschedule: (id: number, version: number, starts_at: string, ends_at: string) =>
    api<Appointment>(`/crm/appointments/${id}/reschedule/`, { method: "POST", body: { version, starts_at, ends_at } }),
  cancel: (id: number, version: number, reason: string) =>
    api<Appointment>(`/crm/appointments/${id}/cancel/`, { method: "POST", body: { version, reason } }),
  complete: (id: number, version: number) => api<Appointment>(`/crm/appointments/${id}/complete/`, { method: "POST", body: { version } }),
  taskHandover: (taskId: number) => api<IapTaskHandover>(`/crm/iap-tasks/${taskId}/handover/`),
  iapScheduled: (status?: string) => api<IapScheduled[]>("/crm/iap-schedule/", { query: status ? { status } : {} }),
  scheduleIap: (iapId: number, input: IapScheduleInput) => api<IapScheduled>(`/crm/iaps/${iapId}/schedule/`, { method: "POST", body: input }),
  rescheduleIap: (id: number, version: number, starts_at: string, ends_at: string) =>
    api<IapScheduled>(`/crm/iap-schedule/${id}/reschedule/`, { method: "POST", body: { version, starts_at, ends_at } }),
  cancelIap: (id: number, version: number, reason: string) =>
    api<IapScheduled>(`/crm/iap-schedule/${id}/cancel/`, { method: "POST", body: { version, reason } }),
  fileIap: (id: number, input: IapFileInput) => api<IapScheduled>(`/crm/iap-schedule/${id}/file/`, { method: "POST", body: input }),
  submitHandover: (id: number, input: IapHandoverInput) => {
    const form = new FormData();
    form.append("version", String(input.version)); form.append("held_on", input.held_on);
    form.append("attendee_count", String(input.attendee_count)); form.append("file", input.file);
    if (input.notes) form.append("notes", input.notes);
    if (input.confirm_distinct) form.append("confirm_distinct", "true");
    return apiUpload<IapScheduled>(`/crm/iap-schedule/${id}/handover/`, form);
  },
  linkIap: (id: number, version: number, session: number) => api<IapScheduled>(`/crm/iap-schedule/${id}/link/`, { method: "POST", body: { version, session } }),
};

// P2 (27 Oct 2026): Admin -> Verification rules (verification.manage_verification_rules).
export const verificationApi = {
  rules: () => api<VerificationRule[]>("/verification-rules/"),
  setMode: (category: string, mode: VerificationMode, version: number, reason: string) =>
    api<VerificationRule>(`/verification-rules/${category}/`, { method: "PATCH", body: { mode, version, reason } }),
  candidates: (category: string) => api<VerificationVerifier[]>(`/verification-rules/${category}/candidates/`),
  addAssignment: (category: string, employee: number, reason: string) =>
    api<VerificationRule>(`/verification-rules/${category}/assignments/`, { method: "POST", body: { employee, reason } }),
  removeAssignment: (id: number, reason: string) =>
    api<VerificationRule>(`/verification-rules/assignments/${id}/remove/`, { method: "POST", body: { reason } }),
  history: () => api<VerificationHistoryRow[]>("/verification-rules/history/"),
};

// N6 (27 Oct 2026): RM Daily Action Center (backend answers 404 while its flag is off).
export const actionCenterApi = {
  awaitingFirstCall: () => api<AwaitingFirstCall>("/action-center/awaiting-first-call/"),
  myWork: () => api<MyWork>("/action-center/my-work/"),
};

export const usersApi = {
  list: (params: UserListParams) => api<Paginated<User>>("/users/", { query: { ...params } }),
  create: (input: UserCreateInput) => api<User>("/users/", { method: "POST", body: input }),
  update: (id: number, input: UserUpdateInput) => api<User>(`/users/${id}/`, { method: "PATCH", body: input }),
  setPassword: (id: number, password: string) => api<void>(`/users/${id}/set-password/`, { method: "POST", body: { password } }),
};
export const rolesApi = { list: () => api<Role[]>("/roles/") };

export interface AuditParams { page?: number; action?: string; entity_type?: string; entity_id?: string; from?: string; to?: string; }
export interface LoginHistoryParams { page?: number; outcome?: string; email?: string; from?: string; to?: string; }
export const loginHistoryApi = { list: (params: LoginHistoryParams) => api<Paginated<LoginHistoryEntry>>("/login-history/", { query: { ...params } }) };
export const auditApi = { list: (params: AuditParams) => api<Paginated<AuditEntry>>("/audit-log/", { query: { ...params } }) };

export interface EmployeeListParams { page?: number; page_size?: number; search?: string; department?: number | string; is_active?: boolean | string; has_login?: boolean | string; }
export interface LoginListParams { page?: number; from?: string; to?: string; }

export const departmentsApi = {
  list: () => api<Department[]>("/departments/"),
  create: (input: DepartmentInput) => api<Department>("/departments/", { method: "POST", body: input }),
  update: (id: number, input: Partial<DepartmentInput>) => api<Department>(`/departments/${id}/`, { method: "PATCH", body: input }),
};

export const employeesApi = {
  list: (params: EmployeeListParams) => api<Paginated<Employee>>("/employees/", { query: { ...params } }),
  /** The signed-in user's own employee record (404 "no_employee_record" when there is none). */
  me: () => api<Employee>("/employees/me/"),
  create: (input: EmployeeInput) => api<Employee>("/employees/", { method: "POST", body: input }),
  update: (id: number, input: EmployeeUpdateInput) => api<Employee>(`/employees/${id}/`, { method: "PATCH", body: input }),
  linkLogin: (id: number, version: number, user: number) => api<Employee>(`/employees/${id}/link-login/`, { method: "POST", body: { version, user } }),
  unlinkLogin: (id: number, version: number) => api<Employee>(`/employees/${id}/unlink-login/`, { method: "POST", body: { version } }),
  logins: (id: number, params: LoginListParams = {}) => api<Paginated<DailyLogin>>(`/employees/${id}/logins/`, { query: { ...params } }),
};

export interface TaskListParams {
  page?: number; view?: TaskView; status?: string; priority?: string; assignee?: number | string;
  department?: number | string; search?: string; from?: string; to?: string;
  /** Phase 5: "scheduled" (generated from a responsibility) or "manual". */
  source?: "scheduled" | "manual" | "";
}
type ActionBody = { version: number } & Record<string, unknown>;

export const tasksApi = {
  list: (params: TaskListParams) => api<Paginated<Task>>("/tasks/", { query: { ...params } }),
  get: (id: number) => api<TaskDetail>(`/tasks/${id}/`),
  create: (input: TaskCreateInput) => api<TaskDetail>("/tasks/", { method: "POST", body: input }),
  update: (id: number, body: ActionBody) => api<TaskDetail>(`/tasks/${id}/`, { method: "PATCH", body }),
  action: (id: number, name: string, body: ActionBody) =>
    api<TaskDetail>(`/tasks/${id}/${name}/`, { method: "POST", body }),
  assignees: () => api<AssigneeOption[]>("/tasks/assignees/"),
  templates: () => api<TaskTemplate[]>("/task-templates/"),
  /** Phase 5.1: my generated daily activities (reading never creates any). */
  dailyActivities: (date?: string) => api<DailyActivityList>("/tasks/daily-activities/", { query: { date } }),
  categories: () => api<TaskCategory[]>("/task-categories/"),
  /** Physical delete (HR / Admin). The current version guards against deleting a newer task. */
  remove: (id: number, version: number) =>
    api<void>(`/tasks/${id}/`, { method: "DELETE", query: { version } }),
  slaPreview: (input: SlaPreviewInput) =>
    api<TaskSla>("/tasks/sla-preview/", { method: "POST", body: input }),
  comments: (id: number) => api<TaskComment[]>(`/tasks/${id}/comments/`),
  addComment: (id: number, body: string) =>
    api<TaskComment>(`/tasks/${id}/comments/`, { method: "POST", body: { body } }),
  attachments: (id: number) => api<TaskAttachment[]>(`/tasks/${id}/attachments/`),
  upload: (id: number, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiUpload<TaskAttachment>(`/tasks/${id}/attachments/`, form);
  },
  downloadUrl: (id: number, attachmentId: number) =>
    `/api/v1/tasks/${id}/attachments/${attachmentId}/download/`,
  /** Inline image view (PNG/JPG only): a separate, narrower door than the download. */
  previewUrl: (id: number, attachmentId: number) =>
    `/api/v1/tasks/${id}/attachments/${attachmentId}/preview/`,
  /** Uploader only (the server enforces it); removes just this file. */
  deleteAttachment: (id: number, attachmentId: number) =>
    api<void>(`/tasks/${id}/attachments/${attachmentId}/`, { method: "DELETE" }),
  /** D-32: the assignee asks for a completion they forgot to record (manager decides). */
  requestCompletionReview: (id: number, body: ActionBody) =>
    api<TaskDetail>(`/tasks/${id}/completion-review/`, { method: "POST", body }),
};

export const completionReviewsApi = {
  queue: () => api<CompletionReview[]>("/completion-reviews/"),
  decide: (id: number, decision: "APPROVED" | "REJECTED", note: string) =>
    api<CompletionReview>(`/completion-reviews/${id}/decide/`, { method: "POST", body: { decision, note } }),
};

export const notificationsApi = {
  list: (params: { page?: number; unread?: boolean } = {}) =>
    api<Paginated<AppNotification>>("/notifications/", { query: { ...params } }),
  unreadCount: () => api<{ unread: number }>("/notifications/unread-count/"),
  markRead: (id: number) => api<AppNotification>(`/notifications/${id}/read/`, { method: "POST" }),
  markAllRead: () => api<{ marked: number }>("/notifications/read-all/", { method: "POST" }),
};

// --- Phase 5 ---
export const responsibilitiesApi = {
  /** `search` filters by name or code in the database over the whole allowed set (never one page). */
  list: (params: { search?: string; department?: number | string; is_active?: boolean; owner?: number | string; include_deleted?: boolean } = {}) =>
    api<Responsibility[]>("/responsibilities/", { query: { ...params } }),
  /** Admin only (enforced by the server): soft delete = deactivate + mark deleted; history is kept. */
  remove: (id: number) => api<Responsibility>(`/responsibilities/${id}/`, { method: "DELETE" }),
  /** Own-only callers (Digital Marketing Executive, Relationship Manager): the server returns the
   * restricted shape for the same URL. */
  listOwn: () => api<OwnResponsibility[]>("/responsibilities/"),
  create: (input: ResponsibilityInput) => api<Responsibility>("/responsibilities/", { method: "POST", body: input }),
  update: (id: number, input: { version: number } & Record<string, unknown>) =>
    api<Responsibility>(`/responsibilities/${id}/`, { method: "PATCH", body: input }),
  owners: (id: number) => api<ResponsibilityOwner[]>(`/responsibilities/${id}/owners/`),
  assignOwner: (id: number, input: { employee: number; effective_from: string; note?: string }) =>
    api<OwnerAssignmentResult>(`/responsibilities/${id}/owners/`, { method: "POST", body: input }),
  endOwnership: (id: number, input: { last_day: string; note?: string }) =>
    api<ResponsibilityOwner>(`/responsibilities/${id}/end-ownership/`, { method: "POST", body: input }),
  /** Phase A: responsibility + optional owner + first schedule in one transaction. */
  setup: (input: ResponsibilitySetupInput) =>
    api<ResponsibilitySetupResult>("/responsibilities/setup/", { method: "POST", body: input }),
};
export const schedulesApi = {
  list: () => api<RecurringSchedule[]>("/recurring-schedules/"),
  /** Phase A: add a schedule to an existing responsibility. */
  create: (input: ScheduleCreateInput) => api<RecurringSchedule>("/recurring-schedules/", { method: "POST", body: input }),
  update: (id: number, input: { version: number } & Record<string, unknown>) =>
    api<RecurringSchedule>(`/recurring-schedules/${id}/`, { method: "PATCH", body: input }),
  occurrences: (params: { page?: number; status?: string }) =>
    api<Paginated<ScheduleOccurrence>>("/schedule-occurrences/", { query: { ...params } }),
};
export const calendarApi = {
  get: () => api<CompanyCalendar>("/calendars/company/"),
  addDay: (input: { date: string; kind: CalendarDayKind; name: string }) =>
    api<CalendarChange>("/calendars/company/days/", { method: "POST", body: input }),
  updateDay: (id: number, input: { date?: string; kind?: CalendarDayKind; name?: string }) =>
    api<CalendarChange>(`/calendars/company/days/${id}/`, { method: "PATCH", body: input }),
  removeDay: (id: number) => api<{ rescheduled: CalendarChange["rescheduled"] }>(`/calendars/company/days/${id}/`, { method: "DELETE" }),
  month: (year: number, month: number) => api<CalendarMonth>("/calendars/company/month/", { query: { year, month } }),
};
export interface OperationsParams { date?: string; department?: number | string; employee?: number | string; status?: string; sla_state?: string; }
export const operationsApi = {
  summary: (params: OperationsParams) => api<OperationsSummary>("/operations/daily-summary/", { query: { ...params } }),
  dailyActivities: (id: number, params: OperationsParams) =>
    api<EmployeeDailyActivities>(`/operations/employees/${id}/daily-activities/`, { query: { ...params } }),
  assignedTasks: (id: number, params: OperationsParams) =>
    api<EmployeeAssignedTasks>(`/operations/employees/${id}/assigned-tasks/`, { query: { ...params } }),
  // Operations Manager: own department only; the server forces the department.
  teamSummary: (params: OperationsParams) => api<TeamOperationsSummary>("/operations/team/daily-summary/", { query: { ...params } }),
  teamDailyActivities: (id: number, params: OperationsParams) =>
    api<EmployeeDailyActivities>(`/operations/team/employees/${id}/daily-activities/`, { query: { ...params } }),
  teamAssignedTasks: (id: number, params: OperationsParams) =>
    api<EmployeeAssignedTasks>(`/operations/team/employees/${id}/assigned-tasks/`, { query: { ...params } }),
};
export const commandCenterApi = {
  summary: (filters: CommandCenterFilters = {}) => api<CommandCenterSummary>("/command-center/summary/", { query: { ...filters } }),
  health: () => api<CommandCenterHealth>("/command-center/health/"),
  slaAttention: (filters: CommandCenterFilters = {}) => api<SlaAttention>("/command-center/sla-attention/", { query: { ...filters } }),
  employee: (id: number, filters: CommandCenterFilters = {}) =>
    api<CommandCenterEmployeeDetail>(`/command-center/employees/${id}/`, { query: { ...filters, department: undefined, employee: undefined } }),
};

/** Phase 9 overdue cases. The backend decides who sees what; a case outside scope is a 404. */
export const overdueCasesApi = {
  list: (filters: OverdueCaseFilters = {}) => api<Paginated<OverdueCase>>("/overdue-cases/", { query: { ...filters } }),
  /** Cases waiting for MY review (reason submitted, in my scope, never my own). */
  reviewQueue: (filters: OverdueCaseFilters = {}) =>
    api<Paginated<OverdueCase>>("/overdue-cases/", { query: { ...filters, reviewable: 1 } }),
  get: (id: number) => api<OverdueCase>(`/overdue-cases/${id}/`),
  submit: (id: number, input: OverdueReasonInput) =>
    api<OverdueCase>(`/overdue-cases/${id}/submit/`, { method: "POST", body: input }),
  review: (id: number, input: OverdueReviewInput) =>
    api<OverdueCase>(`/overdue-cases/${id}/review/`, { method: "POST", body: input }),
  /** Dec 2026: accept, reject or ask the employee to clarify (remark required for the last two). */
  decide: (id: number, input: OverdueDecisionInput) =>
    api<OverdueCase>(`/overdue-cases/${id}/decide/`, { method: "POST", body: input }),
};

// --- Lead Management ---
export const leadsApi = {
  list: (filters: LeadFilters = {}) =>
    api<Paginated<LeadRow>>("/leads/", { query: { ...filters } }),

  get: (id: number) =>
    api<LeadDetail>(`/leads/${id}/`),

  create: (input: LeadCreateInput) =>
    api<LeadDetail>("/leads/", { method: "POST", body: input }),

  update: (id: number, input: LeadUpdateInput) =>
    api<LeadDetail>(`/leads/${id}/`, { method: "PATCH", body: input }),

  assign: (id: number, input: { rm: number; version: number; reason?: string }) =>
    api<LeadDetail>(`/leads/${id}/assign/`, { method: "POST", body: input }),

  assignableRms: () =>
    api<AssignableLeadRm[]>("/leads/assignable-rms/"),

  sources: () =>
    api<LeadSourceInfo[]>("/leads/sources/"),


  importPreview: (file: File) => {
    const form = new FormData(); form.append("file", file);
    return apiUpload<LeadImportResult>("/leads/import/preview/", form);
  },
  importCommit: (file: File) => {
    const form = new FormData(); form.append("file", file);
    return apiUpload<LeadImportResult>("/leads/import/commit/", form);
  },
  approveMobileOverride: (id: number, mobile: string, reason: string) =>
    api<unknown>(`/leads/${id}/duplicate-mobile-override/`, { method: "POST", body: { mobile, reason } }),
};

export const leadClosureApi = {
  queue: (page = 1) =>
    api<Paginated<ClosureQueueItem>>("/leads/closure-requests/", { query: { page } }),

  decide: (id: number, input: ClosureDecisionInput) =>
    api<LeadDetail>(`/leads/${id}/closure/decide/`, { method: "POST", body: input }),
};

export const myLeadsApi = {
  list: (page = 1) =>
    api<Paginated<MyLead>>("/my-leads/", { query: { page } }),

  get: (id: number) =>
    api<MyLead>(`/my-leads/${id}/`),

  logCall: (id: number, input: CallLogInput) =>
    api<LeadCallHistory>(`/my-leads/${id}/calls/`, { method: "POST", body: input }),

  /** Item I: mark a call you logged as a duplicate of an earlier call you logged (append-only). */
  voidCall: (id: number, callId: number, input: CallVoidInput) =>
    api<LeadCallHistory>(`/my-leads/${id}/calls/${callId}/void/`, { method: "POST", body: input }),

  /** D-12 / D-16: a denial needs its evidence (kind + reference). */
  requestClosure: (id: number, input: ClosureRequestInput) =>
    api<ClosureRmView>(`/my-leads/${id}/closure-request/`, { method: "POST", body: input }),

  convertPrefill: (id: number) => api<ConvertPrefill>(`/my-leads/${id}/convert-prefill/`),
  convert: (id: number, input: ConvertInput) =>
    api<ConvertResult>(`/my-leads/${id}/convert/`, { method: "POST", body: input }),

  followUps: () =>
    api<FollowupQueue>("/my-leads/follow-ups/"),
};

// --- 18 Oct: clients, CRM, incentives, KPI actuals ------------------------------------------
export interface ClientListParams { page?: number; q?: string; is_active?: string; client_type?: string; potential?: string; kyc_status?: string; assigned_rm?: number | string; }
export const clientsApi = {
  list: (params: ClientListParams) => api<Paginated<ClientRow>>("/clients/", { query: { ...params } }),
  // RM Add Client: the RM adds their own new client. The server takes the RM from the session.
  addAccess: () => api<{ can_add: boolean }>("/clients/add-access/"),
  intake: (body: ClientIntakeInput) => api<ClientIntakeResult>("/clients/intake/", { method: "POST", body, timeoutMs: 30000 }),
  get: (id: number) => api<ClientDetail>(`/clients/${id}/`),
  update: (id: number, body: Record<string, unknown>) => api<ClientDetail>(`/clients/${id}/`, { method: "PATCH", body }),
  // N3 (27 Oct 2026): each write carries the version the screen showed; a stale one is refused (409).
  reassign: (id: number, version: number, rm: number, reason: string) => api<ClientDetail>(`/clients/${id}/reassign/`, { method: "POST", body: { version, rm, reason } }),
  setActive: (id: number, version: number, active: boolean, reason: string) => api<ClientDetail>(`/clients/${id}/${active ? "reactivate" : "deactivate"}/`, { method: "POST", body: { version, reason } }),
  kyc: (id: number, version: number, status: string, completed_on: string | null, note: string) => api<ClientDetail>(`/clients/${id}/kyc/`, { method: "POST", body: { version, status, completed_on, note } }),
  history: (id: number) => api<ClientEventRow[]>(`/clients/${id}/history/`),
  portfolio: (id: number) => api<PortfolioRow[]>(`/clients/${id}/portfolio/`),
  reviews: (id: number) => api<PortfolioReview[]>(`/clients/${id}/reviews/`),
  // Phase 4 Client Context (read-only): the latest approved changes, and past reviews without the heavy checks.
  portfolioChanges: (id: number, limit: number) => api<PortfolioChangeRow[]>(`/clients/${id}/portfolio/changes/`, { query: { limit } }),
  reviewHistory: (id: number, limit: number) => api<ReviewHistoryRow[]>(`/clients/${id}/reviews/`, { query: { summary: 1, limit } }),
  createReview: (id: number, review_date: string, notes: string) => api<PortfolioReview>(`/clients/${id}/reviews/`, { method: "POST", body: { review_date, notes } }),
  submitReview: (reviewId: number, version: number, confirmsNoChange?: boolean) =>
    api<PortfolioReview>(`/clients/reviews/${reviewId}/submit/`, { method: "POST", body: confirmsNoChange === undefined ? { version } : { version, confirms_no_change: confirmsNoChange } }),
  // Admin-only (30 Oct 2026): RM proposes -> an Admin recommends / returns -> an Admin decides (the same one may).
  // No status = SUBMITTED and RECOMMENDED together.
  reviewQueue: (status?: "SUBMITTED" | "RECOMMENDED", page = 1) =>
    api<Paginated<PortfolioReview>>("/clients/reviews/queue/", { query: { status, page } }),
  reviewSchedule: (params: { state?: ReviewScheduleState; page?: number } = {}) =>
    api<Paginated<ReviewScheduleRow>>("/clients/review-schedule/", { query: { ...params } }),
  reviewDetail: (reviewId: number) => api<PortfolioReviewDetail>(`/clients/reviews/${reviewId}/`),
  saveDraft: (reviewId: number, body: { version: number; notes?: string; confirms_no_change: boolean; lines: ProposalLineInput[] }) =>
    api<PortfolioReviewDetail>(`/clients/reviews/${reviewId}/draft/`, { method: "PUT", body }),
  /** 19 Dec 2026: submit the draft round as Date - As of + Reason + Attachment (multipart). */
  submitSummary: (reviewId: number, input: { version: number; as_of_date: string; reason: string; nothing_changes: boolean; attachment: File | null }) => {
    const form = new FormData();
    form.append("version", String(input.version));
    if (input.as_of_date) form.append("as_of_date", input.as_of_date);
    form.append("reason", input.reason);
    form.append("nothing_changes", input.nothing_changes ? "true" : "false");
    if (input.attachment) form.append("attachment", input.attachment);
    return apiUpload<PortfolioReview>(`/clients/reviews/${reviewId}/submit-summary/`, form);
  },
  summaryAttachmentUrl: (reviewId: number, summaryId: number) => `/api/v1/clients/reviews/${reviewId}/summaries/${summaryId}/attachment/`,
  reviseReview: (reviewId: number, version: number) => api<PortfolioReviewDetail>(`/clients/reviews/${reviewId}/revise/`, { method: "POST", body: { version } }),
  returnReview: (reviewId: number, body: { version: number; reason: string; recommendation?: string; field_comments: Record<string, string> }) =>
    api<PortfolioReviewDetail>(`/clients/reviews/${reviewId}/return/`, { method: "POST", body }),
  decideReview: (reviewId: number, version: number, decision: "APPROVED" | "REJECTED", remarks: string) => api<PortfolioReview>(`/clients/reviews/${reviewId}/decide/`, { method: "POST", body: { version, decision, remarks } }),
  choices: (kind?: string) => api<ClientChoice[]>("/clients/choices/", { query: { kind } }),
};

export const crmApi = {
  options: () => api<CrmOptions>("/crm/options/"),
  activities: (params: { page?: number; client?: number; rm?: number }) => api<Paginated<RmActivityRow>>("/crm/activities/", { query: { ...params } }),
  // Phase 4 Client Context: the same scoped list in context-sized rows (no free-text notes, people met or location).
  activityContext: (params: { client: number; page_size?: number }) =>
    api<Paginated<ActivityContextRow>>("/crm/activities/", { query: { ...params, context: 1 } }),
  logActivity: (input: ActivityInput) => api<RmActivityRow>("/crm/activities/", { method: "POST", body: input }),
  flows: (params: FlowParams = {}) => api<FlowReport>("/crm/flows/", { query: { ...params } }),
  transactions: (params: { page?: number; status?: string; client?: number; rm?: number; q?: string }) => api<Paginated<TransactionRow>>("/crm/transactions/", { query: { ...params } }),
  // 201 with the transaction, or (Digital Marketing access) 202 with the intake receipt.
  submitTransaction: (input: TransactionInput) => api<TransactionRow | IntakeReceipt>("/crm/transactions/", { method: "POST", body: input }),
  myIntakes: (page = 1) => api<Paginated<MyIntakeRow>>("/crm/transaction-intakes/mine/", { query: { page } }),
  intakeReviews: (params: { page?: number; status?: string }) => api<Paginated<ReviewIntakeRow>>("/crm/transaction-intakes/review/", { query: { ...params } }),
  decideIntake: (id: string, input: IntakeDecisionInput) => api<ReviewIntakeRow>(`/crm/transaction-intakes/${id}/decide/`, { method: "POST", body: input }),
  intakeStaffing: () => api<IntakeStaffingRow[]>("/crm/transaction-intakes/staffing/"),
  decideTransaction: (id: number, version: number, decision: "VERIFIED" | "REJECTED", evidence_ref: string, note: string) => api<TransactionRow>(`/crm/transactions/${id}/decide/`, { method: "POST", body: { version, decision, evidence_ref, note } }),
  reverseTransaction: (id: number, version: number, reason: string) => api<TransactionRow>(`/crm/transactions/${id}/reversal/`, { method: "POST", body: { version, reason } }),
  recordCommission: (id: number, version: number, credited: string) => api<TransactionRow>(`/crm/transactions/${id}/commission/`, { method: "POST", body: { version, credited } }),
  opportunities: (params: { page?: number; stage?: string; client?: number; page_size?: number }) => api<Paginated<OpportunityRow>>("/crm/opportunities/", { query: { ...params } }),
  createOpportunity: (input: OpportunityInput) => api<OpportunityRow>("/crm/opportunities/", { method: "POST", body: input }),
  closeOpportunity: (id: number, version: number, stage: "WON" | "LOST", reason: string) => api<OpportunityRow>(`/crm/opportunities/${id}/close/`, { method: "POST", body: { version, stage, reason } }),
  iaps: (page = 1) => api<Paginated<IapRow>>("/crm/iaps/", { query: { page } }),
  createIap: (input: IapInput) => api<IapRow>("/crm/iaps/", { method: "POST", body: input }),
  advanceIap: (id: number, version: number, step: string, note: string) => api<IapRow>(`/crm/iaps/${id}/step/`, { method: "POST", body: { version, step, note } }),
  recordIapSession: (id: number, input: IapSessionInput) => api<IapSessionRow>(`/crm/iaps/${id}/sessions/`, { method: "POST", body: input }),
  // N5 (27 Oct 2026): HR's IAP evidence verification.
  iapReview: (state: "pending" | "decided", page = 1) => api<Paginated<IapReviewSessionRow>>("/crm/iap-sessions/review/", { query: { state, page } }),
  decideIapSession: (id: number, decision: IapDecision, reason: string) => api<IapReviewSessionRow>(`/crm/iap-sessions/${id}/decide/`, { method: "POST", body: { decision, reason } }),
  myDashboard: (year: number, month: number) => api<RmSummary>("/crm/dashboard/me/", { query: { year, month } }),
  rmOverview: (year: number, month: number) => api<RmSummary[]>("/crm/dashboard/rms/", { query: { year, month } }),
  // RM daily KPI tracker (own figures only; the employee is the signed-in user's).
  myDay: (date: string) => api<RmDaySummary>("/crm/dashboard/me/day/", { query: { date } }),
};

export const incentivesApi = {
  plans: () => api<IncentivePlan[]>("/incentives/plans/"),
  activatePlan: (id: number) => api<IncentivePlan>(`/incentives/plans/${id}/activate/`, { method: "POST" }),
  confirmPlanValues: (id: number, note: string) => api<IncentivePlan>(`/incentives/plans/${id}/confirm-values/`, { method: "POST", body: { note } }),
  // I-05 (round 2): the DRAFT plan figure editor (Admin) and new versions.
  editSlab: (id: number, input: { min_amount?: string; max_amount?: string | null; rate_pct?: string }) => api<IncentivePlan>(`/incentives/slabs/${id}/`, { method: "PATCH", body: input }),
  removeSlab: (id: number, reason: string) => api<IncentivePlan>(`/incentives/slabs/${id}/`, { method: "DELETE", body: { reason } }),
  editMinimum: (id: number, input: { threshold: string }) => api<IncentivePlan>(`/incentives/minimums/${id}/`, { method: "PATCH", body: input }),
  removeMinimum: (id: number, reason: string) => api<IncentivePlan>(`/incentives/minimums/${id}/`, { method: "DELETE", body: { reason } }),
  newVersion: (id: number, effective_from: string) => api<IncentivePlan>(`/incentives/plans/${id}/new-version/`, { method: "POST", body: { effective_from } }),
  statements: (params: { page?: number; year?: number; month?: number; status?: string }) => api<Paginated<IncentiveStatement>>("/incentives/statements/", { query: { ...params } }),
  calculate: (employee: number, year: number, month: number) => api<IncentiveStatement>("/incentives/statements/calculate/", { method: "POST", body: { employee, year, month } }),
  approve: (id: number, version: number) => api<IncentiveStatement>(`/incentives/statements/${id}/approve/`, { method: "POST", body: { version } }),
  hold: (id: number, version: number, reason: string, release = false) => api<IncentiveStatement>(`/incentives/statements/${id}/hold/`, { method: "POST", body: { version, reason, release } }),
  pay: (id: number, version: number, paid_on: string, payment_ref: string) => api<unknown>(`/incentives/statements/${id}/pay/`, { method: "POST", body: { version, paid_on, payment_ref } }),
};

export interface KpiActualInput { employee: number; year: number; month: number; component: number; actual_value: string; evidence_ref: string; note?: string; }
export const kpiActualsApi = {
  list: (params: { employee: number; year: number; month: number }) => api<KpiActualEntryRow[]>("/performance/actuals/", { query: { ...params } }),
  enter: (input: KpiActualInput) => api<Record<string, unknown>>("/performance/actuals/", { method: "POST", body: input }),
  // P-03 (round 2): the MIS pickers.
  eligibleEmployees: (year: number, month: number) => api<EligibleActualEmployee[]>("/performance/actuals/eligible-employees/", { query: { year, month } }),
  eligibleComponents: (employee: number, year: number, month: number) => api<EligibleActualComponents>("/performance/actuals/eligible-components/", { query: { employee, year, month } }),
};

// P-21 (round 2): the month Review Log and the employee acknowledgement.
export const reviewLogApi = {
  notes: (monthId: number) => api<ReviewNote[]>(`/performance/months/${monthId}/review-notes/`),
  add: (monthId: number, input: ReviewNoteInput) => api<ReviewNote>(`/performance/months/${monthId}/review-notes/`, { method: "POST", body: input }),
  acknowledge: (monthId: number) => api<{ id: number; employee_acknowledged_at: string | null; finalization_round?: number }>(`/performance/my/kra-months/${monthId}/acknowledge/`, { method: "POST" }),
};

// C-08 / R-06 (round 2): Admin option lists.
export const optionListsApi = {
  clientChoices: () => api<ClientChoice[]>("/clients/choices/"),
  addClientChoice: (input: { kind: string; code: string; label: string; sort_order?: number }) => api<ClientChoice>("/clients/choices/", { method: "POST", body: input }),
  editClientChoice: (id: number, input: { kind: string; label: string; sort_order?: number; is_active?: boolean }) => api<ClientChoice>(`/clients/choices/${id}/`, { method: "PATCH", body: input }),
  categories: () => api<ProductCategory[]>("/crm/options/categories/"),
  addCategory: (input: Partial<ProductCategory>) => api<ProductCategory>("/crm/options/categories/", { method: "POST", body: input }),
  editCategory: (id: number, input: Partial<ProductCategory>) => api<ProductCategory>(`/crm/options/categories/${id}/`, { method: "PATCH", body: input }),
  activityKinds: () => api<ActivityKind[]>("/crm/options/activity-kinds/"),
  addActivityKind: (input: Partial<ActivityKind>) => api<ActivityKind>("/crm/options/activity-kinds/", { method: "POST", body: input }),
  editActivityKind: (id: number, input: Partial<ActivityKind>) => api<ActivityKind>(`/crm/options/activity-kinds/${id}/`, { method: "PATCH", body: input }),
};

// Daily KRA progress (Nov 2026). The backend decides who may read whose day (own day for everyone with
// an employee record; the team and employee views for HR / Admin / Boss only).
export const dailyProgressApi = {
  access: () => api<DailyAccess>("/performance/daily/access/"),
  me: (date?: string) => api<DailyProgressView>("/performance/daily/me/", { query: { date } }),
  selfSummary: (date?: string) => api<DailySelfSummary>("/performance/daily/me/summary/", { query: { date } }),
  saveRemark: (input: DailyRemarkInput) => api<DailyRemarkSaved>("/performance/daily/me/remarks/", { method: "PUT", body: input }),
  team: (date?: string, department?: number | string) => api<DailyTeamView>("/performance/daily/employees/", { query: { date, department } }),
  employee: (id: number, date?: string) => api<DailyProgressView>(`/performance/daily/employees/${id}/`, { query: { date } }),
};

export const pipelineApi = {
  list: () => api<PipelineList>("/crm/pipeline/"),
  detail: (id: number) => api<PipelineDetail>(`/crm/pipeline/${id}/`),
  interested: (lead: number, note = "") => api<{ id: number; created: boolean }>("/crm/pipeline/interested/", { method: "POST", body: { lead, note } }),
  openClient: (client: number) => api<{ id: number; created: boolean }>("/crm/pipeline/open-client/", { method: "POST", body: { client } }),
  notInterested: (id: number, body: { reason: string; evidence_kind?: string; evidence_ref?: string }) => api<{ mode: string }>(`/crm/pipeline/${id}/not-interested/`, { method: "POST", body }),
  goalPlanning: (id: number, body: { note?: string; goal_name?: string; purpose?: string; target_amount?: string; target_date?: string | null; horizon_years?: string; preferences?: string }) => api<{ id: number }>(`/crm/pipeline/${id}/goal-planning/`, { method: "POST", body }),
  /** A client opportunity ends WON or LOST. A lead item never does: it converts or is Not Interested. */
  closeClientItem: (id: number, body: { outcome: "WON" | "LOST"; reason?: string; version?: number }) => api<{ id: number; stage: string }>(`/crm/pipeline/${id}/close/`, { method: "POST", body }),
  propose: (id: number, body: { product: PipelineProduct; expected_amount?: string; notes?: string }) => api<PipelineProposal>(`/crm/pipeline/${id}/proposals/`, { method: "POST", body }),
  respond: (proposalId: number, body: { version: number; response: string; interest_level?: string; objection?: string; next_followup_at?: string | null; expected_amount?: string }) => api<PipelineProposal>(`/crm/pipeline/proposals/${proposalId}/response/`, { method: "POST", body }),
  followup: (id: number, due_at: string, note = "") => api<{ id: number }>(`/crm/pipeline/${id}/followup/`, { method: "POST", body: { due_at, note } }),
  call: (id: number, body: { outcome: string; notes?: string; next_followup_at?: string | null }) => api<{ source: string; id: number }>(`/crm/pipeline/${id}/call/`, { method: "POST", body }),
  // 19 Dec 2026: Meeting Follow-up.
  bookMeeting: (id: number, body: { starts_at: string; ends_at: string; purpose: string; mode: string; location?: string; notes?: string }) =>
    api<PipelineMeeting>(`/crm/pipeline/${id}/meetings/`, { method: "POST", body }),
  meetingHeld: (id: number, appointmentId: number, version: number) =>
    api<PipelineMeeting>(`/crm/pipeline/${id}/meetings/${appointmentId}/held/`, { method: "POST", body: { version } }),
  meetingNotHeld: (id: number, appointmentId: number, body: { version: number; reason: string; starts_at: string; ends_at: string }) =>
    api<PipelineMeeting>(`/crm/pipeline/${id}/meetings/${appointmentId}/not-held/`, { method: "POST", body }),
  scoring: (id: number) => api<PipelineScoring>(`/crm/pipeline/${id}/scoring/`),
};
export const sourceJourneyApi = {
  journey: (leadId: number) => api<SourceJourney>(`/leads/${leadId}/source-journey/`),
  analytics: (dimension: string, filters: { start?: string; end?: string; source?: string; rm?: string; page?: number; page_size?: number } = {}) =>
    api<SourceAnalytics>("/leads/source-analytics/", { query: { dimension, ...Object.fromEntries(Object.entries(filters).filter(([, v]) => v !== undefined && v !== "")) } }),
};
