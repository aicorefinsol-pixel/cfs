from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

api_v1 = [
    path("", include("apps.core.api.urls")),
    path("", include("apps.accounts.api.urls")),
    path("", include("apps.audit.api.urls")),
    path("", include("apps.org.api.urls")),
    path("", include("apps.tasks.api.urls")),
    path("", include("apps.sla.api.urls")),
    path("", include("apps.notifications.api.urls")),
    path("", include("apps.calendars.api.urls")),
    path("", include("apps.recurring.api.urls")),
    path("", include("apps.command_center.api.urls")),
    path("", include("apps.performance.api.urls")),
    path("", include("apps.overdue.api.urls")),
    path("", include("apps.leads.api.urls")),
    path("", include("apps.clients.api.urls")),
    path("", include("apps.crm.api.urls")),
    path("", include("apps.employee_activity.api.urls")),  # Admin-only, read-only, no models
    path("", include("apps.incentives.api.urls")),
    path("", include("apps.action_center.api.urls")),  # N6: 404 unless ACTION_CENTER_ENABLED
    path("", include("apps.verification.api.urls")),  # P2: Admin verification rules
    path("", include("apps.redemptions.api.urls")),  # Redemption: 404 unless REDEMPTIONS_ENABLED
    path("", include("apps.leave.api.urls")),  # Leave Management phase 1: configuration only
    # Portfolio redesign: 404 unless PORTFOLIO_BASELINE_ENABLED
    path("", include("apps.portfolio_changes.api.urls")),
    # Portfolio Package 2: the client holdings read API (404 unless PORTFOLIO_BASELINE_ENABLED)
    path("", include("apps.portfolio_holdings.api.urls")),
    # Package 4: quarterly Portfolio Review Completion, read only (404 unless
    # PORTFOLIO_REVIEW_TRACKER_ENABLED)
    path("", include("apps.portfolio_review_kra.api.urls")),
    # Insurance: role-based and object-level (assigned records only); no feature flag
    path("", include("apps.insurance.api.urls")),
    # Common business sourcing (Dec 2026): any employee sources, source credited on verified
    # completion
    path("", include("apps.sourcing.api.urls")),
    # HR Performance (Dec 2026): HR submissions, Admin verification, Boss read-only history
    path("", include("apps.hr_performance.api.urls")),
    path("", include("apps.hr_iap.api.urls")),
    path("", include("apps.hr_hiring.api.urls")),
    path("", include("apps.lead_inbox.api.urls")),  # unread lead badge (own counts only)
]

urlpatterns = [
    path("api/v1/", include(api_v1)),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
]
