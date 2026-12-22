"""Admin can use the read-only Relationship Manager filter in Lead Management."""

import pytest

from apps.leads import services

pytestmark = pytest.mark.django_db


def test_admin_can_filter_by_rm_without_gaining_assignment_permission(
    admin_client, dm, rm_emp, rm2_emp, make_lead
):
    first = make_lead(name="Assigned to Ravi", phone="9000000701")
    second = make_lead(name="Assigned to Rina", phone="9000000702")
    services.assign_lead(
        actor=dm, lead_id=first["id"], rm_id=rm_emp.pk, version=1
    )
    services.assign_lead(
        actor=dm, lead_id=second["id"], rm_id=rm2_emp.pk, version=1
    )

    options = admin_client.get("/api/v1/leads/assignable-rms/")
    assert options.status_code == 200, options.content
    option_ids = {row["id"] for row in options.json()}
    assert {rm_emp.pk, rm2_emp.pk} <= option_ids

    filtered = admin_client.get("/api/v1/leads/", {"assigned_rm": rm_emp.pk})
    assert filtered.status_code == 200, filtered.content
    assert [row["id"] for row in filtered.json()["results"]] == [first["id"]]

    # The Admin filter is read-only. The actual assign endpoint remains restricted.
    denied = admin_client.post(
        f"/api/v1/leads/{first['id']}/assign/",
        {"rm": rm2_emp.pk, "version": 2, "reason": ""},
        format="json",
    )
    assert denied.status_code == 403
