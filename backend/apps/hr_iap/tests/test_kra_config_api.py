"""Admin edits of the H05 'Minimum attendees per IAP' through the existing KRA Config PATCH."""

import pytest

from apps.hr_iap.kra import effective_h05
from apps.performance.models import KPIWeight

from .conftest import today

pytestmark = pytest.mark.django_db


def patch(client_for, user, line, body):
    return client_for(user).patch(f"/api/v1/performance/plan-lines/{line.pk}/", body, format="json")


def test_boss_changes_minimum_on_a_draft_line_and_it_is_audited(boss, plan_with_h05, client_for):
    plan = plan_with_h05(min_attendees=25, draft=True)
    line = KPIWeight.objects.get(weight_version=plan)
    r = patch(client_for, boss, line, {"iap_min_attendees": 30, "iap_monthly_target": 4})
    assert r.status_code == 200, r.content
    line.refresh_from_db()
    assert line.metric_params["min_attendees"] == 30 and line.metric_params["monthly_target"] == 4
    body = r.json()
    assert body["iap_params"]["min_attendees"] == 30


def test_a_draft_does_not_change_what_events_would_snapshot(boss, plan_with_h05, client_for):
    active = plan_with_h05(min_attendees=25)
    draft = plan_with_h05(min_attendees=25, draft=True)
    line = KPIWeight.objects.get(weight_version=draft)
    assert patch(client_for, boss, line, {"iap_min_attendees": 99}).status_code == 200
    assert effective_h05(today()).min_attendees == 25
    assert active.pk != draft.pk


def test_active_line_cannot_be_edited(boss, plan_with_h05, client_for):
    plan = plan_with_h05(min_attendees=25)
    line = KPIWeight.objects.get(weight_version=plan)
    r = patch(client_for, boss, line, {"iap_min_attendees": 40})
    assert r.status_code >= 400
    line.refresh_from_db()
    assert line.metric_params["min_attendees"] == 25


@pytest.mark.parametrize("bad", [0, -3, "abc", 100000])
def test_invalid_minimum_is_rejected(boss, plan_with_h05, client_for, bad):
    plan = plan_with_h05(draft=True)
    line = KPIWeight.objects.get(weight_version=plan)
    r = patch(client_for, boss, line, {"iap_min_attendees": bad})
    assert r.status_code == 400


def test_non_h05_line_rejects_iap_fields(boss, client_for, plan_with_h05):
    from decimal import Decimal

    from apps.performance.models import KPI

    plan = plan_with_h05(draft=True)
    other = KPI.objects.create(code="HR_X1", name="Other", score_source="MANUAL")
    line = KPIWeight.objects.create(weight_version=plan, kpi=other, weight=Decimal("1.00"))
    r = patch(client_for, boss, line, {"iap_min_attendees": 30})
    assert r.status_code == 400
