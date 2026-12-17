"""Round 3 (WS-C, C6): POST / PATCH performance/kpis/ - who may write, validation, the
permanent code, and the lock on scoring fields once a KPI is used by an active plan.
Test-only."""

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.performance.models import KPI

from .test_rm_plan_end_to_end import _activate_rm_plan, people  # noqa: F401

pytestmark = pytest.mark.django_db
URL = "/api/v1/performance/kpis/"


def test_kpi_create_and_edit_through_the_api(client_for, make_user):
    hr = client_for(make_user(roles.HR, email="hr-kpi@example.com"))
    rm = client_for(make_user(roles.RELATIONSHIP_MANAGER, email="rm-kpi@example.com"))
    body = {"code": "OPS_NEW_KPI", "name": "New ops KPI", "unit": "COUNT", "direction": "HIGHER"}
    assert rm.post(URL, body, format="json").status_code == 403
    created = hr.post(URL, body, format="json")
    assert created.status_code == 201, created.content
    kpi = KPI.objects.get(code="OPS_NEW_KPI")
    assert kpi.kra_only and created.json()["code"] == "OPS_NEW_KPI"
    assert hr.post(URL, body, format="json").status_code == 409  # duplicate code
    bad = hr.post(URL, {**body, "code": "OPS_OTHER", "direction": "SIDEWAYS"}, format="json")
    assert bad.status_code == 400 and not KPI.objects.filter(code="OPS_OTHER").exists()
    assert hr.post(URL, {"name": "No code"}, format="json").status_code == 400
    detail = f"{URL}{kpi.pk}/"
    assert rm.patch(detail, {"description": "x"}, format="json").status_code == 403
    edited = hr.patch(
        detail, {"description": "Counted from the ops register", "code": "RENAMED"}, format="json"
    )
    assert edited.status_code == 200 and edited.json()["code"] == "OPS_NEW_KPI"  # permanent
    kpi.refresh_from_db()
    assert kpi.description == "Counted from the ops register" and kpi.code == "OPS_NEW_KPI"
    assert AuditLog.objects.filter(action__endswith="kpi_created", entity_id=str(kpi.pk)).exists()
    assert AuditLog.objects.filter(action__endswith="kpi_updated", entity_id=str(kpi.pk)).exists()
    assert (
        client_for(make_user(roles.HR, email="hr2-kpi@example.com"))
        .get(f"{URL}999999/")
        .status_code
        == 404
    )


def test_scoring_fields_lock_once_an_active_plan_uses_the_kpi(people, client_for):  # noqa: F811
    _activate_rm_plan(people)
    kpi = KPI.objects.get(code="RM_R01")
    hr = client_for(people["hr"])
    locked = hr.patch(f"{URL}{kpi.pk}/", {"direction": "LOWER"}, format="json")
    assert locked.status_code == 409, locked.content
    kpi.refresh_from_db()
    assert kpi.direction == "HIGHER"
    ok = hr.patch(f"{URL}{kpi.pk}/", {"description": "Clarified wording"}, format="json")
    assert ok.status_code == 200  # descriptive fields stay editable
