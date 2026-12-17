"""Round 3 (WS-A, CAL-2): a missing company working window is reported as a clear 409
(code calendar_misconfigured) instead of a server error, on the RM dashboard and for the R10
KRA measurement. The window itself is not changed by anything here (it stays a calendar
setting; M-4 / M-28 decide its use)."""

import pytest
from django.utils import timezone

from apps.calendars.models import BusinessCalendar
from apps.calendars.services import CalendarError
from apps.core.errors import ConflictError

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


def test_the_rm_dashboard_answers_409_when_the_working_window_is_missing(
    client_for, rm_emp, assigned_lead
):
    assigned_lead()  # an assignment this month makes R10 need working time
    BusinessCalendar.objects.filter(code="COMPANY").update(work_start=None, work_end=None)
    response = client_for(rm_emp.user).get(
        f"/api/v1/crm/dashboard/me/?year={TODAY.year}&month={TODAY.month}"
    )
    assert response.status_code == 409, response.content  # Round 2: 500
    assert response.json()["code"] == "calendar_misconfigured"
    assert "working window" in response.json()["message"]


def test_calendar_error_is_still_caught_where_it_was():
    assert issubclass(CalendarError, ConflictError)  # an application error now
    with pytest.raises(CalendarError):  # the generator's `except CalendarError` still matches
        raise CalendarError("No working day within 60 days of 2026-12-01.")
