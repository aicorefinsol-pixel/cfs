# ruff: noqa: F401, F811  (shared fixtures are imported, then requested by name)
"""Phase 4 Client Context: GET /api/v1/crm/activities/?client=&context=1.

The same scope as the activity list (an RM sees only the activities credited to them), a
context-sized row without notes, people met or location, and no query per corrected row."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.clients import services as client_services
from apps.crm.models import ActivityKind, Opportunity, ProductCategory, RmActivity

pytestmark = pytest.mark.django_db
URL = "/api/v1/crm/activities/"
SECRET = "Private free-text note about the family"


def _activity(
    client, emp, *, hours_ago=1, kind=None, purpose="Review", outcome="Agreed", corrects=None
):
    kind = kind or ActivityKind.objects.filter(is_meeting=True).first()
    return RmActivity.objects.create(
        rm=emp,
        client=client,
        kind=kind,
        mode="IN_PERSON",
        occurred_at=timezone.now() - timedelta(hours=hours_ago),
        logged_by=emp.user,
        purpose=purpose,
        outcome=outcome,
        people_met="Mrs Verma",
        location="Jaipur office",
        notes=SECRET,
        corrects=corrects,
    )


def test_the_context_row_has_no_free_text_notes(client_for, rm_emp, client_obj):
    _activity(client_obj, rm_emp)
    c = client_for(rm_emp.user)
    row = c.get(URL, {"client": client_obj.pk, "context": 1}).json()["results"][0]
    assert set(row) == {
        "id",
        "kind_name",
        "is_meeting",
        "mode",
        "occurred_at",
        "purpose",
        "outcome",
        "rm",
        "rm_name",
        "corrected",
    }
    assert row["purpose"] == "Review" and row["outcome"] == "Agreed"
    assert SECRET not in str(row) and "Mrs Verma" not in str(row)
    # the ordinary list is unchanged
    plain = c.get(URL, {"client": client_obj.pk}).json()["results"][0]
    assert plain["notes"] == SECRET and "people_met" in plain


def test_the_context_list_is_recent_first_and_limited_by_page_size(client_for, rm_emp, client_obj):
    for hours in (30, 20, 10, 1):
        _activity(client_obj, rm_emp, hours_ago=hours, purpose=f"P{hours}")
    body = (
        client_for(rm_emp.user)
        .get(URL, {"client": client_obj.pk, "context": 1, "page_size": 2})
        .json()
    )
    assert body["count"] == 4 and [r["purpose"] for r in body["results"]] == ["P1", "P10"]


def test_a_corrected_activity_is_flagged_without_an_extra_query_per_row(
    client_for, rm_emp, client_obj
):
    c = client_for(rm_emp.user)

    def queries(params):
        with CaptureQueriesContext(connection) as ctx:
            assert c.get(URL, {"client": client_obj.pk, **params}).status_code == 200
        return len(ctx)

    first = _activity(client_obj, rm_emp, hours_ago=5)
    _activity(client_obj, rm_emp, hours_ago=4, corrects=first)  # first is now corrected
    small_ctx, small_plain = queries({"context": 1}), queries({})
    for i in range(10):
        original = _activity(client_obj, rm_emp, hours_ago=3)
        if i % 2:
            _activity(client_obj, rm_emp, hours_ago=2, corrects=original)
    assert queries({"context": 1}) == small_ctx
    assert queries({}) == small_plain  # the corrected-relation N+1 is fixed for every caller
    rows = c.get(URL, {"client": client_obj.pk, "context": 1}).json()["results"]
    assert any(r["corrected"] for r in rows) and any(not r["corrected"] for r in rows)


def test_the_scope_is_unchanged_credited_rm_only_even_after_a_reassignment(
    client_for, rm_emp, rm2_emp, client_obj, admin_user
):
    _activity(client_obj, rm_emp, purpose="Before the move")
    client_services.reassign(
        actor=admin_user, client_id=client_obj.pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    _activity(client_obj, rm2_emp, purpose="After the move")
    params = {"client": client_obj.pk, "context": 1}
    new_rm = client_for(rm2_emp.user).get(URL, params).json()["results"]
    assert [r["purpose"] for r in new_rm] == ["After the move"]  # not widened
    old_rm = client_for(rm_emp.user).get(URL, params).json()["results"]
    assert [r["purpose"] for r in old_rm] == ["Before the move"]
    everyone = client_for(admin_user).get(URL, params).json()["results"]
    assert {r["purpose"] for r in everyone} == {"Before the move", "After the move"}


def test_an_rm_cannot_widen_the_context_to_another_rms_activities(
    client_for, rm_emp, rm2_emp, client_obj
):
    _activity(client_obj, rm_emp)
    other = client_for(rm2_emp.user)
    assert other.get(URL, {"client": client_obj.pk, "context": 1}).json()["count"] == 0
    assert other.get(URL, {"rm": rm_emp.pk, "context": 1}).json()["count"] == 0


def test_open_opportunities_keep_their_credited_scope(
    client_for, rm_emp, rm2_emp, client_obj, admin_user
):
    category = ProductCategory.objects.get(code="SIP")
    Opportunity.objects.create(
        rm=rm_emp, client=client_obj, product_category=category, created_by=rm_emp.user
    )
    Opportunity.objects.create(
        rm=rm_emp,
        client=client_obj,
        product_category=category,
        stage="WON",
        created_by=rm_emp.user,
        closed_at=timezone.now(),
    )
    client_services.reassign(
        actor=admin_user, client_id=client_obj.pk, rm_id=rm2_emp.pk, reason="Territory change"
    )
    params = {"client": client_obj.pk, "stage": "OPEN"}
    assert client_for(rm2_emp.user).get("/api/v1/crm/opportunities/", params).json()["count"] == 0
    assert client_for(rm_emp.user).get("/api/v1/crm/opportunities/", params).json()["count"] == 1
    assert client_for(admin_user).get("/api/v1/crm/opportunities/", params).json()["count"] == 1
