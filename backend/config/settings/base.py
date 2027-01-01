"""Base settings shared by every environment. Secrets and connections come from the environment."""

from pathlib import Path

import environ
from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent.parent  # backend/
REPO_ROOT = BASE_DIR.parent

env = environ.Env()
if (REPO_ROOT / ".env").exists():
    environ.Env.read_env(REPO_ROOT / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# CORS: allow the deployed frontend to call the backend.
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])

INSTALLED_APPS = [
    # Phase 8: Daphne first, so runserver serves HTTP and WebSockets (ASGI).
    "daphne",
    "corsheaders",
    # django.contrib.admin is intentionally NOT installed.
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "apps.core",
    "apps.accounts",
    "apps.audit",
    "apps.org",
    "apps.tasks",
    "apps.sla",
    "apps.notifications",
    "apps.calendars",
    "apps.recurring",
    "apps.command_center",
    "apps.performance",
    "apps.realtime",
    "apps.overdue",
    "apps.leads",
    "apps.clients",
    "apps.crm",
    "apps.incentives",
    "apps.action_center",  # N6 (27 Oct 2026): read-only; endpoints off unless the flag is on
    "apps.verification",  # P2 (27 Oct 2026): Admin-configurable verification rules
    "apps.redemptions",  # Redemption (2 Nov 2026): data model only until REDEMPTIONS_ENABLED
    "apps.leave",  # Leave Management phase 1 (Nov 2026): policy foundation only; no requests yet
    "apps.portfolio_changes",  # Portfolio redesign (Nov 2026): Product Master; both flags OFF
    "apps.portfolio_holdings",  # Portfolio holdings baseline, Phase 2A: snapshot foundation only
    "apps.portfolio_review_kra",  # Package 4: quarterly Portfolio Review Completion (report only)
    "apps.insurance",  # Insurance module: role-based and object-level (assigned records only)
    "apps.sourcing",  # Common business sourcing (Dec 2026): any employee sources; verified credit
    "apps.hr_performance",  # HR Performance (Dec 2026): H05-H07 submissions; scoring stays gated
    # HR Hiring & Recruitment (Dec 2026): requirements, stage evidence, 7-working-day SLA, holds,
    # H10
    "apps.hr_hiring",
    # HR IAP event workflow (Dec 2026): Pre-IAP, events, DM handover, rotation, H05-H07 events
    "apps.hr_iap",
    # Unread red badge on the lead menus: per-user read state only
    "apps.lead_inbox",
]
MIGRATION_READ_ONLY = env.bool("MIGRATION_READ_ONLY", default=False)

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.RequestContextMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.maintenance.MigrationReadOnlyMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        # Needed only by the Swagger UI page of drf-spectacular.
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

DATABASES = {"default": env.db("DATABASE_URL")}
# The HTTP application is served through ASGI/Daphne. Django recommends disabling
# persistent connections for ASGI so idle per-thread connections do not accumulate.
DATABASES["default"]["CONN_MAX_AGE"] = 0
# Services open their own transactions so each change and its audit row commit together.
DATABASES["default"]["ATOMIC_REQUESTS"] = False

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Time: stored in UTC, calculated and displayed in IST.
USE_TZ = True
TIME_ZONE = "Asia/Kolkata"
LANGUAGE_CODE = "en-in"
USE_I18N = False

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Private uploads (task attachments).
MEDIA_ROOT = env("MEDIA_ROOT", default=str(BASE_DIR / "media"))

# Email (SLA notifications).
EMAIL_BACKEND = env(
    "EMAIL_BACKEND",
    default="django.core.mail.backends.console.EmailBackend",
)
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=25)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=False)
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="cfs-operations@localhost")

# Celery (Phase 5).
CELERY_BROKER_URL = env(
    "CELERY_BROKER_URL",
    default="redis://localhost:6379/0",
)

# Phase 8 real-time delivery (Django Channels).
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [env("CHANNEL_REDIS_URL", default="redis://localhost:6379/1")]},
    }
}
CELERY_TIMEZONE = "Asia/Kolkata"
CELERY_ENABLE_UTC = True
CELERY_TASK_IGNORE_RESULT = True
CELERY_BEAT_SCHEDULE = {
    "generate-recurring-tasks": {
        "task": "recurring.generate_recurring_tasks",
        "schedule": 60.0,
        "options": {"expires": 55},
    },
    "evaluate-sla-clocks": {
        "task": "sla.evaluate_sla_clocks",
        "schedule": 60.0,
        "options": {"expires": 55},
    },
    # Lead Phase 2: in-app reminder when an RM's lead follow-up comes due (idempotent).
    "notify-lead-followups-due": {
        "task": "leads.notify_due_followups",
        "schedule": 60.0,
        "options": {"expires": 55},
    },
    # CFS ONE: in-app reminder when a business-sourcing follow-up comes due (idempotent).
    "notify-sourcing-followups-due": {
        "task": "sourcing.notify_due_followups",
        "schedule": 60.0,
        "options": {"expires": 55},
    },
    # CFS ONE Unified Leads: flag lead stage clocks that passed their due time (idempotent).
    "flag-lead-overdue-stages": {
        "task": "sourcing.flag_overdue_stages",
        "schedule": 60.0,
        "options": {"expires": 55},
    },
    # HR Hiring (Dec 2026): flag requirements past their deadline (idempotent).
    "flag-hiring-overdue": {
        "task": "hr_hiring.flag_overdue",
        "schedule": 60.0,
        "options": {"expires": 55},
    },
    # Loan P4.7 (7 Dec 2026): reminders only; a review exists only when someone records it.
    "loan-day-end-control": {
        "task": "sourcing.loan_day_end_control",
        "schedule": crontab(hour=17, minute=30),
        "options": {"expires": 3000},
    },
    "loan-wednesday-review-reminder": {
        "task": "sourcing.loan_wednesday_review_reminder",
        "schedule": crontab(hour=11, minute=30, day_of_week=3),
        "options": {"expires": 3000},
    },
    # Phase 7.3 (approved E17): KRA performance.
    # Redemption Phase 5 (package 3): portfolio-update reminders / escalations (idempotent, in-app).
    "portfolio-update-reminders": {
        "task": "redemptions.portfolio_update_reminders",
        "schedule": crontab(minute=10),
        "options": {"expires": 3300},
    },
    # Leave Phase 4 (idempotent; each is a no-op while LEAVE_REQUESTS_ENABLED is off).
    "leave-consume-ended-days": {
        "task": "leave.consume_ended_days",
        "schedule": crontab(minute=5),  # hourly catch-up; deemed taken at the end of the IST day
        "options": {"expires": 3300},
    },
    # Daily Progress day close: polls every 15 minutes; the company closing time is read from
    # the COMPANY calendar (work_end) by the task itself, so no clock time is hard-coded here.
    "daily-progress-day-close": {
        "task": "performance.daily_progress_day_close",
        "schedule": crontab(minute="*/15"),
        "options": {"expires": 800},
    },
    "leave-pending-reminders": {
        "task": "leave.pending_reminders",
        "schedule": crontab(minute="*/15"),  # sends once per IST day, from 10:00 IST
        "options": {"expires": 800},
    },
    "leave-escalation-sweep": {
        "task": "leave.escalation_sweep",
        "schedule": crontab(minute=20),
        "options": {"expires": 3300},
    },
    "kra-daily-calculation": {
        "task": "performance.daily_kra_calculation",
        "schedule": crontab(minute=0, hour=1),
    },
    "kra-month-close": {
        "task": "performance.kra_month_close",
        "schedule": crontab(minute=0, hour=2, day_of_month=1),
    },
    # Package 4: quarter-start snapshots and the stored result of the quarter that just closed
    # (idempotent; a no-op while PORTFOLIO_REVIEW_TRACKER_ENABLED is off).
    "portfolio-review-quarter-job": {
        "task": "portfolio_review_kra.quarter_job",
        "schedule": crontab(minute=30, hour=0),
    },
    # Insurance renewal management: cases at 30 days, reminders 60/30/15/7/1/0 days before expiry,
    # overdue flags. Idempotent (ledger + unique keys); IST dates.
    "insurance-renewal-schedule": {
        "task": "insurance.run_renewal_schedule",
        "schedule": 300.0,
        "options": {"expires": 290},
    },
}

# N4 (27 Oct 2026): department-wide verifiers (apps/org/department_access.py). Department code ->
# the KPI buckets of business transactions its members verify, and the departments whose members
# verify client onboarding / KYC. Owner rule + 27 Oct statements; change only on owner decision.
DEPARTMENT_TRANSACTION_VERIFIER_BUCKETS = {
    "OPS": ["SIP", "LUMPSUM", "NONE"],
    "INS": ["INSURANCE"],
    "LOAN": ["LOAN"],
}
DEPARTMENT_KYC_VERIFIERS = ["OPS"]
# Redemption module (2 Nov 2026): the department whose members approve redemptions and verify their
# executions (verification category REDEMPTION; never widened on screen).
DEPARTMENT_REDEMPTION_VERIFIERS = ["OPS"]
# Portfolio redesign (Nov 2026): the department whose members verify portfolio baselines and
# product-change executions (verification category PORTFOLIO; never widened on screen). Admin and
# Boss manage the rule but are explicitly ineligible (verification/rules.ineligibility).
DEPARTMENT_PORTFOLIO_VERIFIERS = ["OPS"]
# Redemption module switch. OFF by default: the REDEMPTION verification category is then hidden
# from the Admin screen and nothing else of the module is reachable.
REDEMPTIONS_ENABLED = env.bool("REDEMPTIONS_ENABLED", default=False)

# HR Performance (Dec 2026): when True the registered metrics HR_H05 / HR_H06 / HR_H07 measure from
# the
# APPROVED baseline; when False (the default) they return "not applicable" with a pending marker, so
# no month can finalize on an unconfirmed rule. The submission workflow itself is always available.
# Turn on only after the owner has confirmed the open business rules (see the implementation
# report).
HR_PERFORMANCE_SCORING_ENABLED = env.bool("HR_PERFORMANCE_SCORING_ENABLED", default=False)
# HR IAP events (Dec 2026): defaults used ONLY when no approved HR KRA line carries the H05
# parameters. The effective approved KRA line always wins; Admin changes them in KRA Config.
HR_IAP_DEFAULT_MIN_ATTENDEES = env.int("HR_IAP_DEFAULT_MIN_ATTENDEES", default=25)
HR_IAP_DEFAULT_MONTHLY_TARGET = env.int("HR_IAP_DEFAULT_MONTHLY_TARGET", default=4)

# Leave Phase 4: the leave-request workflow. OFF by default and fails CLOSED: only a real true
# switches it on; a missing or unreadable value leaves the module off (its API answers 404).
try:
    LEAVE_REQUESTS_ENABLED = env.bool("LEAVE_REQUESTS_ENABLED", default=False) is True
except Exception:  # an invalid value never switches the module on
    LEAVE_REQUESTS_ENABLED = False

# Portfolio redesign (Nov 2026). Both flags are OFF by default and fail CLOSED: only a real true
# switches one on; a missing or unreadable value leaves it off. Merging code activates neither.
# PORTFOLIO_BASELINE_ENABLED gates baseline management (the Product Master now; baseline
# snapshots and their verification later). PORTFOLIO_CHANGES_ENABLED gates RM proposals, Admin
# decisions and Operations instructions, and has an effect only together with the baseline flag
# (apps/portfolio_changes/flags.py: switching_enabled).
try:
    PORTFOLIO_BASELINE_ENABLED = env.bool("PORTFOLIO_BASELINE_ENABLED", default=False) is True
except Exception:  # an invalid value never switches the feature on
    PORTFOLIO_BASELINE_ENABLED = False
try:
    PORTFOLIO_CHANGES_ENABLED = env.bool("PORTFOLIO_CHANGES_ENABLED", default=False) is True
except Exception:  # an invalid value never switches the feature on
    PORTFOLIO_CHANGES_ENABLED = False
# Package 4: the quarterly Portfolio Review Completion tracker (REPORT ONLY). OFF unless exactly
# true; it gates the read API, the screens and the scheduled snapshot job.
try:
    PORTFOLIO_REVIEW_TRACKER_ENABLED = (
        env.bool("PORTFOLIO_REVIEW_TRACKER_ENABLED", default=False) is True
    )
except Exception:  # an invalid value never switches the feature on
    PORTFOLIO_REVIEW_TRACKER_ENABLED = False
# Phase 5: only a VERIFIED redemption of one of these product category codes obliges the RM to
# refresh the client's portfolio (other products still record verified outflow, nothing more).
# Configurable.
REDEMPTION_PORTFOLIO_UPDATE_CATEGORIES = ["LUMPSUM_MF", "PMS", "AIF", "BONDS"]
# Package 3: the portfolio-update reminder schedule, in BUSINESS days of the company calendar after
# the oldest outstanding redemption (or, when the RM is unable to assess, after the follow-up date):
# the RM is reminded after REMINDER_DAYS, escalated after ESCALATION_DAYS and every
# ESCALATION_REPEAT_DAYS after that until the obligation is closed. In-app only (no e-mail).
REDEMPTION_PORTFOLIO_REMINDER_DAYS = env.int("REDEMPTION_PORTFOLIO_REMINDER_DAYS", default=3)
REDEMPTION_PORTFOLIO_ESCALATION_DAYS = env.int("REDEMPTION_PORTFOLIO_ESCALATION_DAYS", default=7)
REDEMPTION_PORTFOLIO_ESCALATION_REPEAT_DAYS = env.int(
    "REDEMPTION_PORTFOLIO_ESCALATION_REPEAT_DAYS", default=7
)
# Escalations go to the designated Operations Manager (the e-mail of an active employee; empty =
# none designated), else to the responsible RM's reporting manager. The resolver can be swapped:
# a dotted path to f(obligation) -> (user, None) or (None, reason). The user must be an active
# user who can open the obligation through the portfolio-updates API (the responsible RM, the
# RM's reporting manager, the designated Operations Manager, a clients.view_all_clients holder or
# an Operations redemption handler); a user who cannot is never notified: a single
# "pu.no_recipient" event is recorded for the stage instead. Visibility is not widened for them.
REDEMPTION_PORTFOLIO_OPS_MANAGER_EMAIL = env("REDEMPTION_PORTFOLIO_OPS_MANAGER_EMAIL", default="")
# Unable to Assess: the furthest follow-up date the RM may set, in calendar days from today (IST).
# A weekend or company-holiday date is moved to the next working day.
REDEMPTION_PORTFOLIO_UNABLE_MAX_DAYS = env.int("REDEMPTION_PORTFOLIO_UNABLE_MAX_DAYS", default=30)
REDEMPTION_PORTFOLIO_ESCALATION_RESOLVER = env(
    "REDEMPTION_PORTFOLIO_ESCALATION_RESOLVER",
    default="apps.redemptions.portfolio_reminders.default_escalation_recipient",
)

# N5 (27 Oct 2026). How HR's IAP decisions affect R12: "FILED", "EXCLUDE_REJECTED" or
# "VERIFIED_ONLY". P1 (owner instruction, 27 Oct 18:03): interim mode EXCLUDE_REJECTED - every
# qualifying filed session counts except one HR rejected; VERIFIED_ONLY is shown alongside as a
# read-only shadow comparison (KRA governance panel). Applies to calculations from now on; a
# finalized month is never recalculated.
IAP_R12_COUNTING = "EXCLUDE_REJECTED"
# P6 (owner decision, 27 Oct 2026, 20:47): EXCLUDE_REJECTED stays the interim mode. The
# VERIFIED_ONLY shadow is reviewed once November 2026's data is complete; target review date
# below (informational: shown to KRA reviewers, it never changes anything by itself). There is
# NO automatic switch. Changing IAP_R12_COUNTING needs Admin/Boss approval and a documented
# impact review, recorded in IAP_R12_MODE_APPROVAL in the same change; the system check crm.E012
# stops `manage.py check` and migrate when the active mode has no matching record. A new mode
# applies only to calculations after the change; finalized KRA months are never recalculated.
IAP_R12_REVIEW_DUE_ON = "2026-11-30"
IAP_R12_MODE_APPROVAL = {
    "mode": "EXCLUDE_REJECTED",
    "approved_by": "Owner instruction (P1, confirmed in P6)",
    "approved_on": "2026-10-27",
    "impact_review": "Interim mode; VERIFIED_ONLY runs as a read-only shadow until the review.",
}
# Workflow stages blocked until a client's KYC is COMPLETED (apps/clients/kyc_gate.py).
# Supported: "TRANSACTION_SUBMIT", "TRANSACTION_VERIFY", "PORTFOLIO_REVIEW_SUBMIT".
# P1 (owner instruction, 27 Oct 18:03): verification only, no override.
# K2 (owner approval, 28 Oct 2026; replaces "submission stays open"): new business may not be
# SUBMITTED either until the client's KYC is COMPLETED. Portfolio-review submission stays open
# (not approved for gating). No override exists.
KYC_GATE_STAGES = ["TRANSACTION_SUBMIT", "TRANSACTION_VERIFY"]

# N6 (27 Oct 2026; decision register N6-1): the RM Daily Action Center cards ("Awaiting first
# call", "My work"). Read-only. OFF by default: the endpoints answer 404 until this is enabled
# (the frontend has its own build flag, VITE_ACTION_CENTER, also off by default).
ACTION_CENTER_ENABLED = env.bool("ACTION_CENTER_ENABLED", default=False)

# Unread lead badge. On by default; "false" hides the badge and its endpoints (404).
LEAD_UNREAD_BADGE_ENABLED = env.bool("LEAD_UNREAD_BADGE_ENABLED", default=True)

# Who receives an Overdue escalation.
SLA_BOSS_RESOLVER = env(
    "SLA_BOSS_RESOLVER",
    default="apps.notifications.services.reporting_manager_of_assignee",
)

# Sessions and CSRF.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_HTTPONLY = False
CSRF_FAILURE_VIEW = "apps.core.views.csrf_failure"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.core.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.StandardPagination",
    "PAGE_SIZE": 25,
    "EXCEPTION_HANDLER": "apps.core.exceptions.exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
    # Login rate limits (security fix A-2): per client address and per submitted email.
    "DEFAULT_THROTTLE_RATES": {
        "login_ip": env("LOGIN_THROTTLE_IP_RATE", default="10/min"),
        "login_email": env("LOGIN_THROTTLE_EMAIL_RATE", default="20/hour"),
    },
}

# X-Forwarded-For hops added by OUR reverse proxies (0 = ignore the header). Security fix J-3.
TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", default=0)

SPECTACULAR_SETTINGS = {
    "TITLE": "CFS Operations Platform API",
    "DESCRIPTION": "Phase 1: authentication, roles, user management and audit log.",
    "VERSION": "1.0.0",
    "SCHEMA_PATH_PREFIX": "/api/v1",
    "COMPONENT_SPLIT_REQUEST": True,
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "ENUM_NAME_OVERRIDES": {
        "SlaClockKindEnum": "apps.sla.models.ClockKind",
        "RoleGrantRequestStatusEnum": "apps.accounts.models.RoleGrantRequest.Status",
        "VerificationRuleModeEnum": "apps.verification.models.RuleMode",  # P2 (27 Oct 2026)
        "NotificationKindEnum": "apps.notifications.models.NotificationKind",
        "TaskStatusEnum": "apps.tasks.models.TaskStatus",
        "OccurrenceStatusEnum": "apps.recurring.models.OccurrenceStatus",
        "CalendarDayKindEnum": "apps.calendars.models.DayKind",
        "OverdueCauseEnum": "apps.overdue.models.OverdueCause",
        "LeadCallOutcomeEnum": "apps.leads.models.CallOutcome",
        "LeadStageEnum": "apps.leads.models.LeadStage",
        "FrequencyEnum": "apps.recurring.models.Frequency",  # keeps the pre-18-Oct name
        "ClientChoiceKindEnum": "apps.clients.models.ChoiceKind",
        "ClientKycStatusEnum": "apps.clients.models.KycStatus",
        "PortfolioMetricEnum": "apps.clients.models.PortfolioMetric",
        "PortfolioMetricStateEnum": "apps.clients.models.MetricState",
        "PremiumFrequencyEnum": "apps.clients.models.PremiumFrequency",
        "PortfolioReviewStatusEnum": "apps.clients.models.ReviewStatus",
        "CrmMeetingModeEnum": "apps.crm.models.MeetingMode",
        # Insurance (friend-project integration): pinned names for its choice sets
        "InsuranceProspectStatusEnum": "apps.insurance.models.ProspectStatus",
        "InsuranceContactModeEnum": "apps.insurance.models.ContactMode",
        "InsuranceContactOutcomeEnum": "apps.insurance.models.ContactOutcome",
        "InsuranceFollowUpStatusEnum": "apps.insurance.models.FollowUpStatus",
        "InsurancePolicyStatusEnum": "apps.insurance.models.PolicyStatus",
        "InsuranceCallOutcomeEnum": "apps.insurance.models.CallOutcome",
        "RenewalCaseStatusEnum": "apps.insurance.models.RenewalCaseStatus",
        "RenewalFollowUpStatusEnum": "apps.insurance.models.RenewalFollowUpStatus",
        "OpportunityStageEnum": "apps.crm.models.OpportunityStage",
        "IapTypeEnum": "apps.crm.models.IapType",
        "IapStepEnum": "apps.crm.models.IapStep",
        "TransactionStatusEnum": "apps.crm.models.TransactionStatus",
        "IapDecisionEnum": "apps.crm.models.IapDecision",  # N5 (27 Oct 2026)
        "TransactionFrequencyEnum": "apps.crm.models.TransactionFrequency",
        "KpiBucketEnum": "apps.crm.models.KpiBucket",
        "IncentivePlanStatusEnum": "apps.incentives.models.PlanStatus",
        "IncentiveStatementStatusEnum": "apps.incentives.models.StatementStatus",
        "IncentiveSlabBasisEnum": "apps.incentives.models.SlabBasis",
        "LeaveLifecycleStatusEnum": "apps.leave.models.LifecycleStatus",
        "LeaveConsumptionEnum": "apps.leave.models.Consumption",
        "LeaveEntitlementMethodEnum": "apps.leave.models.EntitlementMethod",
        "LeaveLapseRuleEnum": "apps.leave.models.LapseRule",
    },
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
