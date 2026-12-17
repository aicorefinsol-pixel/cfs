"""Leave permission codes. Registered through LeavePolicyVersion.Meta.permissions (migration
leave 0001); NO role or user is granted any of them by this code or its migrations."""

VIEW_CONFIGURATION = "leave.view_leave_configuration"
CONFIGURE_POLICY = "leave.configure_leave_policy"
ACTIVATE_POLICY = "leave.activate_leave_policy"
CONFIGURE_YEAR = "leave.configure_leave_year"
ACTIVATE_YEAR = "leave.activate_leave_year"
CORRECT_WORKING_DAYS = "leave.correct_working_day_snapshot"

ALL = (
    VIEW_CONFIGURATION,
    CONFIGURE_POLICY,
    ACTIVATE_POLICY,
    CONFIGURE_YEAR,
    ACTIVATE_YEAR,
    CORRECT_WORKING_DAYS,
)
# Anyone allowed to change or read the CONFIGURATION may read it.
READERS = tuple(code for code in ALL if code != CORRECT_WORKING_DAYS)
# The correction permission is for the audited snapshot correction only; it does not open the
# policy and leave-year configuration screens or their read API.


# Phase 2: employee entitlements. Registered by migration leave 0005 and granted to NO role or user
# by this code (a separate approved step grants them: HR enters, Admin verifies).
VIEW_ENTITLEMENTS = "leave.view_employee_entitlement"
ENTER_ENTITLEMENT = "leave.enter_employee_entitlement"
VERIFY_ENTITLEMENT = "leave.verify_employee_entitlement"
ENTITLEMENT = (VIEW_ENTITLEMENTS, ENTER_ENTITLEMENT, VERIFY_ENTITLEMENT)
# Anyone holding one of them may read entitlement records (the employee's own verified summary
# needs no permission: it is limited to the signed-in user's own employee record).
ENTITLEMENT_READERS = ENTITLEMENT


# Phase 3: the balance ledger. Registered by migration leave 0006 and granted to NO role or user by
# this code. Nobody is given a permission to post a credit: credits come only from a verified
# entitlement. The employee's own balance needs no permission (own records only).
VIEW_BALANCE = "leave.view_leave_balance"
CORRECT_CONSUMED = "leave.correct_consumed_leave"
LEDGER = (VIEW_BALANCE, CORRECT_CONSUMED)


# Phase 4: leave requests. Registered by migration leave 0007 and granted to NO role or user by this
# code (granting them, and designating the escalation authority, are separately approved steps).
SUBMIT_REQUEST = "leave.submit_leave_request"
REVIEW_REQUEST = "leave.review_leave_request"
REVIEW_HR_REQUEST = "leave.review_hr_leave_request"
REVIEW_ADMIN_BOSS_REQUEST = "leave.review_admin_boss_leave_request"
VIEW_REQUESTS = "leave.view_leave_requests"
REVOKE_REQUEST = "leave.revoke_leave_request"
VIEW_ESCALATIONS = "leave.view_leave_escalations"
RESOLVE_ESCALATIONS = "leave.resolve_leave_escalations"
CONFIGURE_REMINDERS = "leave.configure_leave_reminder_settings"
REQUEST = (
    SUBMIT_REQUEST,
    REVIEW_REQUEST,
    REVIEW_HR_REQUEST,
    REVIEW_ADMIN_BOSS_REQUEST,
    VIEW_REQUESTS,
    REVOKE_REQUEST,
    VIEW_ESCALATIONS,
    RESOLVE_ESCALATIONS,
    CONFIGURE_REMINDERS,
)
# Anyone who may review at all (the queues list only what each holder is authorised to review).
REVIEWERS = (REVIEW_REQUEST, REVIEW_HR_REQUEST, REVIEW_ADMIN_BOSS_REQUEST)
