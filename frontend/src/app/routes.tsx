import { Navigate, Route, Routes } from "react-router-dom";
import { PERM } from "../api/types";
import { AuditLogPage } from "../features/audit/AuditLogPage";
import { LoginHistoryPage } from "../features/audit/LoginHistoryPage";
import { CalendarPage } from "../features/calendar/CalendarPage";
import { CommandCenterPage } from "../features/commandcenter/CommandCenterPage";
import { EmployeeActivityPage } from "../features/operations/employeeActivity/EmployeeActivityPage";
import { OperationsMonitorPage } from "../features/operations/OperationsMonitorPage";
import { MyOverdueCasesPage } from "../features/overdue/MyOverdueCasesPage";
import { OverdueCaseDetailPage } from "../features/overdue/OverdueCaseDetailPage";
import { OverdueReviewQueuePage } from "../features/overdue/OverdueReviewQueuePage";
import { BandSchemeEditorPage } from "../features/kraconfig/BandSchemeEditorPage";
import { KraConfigPage } from "../features/kraconfig/KraConfigPage";
import { PlanEditorPage } from "../features/kraconfig/PlanEditorPage";
import { ScoringRuleEditorPage } from "../features/kraconfig/ScoringRuleEditorPage";
import { KraMonthDetailPage } from "../features/performance/KraMonthDetailPage";
import { KraMonthsPage } from "../features/performance/KraMonthsPage";
import { ResponsibilitiesPage } from "../features/recurring/ResponsibilitiesPage";
import { SchedulesPage } from "../features/recurring/SchedulesPage";
import { DepartmentsPage } from "../features/org/DepartmentsPage";
import { TaskDetailPage } from "../features/tasks/TaskDetailPage";
import { TasksPage } from "../features/tasks/TasksPage";
import { EmployeesPage } from "../features/org/EmployeesPage";
import { LoginPage } from "../features/auth/LoginPage";
import { ProfilePage } from "../features/auth/ProfilePage";
import { UsersPage } from "../features/users/UsersPage";
import { VerificationRulesPage } from "../features/verification/VerificationRulesPage";
import { ForbiddenPage } from "../pages/ForbiddenPage";
import { HomePage } from "../pages/HomePage";
import { NotFoundPage } from "../pages/NotFoundPage";
import { RealtimeProvider } from "../realtime/RealtimeProvider";
import { AppLayout } from "./AppLayout";
import { ProtectedRoute } from "./ProtectedRoute";
import { SectionRedirect } from "./SectionRedirect";
import { ClosureQueuePage } from "../features/leads/ClosureQueuePage";
import { LeadDetailPage } from "../features/leads/LeadDetailPage";
import { LeadsPage } from "../features/leads/LeadsPage";
import { MyLeadDetailPage, MyLeadsPage } from "../features/leads/MyLeadsPages";
import { RmWorkspacePage } from "../features/rmWorkspace/RmWorkspacePage";
import { LeadImportPage } from "../features/leads/LeadImportPage";
import { CompletionReviewsPage } from "../features/tasks/CompletionReviewsPage";
import { ClientsPage } from "../features/clients/ClientsPage";
import { ClientProfilePage } from "../features/clients/ClientProfilePage";
import { PortfolioReviewDetailPage } from "../features/clients/PortfolioReviewDetailPage";
import { PortfolioReviewQueuePage } from "../features/clients/PortfolioReviewQueuePage";
import { ReviewSchedulePage } from "../features/clients/ReviewSchedulePage";
import { PipelinePage } from "../features/crm/PipelinePage";
import { RmPipelineDetailPage } from "../features/rmPipeline/RmPipelineDetailPage";
import { RmPipelinePage } from "../features/rmPipeline/RmPipelinePage";
import { SourceAnalyticsPage, SourceJourneyPage } from "../features/rmPipeline/SourceJourneyPages";
import { IapPage } from "../features/crm/IapPage";
import { IapReviewPage } from "../features/crm/IapReviewPage";
import { MySubmissionsPage } from "../features/hrPerformance/MySubmissionsPage";
import { HrSubmissionQueuePage } from "../features/hrPerformance/HrSubmissionQueuePage";
import { HrIapPage } from "../features/hrIap/HrIapPage";
import { EventPage as HrIapEventPage } from "../features/hrIap/EventPage";
import { LeadRotationPage } from "../features/hrIap/LeadRotationPage";
import { HrIapSettingsPage } from "../features/hrIap/SettingsPage";
import { HiringPage } from "../features/hrHiring/HiringPage";
import { MatrixPage as HiringMatrixPage } from "../features/hrHiring/MatrixPage";
import { RequirementPage as HiringRequirementPage } from "../features/hrHiring/RequirementPage";
import { ReasonReviewPage } from "../features/reasonReview/ReasonReviewPage";
import { SubmissionPage } from "../features/hrPerformance/SubmissionPage";
import { MySchedulePage } from "../features/schedule/MySchedulePage";
import { OptionListsPage } from "../features/admin/OptionListsPage";
import { MyRmDashboardPage, RmOverviewPage } from "../features/crm/RmDashboardPages";
import { PortfolioReviewTrackerPage } from "../features/portfolioReviewCompletion/PortfolioReviewTrackerPage";
import { IncentivesPage } from "../features/incentives/IncentivesPage";
import { BalancesPage } from "../features/leave/BalancesPage";
import { EntitlementsPage } from "../features/leave/EntitlementsPage";
import { LeavePolicyPage } from "../features/leave/LeavePolicyPage";
import { MyEntitlementPage } from "../features/leave/MyEntitlementPage";
import { MyLeavePage } from "../features/leave/MyLeavePage";
import { ReviewQueuePage } from "../features/leave/ReviewQueuePage";
import { BALANCE_PERMS, ENTITLEMENT_PERMS, LEAVE_CONFIG_PERMS } from "./navigation";
import { KpiActualsPage } from "../features/performance/KpiActualsPage";
import { EmployeeDailyProgressPage, MyDailyProgressPage, TeamDailyProgressPage } from "../features/dailyProgress/pages";
import { CancellationsPage } from "../features/portfolio/CancellationsPage";
import { EscalationsPage } from "../features/portfolio/EscalationsPage";
import { IndependentReviewsPage } from "../features/portfolio/IndependentReviewsPage";
import { PortfolioChangesQueuePage, PortfolioTaskDetailPage } from "../features/portfolio/PortfolioChangesPages";
import { ProductsPage } from "../features/portfolio/ProductsPage";
import { BusinessLeadDetailPage } from "../features/leadHub/BusinessLeadDetailPage";
import { BusinessLeadsPage } from "../features/leadHub/BusinessLeadsPage";
import { InsuranceProspectToLead, ToBusinessLead } from "../features/leadHub/LegacyRedirects";
import { TransactionsPage } from "../features/crm/TransactionsPage";
import { RenewalCalendarPage } from "../features/leadHub/RenewalCalendarPage";
import { LoanClientDetailPage } from "../features/sourcing/LoanClientDetailPage";
import { LoanClientsPage } from "../features/sourcing/LoanClientsPage";
import { SourcingDashboardPage } from "../features/sourcing/SourcingDashboardPage";
import { InsuranceRoute } from "../features/insurance/InsuranceRoute";
import { InsuranceWorkPage } from "../features/insurance/InsuranceWorkPage";
import { InsuranceFollowUpsPage } from "../features/insurance/InsuranceFollowUpsPage";
import { InsuranceClientsPage } from "../features/insurance/InsuranceClientsPage";
import { InsuranceClientDetailPage } from "../features/insurance/InsuranceClientDetailPage";
import { InsurersPage } from "../features/insurance/InsurersPage";
import { PoliciesPage } from "../features/insurance/PoliciesPage";
import { PolicyDetailPage } from "../features/insurance/PolicyDetailPage";
import { RenewalCaseDetailPage } from "../features/insurance/RenewalCaseDetailPage";
import { RenewalDashboardPage } from "../features/insurance/RenewalDashboardPage";
import { RenewalsPage } from "../features/insurance/RenewalsPage";
import { PortfolioUpdateDetailPage } from "../features/redemptions/PortfolioUpdateDetailPage";
import { PortfolioUpdatesPage } from "../features/redemptions/PortfolioUpdatesPage";
import { RedemptionExecutionDetailPage } from "../features/redemptions/RedemptionExecutionDetailPage";
import { RedemptionRequestDetailPage } from "../features/redemptions/RedemptionRequestDetailPage";
import { RedemptionsPage } from "../features/redemptions/RedemptionsPage";

const RESPONSIBILITY_PERMS = [PERM.viewAllResponsibilities, PERM.manageTeamResponsibilities, PERM.manageAllResponsibilities];
// Phase 7.4: KRA months are read by HR and Admin (the backend enforces the same).
const KRA_READER_PERMS = [PERM.managePerformance, PERM.finalizePerformance, PERM.reopenPerformance];
// Phase 7.5A: KRA configuration is read by HR (configure) and Admin (approve); the backend
// enforces the same and decides every write.
const KRA_CONFIG_PERMS = [PERM.configureKpis, PERM.approveKpiConfig];

export function AppRoutes() {
  return <Routes>
    <Route path="/login" element={<LoginPage />} />
    <Route element={<ProtectedRoute />}>
      <Route element={<RealtimeProvider><AppLayout /></RealtimeProvider>}>
        <Route index element={<HomePage />} />
        <Route path="profile" element={<ProfilePage />} />
        {/* Admin Panel (25 Dec 2026): each menu has a stable address that opens its first tab; the tabs themselves are the
            existing screens at their existing addresses. Pending Not Interested requests is the one tab with a new address. */}
        <Route path="approvals" element={<SectionRedirect section="approvals" />} />
        <Route path="approvals/not-interested" element={<ProtectedRoute perm={PERM.viewAllLeads}><ClosureQueuePage /></ProtectedRoute>} />
        <Route path="sales" element={<SectionRedirect section="sales" />} />
        <Route path="team" element={<SectionRedirect section="team" />} />
        <Route path="settings" element={<SectionRedirect section="settings" />} />
        
        <Route
          path="leads"
          element={
          <ProtectedRoute perm={PERM.viewAllLeads}>
          <LeadsPage />
          </ProtectedRoute>
          }
        />
        <Route
          path="leads/:id"
          element={
          <ProtectedRoute perm={PERM.viewAllLeads}>
          <LeadDetailPage />
          </ProtectedRoute>
          }
        />
        <Route
          path="rm-workspace"
          element={
            <ProtectedRoute perm={PERM.workOwnLeads}>
              <RmWorkspacePage />
            </ProtectedRoute>
          }
        />
        <Route
          path="my-leads"
          element={
          <ProtectedRoute perm={PERM.workOwnLeads}>
          <MyLeadsPage />
            </ProtectedRoute>
            }
            />
        <Route
          path="my-leads/:id"
          element={
          <ProtectedRoute perm={PERM.workOwnLeads}>
          <MyLeadDetailPage />
          </ProtectedRoute>
          }
        />

        {/* 18 Oct coordinated implementation */}
        <Route path="leads/import" element={<ProtectedRoute perm={PERM.importLeads}><LeadImportPage /></ProtectedRoute>} />
        <Route path="leads/rotation" element={<ProtectedRoute perm={PERM.importLeads}><LeadRotationPage /></ProtectedRoute>} />
        <Route path="hr-iap" element={<ProtectedRoute anyRoles={["HR", "Admin", "Boss"]}><HrIapPage /></ProtectedRoute>} />
        <Route path="hr-iap/events/:id" element={<ProtectedRoute anyRoles={["HR", "Admin", "Boss"]}><HrIapEventPage /></ProtectedRoute>} />
        {/* HR Hiring (H10) and the SLA reason review center. Guards only hide screens; the server enforces every rule. */}
        <Route path="hr-hiring" element={<ProtectedRoute anyRoles={["HR", "Admin", "Boss"]}><HiringPage /></ProtectedRoute>} />
        <Route path="hr-hiring/requirements/:id" element={<ProtectedRoute anyRoles={["HR", "Admin", "Boss"]}><HiringRequirementPage /></ProtectedRoute>} />
        <Route path="admin/hr-hiring/matrix" element={<ProtectedRoute anyRoles={["Admin", "Boss"]}><HiringMatrixPage /></ProtectedRoute>} />
        <Route path="reason-review" element={<ProtectedRoute anyRoles={["HR", "Admin", "Boss"]}><ReasonReviewPage /></ProtectedRoute>} />
        <Route path="admin/hr-iap" element={<ProtectedRoute anyRoles={["Admin", "Boss"]}><HrIapSettingsPage /></ProtectedRoute>} />
        <Route path="completion-reviews" element={<ProtectedRoute anyPerms={[PERM.manageTeamTasks, PERM.manageAllTasks, PERM.editAllTasks]}><CompletionReviewsPage /></ProtectedRoute>} />
        <Route path="clients" element={<ProtectedRoute anyPerms={[PERM.workOwnClients, PERM.viewAllClients, PERM.deptVerifyKyc]}><ClientsPage /></ProtectedRoute>} />
        <Route path="clients/review-schedule" element={<ProtectedRoute perm={PERM.workOwnClients} excludeRoles={["Boss"]}><ReviewSchedulePage /></ProtectedRoute>} />
        <Route path="clients/reviews" element={<ProtectedRoute anyPerms={[PERM.approvePortfolioReview, PERM.recommendPortfolioReview]} excludeRoles={["Boss"]}><PortfolioReviewQueuePage /></ProtectedRoute>} />
        <Route path="clients/reviews/:id" element={<ProtectedRoute anyPerms={[PERM.workOwnClients, PERM.viewAllClients]}><PortfolioReviewDetailPage /></ProtectedRoute>} />
        <Route path="clients/:id" element={<ProtectedRoute anyPerms={[PERM.workOwnClients, PERM.viewAllClients, PERM.deptVerifyKyc]}><ClientProfilePage /></ProtectedRoute>} />
        <Route path="crm/transactions" element={<ProtectedRoute anyPerms={[PERM.workOwnActivities, PERM.verifyTransaction, PERM.deptVerifyTransactions]}><TransactionsPage /></ProtectedRoute>} />
        <Route path="crm/rm-pipeline" element={<ProtectedRoute perm={PERM.workOwnActivities}><RmPipelinePage /></ProtectedRoute>} />
        <Route path="crm/rm-pipeline/:id" element={<ProtectedRoute perm={PERM.workOwnActivities}><RmPipelineDetailPage /></ProtectedRoute>} />
        <Route path="leads/source-analytics" element={<ProtectedRoute perm={PERM.viewLeadSource}><SourceAnalyticsPage /></ProtectedRoute>} />
        <Route path="leads/:id/source-journey" element={<ProtectedRoute perm={PERM.viewLeadSource}><SourceJourneyPage /></ProtectedRoute>} />
        <Route path="crm/pipeline" element={<ProtectedRoute anyPerms={[PERM.workOwnActivities, PERM.viewAllActivities]}><PipelinePage /></ProtectedRoute>} />
        <Route path="crm/iaps" element={<ProtectedRoute anyPerms={[PERM.workOwnActivities, PERM.viewAllActivities]}><IapPage /></ProtectedRoute>} />
        <Route path="crm/iap-review" element={<ProtectedRoute perm={PERM.verifyIapSession}><IapReviewPage /></ProtectedRoute>} />
        {/* HR Performance (H05-H07). Route guards only hide screens; every API call is checked on the server. */}
        <Route path="hr-performance" element={<ProtectedRoute anyRoles={["HR"]} excludeRoles={["Boss"]}><MySubmissionsPage /></ProtectedRoute>} />
        <Route path="hr-performance/review" element={<ProtectedRoute anyRoles={["Admin", "Boss"]}><HrSubmissionQueuePage /></ProtectedRoute>} />
        <Route path="hr-performance/revisions/:id" element={<ProtectedRoute anyRoles={["HR", "Admin", "Boss"]}><SubmissionPage /></ProtectedRoute>} />
        <Route path="crm/my-schedule" element={<ProtectedRoute perm={PERM.workOwnActivities}><MySchedulePage /></ProtectedRoute>} />
        <Route path="crm/my-dashboard" element={<ProtectedRoute perm={PERM.workOwnActivities}><MyRmDashboardPage /></ProtectedRoute>} />
        <Route path="crm/rm-dashboards" element={<ProtectedRoute perm={PERM.viewRmDashboards}><RmOverviewPage /></ProtectedRoute>} />
        {/* Package 4: the quarterly Portfolio Review Completion tracker (report only; 404 on the server while off) */}
        <Route path="crm/portfolio-review-completion" element={<ProtectedRoute perm={PERM.workOwnClients} excludeRoles={["Boss"]}><PortfolioReviewTrackerPage /></ProtectedRoute>} />
        <Route path="crm/portfolio-review-completion/:employeeId" element={<ProtectedRoute anyPerms={[PERM.manageAllClients, PERM.viewAllClients]} excludeRoles={["Boss"]}><PortfolioReviewTrackerPage /></ProtectedRoute>} />
        <Route path="incentives" element={<ProtectedRoute anyPerms={[PERM.viewIncentives, PERM.viewOwnIncentives]}><IncentivesPage /></ProtectedRoute>} />
        <Route path="performance/actuals" element={<ProtectedRoute perm={PERM.enterKpiActuals}><KpiActualsPage /></ProtectedRoute>} />
        <Route path="tasks" element={<ProtectedRoute anyPerms={[PERM.createTask, PERM.viewAllTasks, PERM.viewTeamTasks, PERM.viewOwnTasks]}><TasksPage /></ProtectedRoute>} />
        <Route path="tasks/:id" element={<ProtectedRoute anyPerms={[PERM.createTask, PERM.viewAllTasks, PERM.viewTeamTasks, PERM.viewOwnTasks]}><TaskDetailPage /></ProtectedRoute>} />
        <Route path="overdue-cases" element={<MyOverdueCasesPage />} />
        <Route path="overdue-cases/review" element={<ProtectedRoute anyPerms={[PERM.reviewTeamOverdueCases, PERM.reviewAllOverdueCases]}><OverdueReviewQueuePage /></ProtectedRoute>} />
        <Route path="overdue-cases/:id" element={<OverdueCaseDetailPage />} />
        <Route path="responsibilities" element={<ProtectedRoute anyPerms={[...RESPONSIBILITY_PERMS, PERM.viewOwnResponsibilities]}><ResponsibilitiesPage /></ProtectedRoute>} />
        <Route path="schedules" element={<ProtectedRoute anyPerms={RESPONSIBILITY_PERMS}><SchedulesPage /></ProtectedRoute>} />
        <Route path="admin/command-center" element={<ProtectedRoute perm={PERM.manageAllTasks}><CommandCenterPage /></ProtectedRoute>} />
        <Route path="admin/operations" element={<ProtectedRoute anyPerms={[PERM.manageAllTasks, PERM.manageTeamTasks]}><OperationsMonitorPage /></ProtectedRoute>} />
        <Route path="admin/operations/activity/:id" element={<ProtectedRoute anyPerms={[PERM.manageAllTasks]}><EmployeeActivityPage /></ProtectedRoute>} />
        <Route path="admin/calendar" element={<ProtectedRoute anyRoles={["HR", "Admin", "Boss"]}><CalendarPage /></ProtectedRoute>} />
        <Route path="admin/option-lists" element={<ProtectedRoute anyPerms={[PERM.manageClientOptions, PERM.manageCrmOptions]}><OptionListsPage /></ProtectedRoute>} />
        {/* Daily KRA progress: the screens need only a sign-in; the API answers who may read what (403 / 404 shown as a message). */}
        <Route path="daily-progress" element={<MyDailyProgressPage />} />
        <Route path="daily-progress/team" element={<TeamDailyProgressPage />} />
        <Route path="daily-progress/team/:employeeId" element={<EmployeeDailyProgressPage />} />
        <Route path="performance/months" element={<ProtectedRoute anyPerms={KRA_READER_PERMS}><KraMonthsPage /></ProtectedRoute>} />
        <Route path="performance/months/:id" element={<ProtectedRoute anyPerms={KRA_READER_PERMS}><KraMonthDetailPage /></ProtectedRoute>} />
        <Route path="performance/config" element={<ProtectedRoute anyPerms={KRA_CONFIG_PERMS}><KraConfigPage /></ProtectedRoute>} />
        <Route path="performance/config/plans/:id" element={<ProtectedRoute anyPerms={KRA_CONFIG_PERMS}><PlanEditorPage /></ProtectedRoute>} />
        <Route path="performance/config/scoring-rules/:id" element={<ProtectedRoute anyPerms={KRA_CONFIG_PERMS}><ScoringRuleEditorPage /></ProtectedRoute>} />
        <Route path="performance/config/band-schemes/:id" element={<ProtectedRoute anyPerms={KRA_CONFIG_PERMS}><BandSchemeEditorPage /></ProtectedRoute>} />
        <Route path="employees" element={<ProtectedRoute anyPerms={[PERM.viewAllEmployees, PERM.viewTeamEmployees]}><EmployeesPage /></ProtectedRoute>} />
        <Route path="leave/policy" element={<ProtectedRoute anyPerms={LEAVE_CONFIG_PERMS}><LeavePolicyPage /></ProtectedRoute>} />
        <Route path="leave/entitlements" element={<ProtectedRoute anyPerms={ENTITLEMENT_PERMS}><EntitlementsPage /></ProtectedRoute>} />
        <Route path="leave/my-entitlement" element={<MyEntitlementPage />} />
        {/* Leave Phase 4: any signed-in user may open them; the access API (404 while the module is off) decides what is shown */}
        <Route path="leave/my-leave" element={<MyLeavePage />} />
        <Route path="leave/review" element={<ReviewQueuePage />} />
        <Route path="leave/balances" element={<ProtectedRoute anyPerms={BALANCE_PERMS}><BalancesPage /></ProtectedRoute>} />
        <Route path="departments" element={<ProtectedRoute perm={PERM.manageDepartments}><DepartmentsPage /></ProtectedRoute>} />
        <Route path="admin/users" element={<ProtectedRoute perm={PERM.manageUsers}><UsersPage /></ProtectedRoute>} />
        <Route path="admin/verification-rules" element={<ProtectedRoute perm={PERM.manageVerificationRules}><VerificationRulesPage /></ProtectedRoute>} />
        <Route path="admin/audit" element={<ProtectedRoute perm={PERM.viewAuditLog}><AuditLogPage /></ProtectedRoute>} />
        <Route path="admin/login-history" element={<ProtectedRoute perm={PERM.viewAuditLog}><LoginHistoryPage /></ProtectedRoute>} />
        {/* Portfolio Product Master: no permission guard on purpose - /me's permission list includes a Boss's inherited Admin grants; the page asks the server (access endpoint) and every API call is authorized there */}
        <Route path="admin/portfolio-products" element={<ProductsPage />} />
        {/* Insurance: InsuranceRoute sends to /403 unless /auth/me reports insurance_access === true
            (the exact Insurance role); the API enforces the same and scopes records to the assignee. */}
        {/* ONE Business Leads experience. Old business entry points land here (history and API untouched). */}
        <Route path="business-leads" element={<BusinessLeadsPage />} />
        <Route path="business-leads/reports" element={<Navigate to="/business-leads?view=reports" replace />} />
        <Route path="business-leads/:id" element={<BusinessLeadDetailPage />} />
        <Route path="business-leads/:id/work" element={<BusinessLeadDetailPage tab="work" />} />
        <Route path="lead-hub" element={<Navigate to="/business-leads" replace />} />
        <Route path="lead-hub/reports" element={<Navigate to="/business-leads?view=reports" replace />} />
        <Route path="lead-hub/:id" element={<ToBusinessLead />} />
        <Route path="sourcing" element={<Navigate to="/business-leads" replace />} />
        <Route path="sourcing/dashboard" element={<SourcingDashboardPage />} />
        <Route path="sourcing/:id" element={<ToBusinessLead />} />
        <Route path="loan-clients" element={<LoanClientsPage />} />
        <Route path="loan-clients/:id" element={<LoanClientDetailPage />} />
        <Route path="insurance/work" element={<InsuranceRoute><InsuranceWorkPage /></InsuranceRoute>} />
        <Route path="insurance/prospects" element={<Navigate to="/business-leads?product=INSURANCE&view=received" replace />} />
        <Route path="insurance/prospects/:id" element={<InsuranceRoute><InsuranceProspectToLead /></InsuranceRoute>} />
        <Route path="insurance/follow-ups" element={<InsuranceRoute><InsuranceFollowUpsPage /></InsuranceRoute>} />
        <Route path="insurance/clients" element={<InsuranceRoute><InsuranceClientsPage /></InsuranceRoute>} />
        <Route path="insurance/clients/:id" element={<InsuranceRoute><InsuranceClientDetailPage /></InsuranceRoute>} />
        <Route path="insurance/insurers" element={<InsuranceRoute><InsurersPage /></InsuranceRoute>} />
        <Route path="insurance/policies" element={<InsuranceRoute><PoliciesPage /></InsuranceRoute>} />
        <Route path="insurance/policies/:id" element={<InsuranceRoute><PolicyDetailPage /></InsuranceRoute>} />
        <Route path="insurance/renewals" element={<InsuranceRoute><RenewalDashboardPage /></InsuranceRoute>} />
        <Route path="insurance/renewals/calendar" element={<InsuranceRoute><RenewalCalendarPage /></InsuranceRoute>} />
        <Route path="insurance/renewals/outcomes" element={<InsuranceRoute><RenewalsPage /></InsuranceRoute>} />
        <Route path="insurance/renewals/cases/:id" element={<InsuranceRoute><RenewalCaseDetailPage /></InsuranceRoute>} />
        {/* Redemption Phase 5, Package 7: any signed-in user may open the screens; the API (404 while the module is off) decides what each person sees */}
        <Route path="redemptions" element={<RedemptionsPage />} />
        <Route path="redemptions/requests/:id" element={<RedemptionRequestDetailPage />} />
        <Route path="redemptions/executions/:id" element={<RedemptionExecutionDetailPage />} />
        <Route path="portfolio-updates" element={<PortfolioUpdatesPage />} />
        <Route path="portfolio-updates/:id" element={<PortfolioUpdateDetailPage />} />
        {/* Portfolio Package 3: no permission guard on purpose - the access endpoint (404 while the feature is off) and every API call decide */}
        <Route path="portfolio-changes" element={<PortfolioChangesQueuePage />} />
        <Route path="portfolio-changes/:id" element={<PortfolioTaskDetailPage />} />
        <Route path="portfolio-independent-reviews" element={<IndependentReviewsPage />} />
        <Route path="portfolio-escalations" element={<EscalationsPage />} />
        <Route path="portfolio-cancellations" element={<CancellationsPage />} />
        <Route path="403" element={<ForbiddenPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Route>
  </Routes>;
}
