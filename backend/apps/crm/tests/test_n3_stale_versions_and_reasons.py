"""N3 (27 Oct 2026): client writes that had only a row lock now also refuse a stale version (409,
nothing written), and a rejection without its reason is refused by the database itself (crm
0003, clients 0004), with a preflight that stops on existing bad rows instead of rewriting them."""

import importlib

import pytest
from django.apps import apps as django_apps
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.clients.models import Client, PortfolioReview
from apps.crm.models import BusinessTransaction

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


def _fresh(client):
    return Client.objects.get(pk=client.pk)


@pytest.mark.parametrize(
    "path, body",
    [
        ("reassign", {"reason": "Territory change"}),
        ("deactivate", {"reason": "Moved abroad"}),
        ("kyc", {"status": "COMPLETED", "completed_on": "2026-10-01"}),
    ],
)
def test_a_stale_client_version_is_refused_and_nothing_changes(
    path, body, client_obj, admin_client, rm2_emp, make_user, client_for
):
    if path == "reassign":
        body = {**body, "rm": rm2_emp.pk}
    if path == "kyc":  # K1 (28 Oct 2026): KYC is recorded by the Operations Team, not the Admin
        from apps.accounts import roles
        from apps.org.models import Department
        from apps.org.tests.factories import EmployeeFactory

        ops = make_user(roles.EMPLOYEE, email="ops-n3@example.com")
        EmployeeFactory(user=ops, email=ops.email, department=Department.objects.get(code="OPS"))
        admin_client = client_for(ops)
    before = _fresh(client_obj)
    stale = admin_client.post(
        f"/api/v1/clients/{client_obj.pk}/{path}/",
        {**body, "version": before.version + 5},
        format="json",
    )
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    after = _fresh(client_obj)
    assert (after.version, after.assigned_rm_id, after.is_active, after.kyc_status) == (
        before.version,
        before.assigned_rm_id,
        before.is_active,
        before.kyc_status,
    )
    ok = admin_client.post(
        f"/api/v1/clients/{client_obj.pk}/{path}/",
        {**body, "version": before.version},
        format="json",
    )
    assert ok.status_code == 200, ok.content
    assert ok.json()["version"] == before.version + 1


def test_a_missing_version_is_a_field_error(client_obj, admin_client):
    r = admin_client.post(
        f"/api/v1/clients/{client_obj.pk}/deactivate/", {"reason": "Moved abroad"}, format="json"
    )
    assert r.status_code == 400 and "version" in r.json()["fields"]
    assert _fresh(client_obj).is_active is True


def _submitted_review(client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    review = rm.post(
        f"/api/v1/clients/{client_obj.pk}/reviews/",
        {"review_date": TODAY.isoformat()},
        format="json",
    ).json()
    # Release B: a review that changes nothing says so explicitly.
    sub = rm.post(
        f"/api/v1/clients/reviews/{review['id']}/submit/",
        {"version": 1, "confirms_no_change": True},
        format="json",
    )
    assert sub.status_code == 200
    return sub.json()


def test_a_stale_review_decision_is_refused(client_for, rm_emp, client_obj):
    from apps.clients.tests.workflow import final_admin

    review = _submitted_review(client_for, rm_emp, client_obj)
    # Single-Admin workflow: the Admin accepts a submitted review directly.
    deciding = client_for(final_admin())
    stale = deciding.post(
        f"/api/v1/clients/reviews/{review['id']}/decide/",
        {"decision": "APPROVED", "remarks": "Fine", "version": review["version"] - 1},
        format="json",
    )
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    assert PortfolioReview.objects.get(pk=review["id"]).status == "SUBMITTED"
    ok = deciding.post(
        f"/api/v1/clients/reviews/{review['id']}/decide/",
        {"decision": "APPROVED", "remarks": "Fine", "version": review["version"]},
        format="json",
    )
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED"


def _transaction(client_obj, rm_emp):
    from apps.crm.models import ProductCategory

    return BusinessTransaction.objects.create(
        client=client_obj,
        rm=rm_emp,
        submitted_by=rm_emp.user,
        product_category=ProductCategory.objects.get(code="LUMPSUM_MF"),
        transaction_date=TODAY,
        amount=1000,
        annualized_amount=1000,
        frequency="ONE_TIME",
    )


def test_the_database_refuses_a_rejected_transaction_without_a_note(client_obj, rm_emp, mis):
    txn = _transaction(client_obj, rm_emp)
    with pytest.raises(IntegrityError), transaction.atomic():
        BusinessTransaction.objects.filter(pk=txn.pk).update(
            status="REJECTED", verified_by=mis, verified_at=timezone.now(), decision_note=""
        )
    BusinessTransaction.objects.filter(pk=txn.pk).update(
        status="REJECTED", verified_by=mis, verified_at=timezone.now(), decision_note="Duplicate"
    )
    assert BusinessTransaction.objects.get(pk=txn.pk).status == "REJECTED"


def test_the_database_refuses_a_rejected_review_without_remarks(
    client_for, rm_emp, client_obj, boss
):
    review = _submitted_review(client_for, rm_emp, client_obj)
    with pytest.raises(IntegrityError), transaction.atomic():
        PortfolioReview.objects.filter(pk=review["id"]).update(
            status="REJECTED", decided_by=boss, decided_at=timezone.now(), decision_remarks=""
        )


class _Counting:
    """Stands in for the historical model inside the migration's preflight: it records the
    filter it was given and reports one matching row."""

    def __init__(self):
        self.filters = []
        self.objects = self

    def filter(self, **kwargs):
        self.filters.append(kwargs)
        return self

    def count(self):
        return 1


@pytest.mark.parametrize(
    "module, model, expected_filter, message",
    [
        (
            "apps.crm.migrations.0003_rejection_reason_constraint",
            "BusinessTransaction",
            {"status": "REJECTED", "decision_note": ""},
            "1 rejected transaction",
        ),
        (
            "apps.clients.migrations.0004_rejection_reason_constraint",
            "PortfolioReview",
            {"status": "REJECTED", "decision_remarks": ""},
            "1 rejected portfolio review",
        ),
    ],
)
def test_the_preflight_stops_on_existing_bad_rows_without_writing(
    module, model, expected_filter, message
):
    fake = _Counting()

    class _Apps:
        def get_model(self, app_label, name):
            assert name == model
            return fake

    with pytest.raises(RuntimeError, match=message):
        importlib.import_module(module).preflight(_Apps(), None)
    assert fake.filters == [expected_filter]  # a read-only count; nothing else is called


def test_the_transaction_preflight_passes_on_clean_data():
    importlib.import_module("apps.crm.migrations.0003_rejection_reason_constraint").preflight(
        django_apps, None
    )


def test_the_review_preflight_passes_on_clean_data():
    importlib.import_module("apps.clients.migrations.0004_rejection_reason_constraint").preflight(
        django_apps, None
    )
