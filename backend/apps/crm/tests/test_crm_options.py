"""R-06 (18 Oct, round 2): Admin management of the CRM option lists (crm.manage_crm_options).

GET/POST  /api/v1/crm/options/categories/          PATCH /api/v1/crm/options/categories/<id>/
GET/POST  /api/v1/crm/options/activity-kinds/      PATCH /api/v1/crm/options/activity-kinds/<id>/
The KPI bucket of a used category and the meeting / call flags of a used activity kind are
fixed (history is never re-classified); names, order and the active state always change;
retiring hides an option for NEW records only."""

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.crm.models import ActivityKind, ProductCategory

from .test_crm import _activity, _txn

pytestmark = pytest.mark.django_db
CATEGORIES = "/api/v1/crm/options/categories/"
KINDS = "/api/v1/crm/options/activity-kinds/"


@pytest.fixture
def admin(admin_user, client_for):
    return client_for(admin_user)


def test_admin_adds_a_category_and_a_kind(admin, client_for, rm_emp):
    created = admin.post(
        CATEGORIES, {"code": "nps", "name": "NPS", "kpi_bucket": "NONE"}, format="json"
    )
    assert created.status_code == 201, created.content
    assert created.json()["code"] == "NPS"
    assert (
        admin.post(CATEGORIES, {"code": "NPS", "name": "Again"}, format="json").status_code == 400
    )
    assert (
        admin.post(
            CATEGORIES, {"code": "BAD", "name": "Bad", "kpi_bucket": "GOLD"}, format="json"
        ).status_code
        == 400
    )
    kind = admin.post(
        KINDS, {"code": "seminar", "name": "Seminar", "is_meeting": True}, format="json"
    )
    assert kind.status_code == 201 and kind.json()["is_meeting"] is True
    both = admin.post(
        KINDS, {"code": "both", "name": "Both", "is_meeting": True, "is_call": True}, format="json"
    )
    assert both.status_code == 400
    # The RM's option list (crm/options/) offers the new active ones.
    options = client_for(rm_emp.user).get("/api/v1/crm/options/").json()
    assert "NPS" in [c["code"] for c in options["product_categories"]]
    assert AuditLog.objects.filter(action="crm.product_category_saved").count() == 1
    assert AuditLog.objects.filter(action="crm.activity_kind_saved").count() == 1


def test_an_unused_categorys_bucket_can_change_a_used_one_cannot(
    admin, client_for, rm_emp, client_obj
):
    unused = ProductCategory.objects.create(code="TEST_UNUSED", name="Unused", kpi_bucket="NONE")
    ok = admin.patch(f"{CATEGORIES}{unused.pk}/", {"kpi_bucket": "LUMPSUM"}, format="json")
    assert ok.status_code == 200 and ok.json()["kpi_bucket"] == "LUMPSUM"
    assert _txn(client_for(rm_emp.user), client_obj).status_code == 201  # uses LUMPSUM_MF
    used = ProductCategory.objects.get(code="LUMPSUM_MF")
    refused = admin.patch(f"{CATEGORIES}{used.pk}/", {"kpi_bucket": "NONE"}, format="json")
    assert refused.status_code == 409 and refused.json()["code"] == "option_in_use"
    used.refresh_from_db()
    assert used.kpi_bucket == "LUMPSUM"
    # The name and active state still change; the code never does.
    renamed = admin.patch(
        f"{CATEGORIES}{used.pk}/", {"name": "Lumpsum (MF)", "code": "X"}, format="json"
    )
    assert renamed.status_code == 200
    used.refresh_from_db()
    assert used.name == "Lumpsum (MF)" and used.code == "LUMPSUM_MF"


def test_a_used_kinds_meeting_and_call_flags_are_fixed(admin, client_for, rm_emp, client_obj):
    assert _activity(client_for(rm_emp.user), client_obj).status_code == 201  # PHONE_CALL
    call = ActivityKind.objects.get(code="PHONE_CALL")
    refused = admin.patch(f"{KINDS}{call.pk}/", {"is_call": False}, format="json")
    assert refused.status_code == 409
    call.refresh_from_db()
    assert call.is_call is True
    assert (
        admin.patch(
            f"{KINDS}{call.pk}/", {"name": "Phone call (client)"}, format="json"
        ).status_code
        == 200
    )


def test_retiring_hides_an_option_for_new_records_only(admin, client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    assert _txn(rm, client_obj).status_code == 201
    lumpsum = ProductCategory.objects.get(code="LUMPSUM_MF")
    assert (
        admin.patch(f"{CATEGORIES}{lumpsum.pk}/", {"is_active": False}, format="json").status_code
        == 200
    )
    offered = [c["code"] for c in rm.get("/api/v1/crm/options/").json()["product_categories"]]
    assert "LUMPSUM_MF" not in offered
    assert "LUMPSUM_MF" in [c["code"] for c in admin.get(CATEGORIES).json()]  # admin sees all
    refused = _txn(rm, client_obj, external_ref="FOLIO-2")
    assert refused.status_code == 400 and "product_category" in refused.json()["fields"]
    assert rm.get("/api/v1/crm/transactions/").json()["count"] == 1  # the old one is kept


def test_only_option_managers_change_the_lists(client_for, rm_emp, make_user):
    category = ProductCategory.objects.get(code="LUMPSUM_MF")
    for user in (
        rm_emp.user,
        make_user(roles.HR, email="hr@example.com"),
        make_user(roles.MIS_EXECUTIVE, email="mis2@example.com"),
    ):
        c = client_for(user)
        assert c.get(CATEGORIES).status_code == 403
        assert c.post(CATEGORIES, {"code": "X", "name": "X"}, format="json").status_code == 403
        assert (
            c.patch(f"{CATEGORIES}{category.pk}/", {"name": "Hacked"}, format="json").status_code
            == 403
        )
        assert c.post(KINDS, {"code": "X", "name": "X"}, format="json").status_code == 403
    category.refresh_from_db()
    assert category.name != "Hacked"
