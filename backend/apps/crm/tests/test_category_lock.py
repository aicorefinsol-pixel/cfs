"""A product's KPI bucket is fixed while an intake is PENDING and by any real transaction, and by
nothing else: a refused (NOT_ACCEPTED) intake creates nothing and fixes nothing; an accepted one
is protected through the transaction it created (crm.options.save_category)."""

import pytest

from apps.crm.models import BusinessTransaction, ProductCategory, TransactionIntake

from .intake_support import ordinary_submit, restrict
from .test_transaction_intake import (  # shared fixtures and helpers
    _accept,
    _pending,
    _refuse,
    client_kyc,
    ops,
    restricted_rm,
)

__all__ = [
    "client_kyc",
    "ops",
    "restricted_rm",
]

pytestmark = pytest.mark.django_db
CODE = "LOCK_TEST"


@pytest.fixture
def category(db):
    return ProductCategory.objects.create(code=CODE, name="Lock test", kpi_bucket="NONE")


def _patch(client_for, admin, category, **body):
    return client_for(admin).patch(
        f"/api/v1/crm/options/categories/{category.pk}/", body, format="json"
    )


def _fixed(response):
    assert response.status_code == 409, response.content
    assert response.json()["code"] == "option_in_use"
    assert response.json()["fields"] == {"kpi_bucket": ["Fixed: transactions use this category."]}


def _bucket(category):
    return ProductCategory.objects.get(pk=category.pk).kpi_bucket


def test_with_no_intake_and_no_transaction_the_bucket_can_change(client_for, admin_user, category):
    assert _patch(client_for, admin_user, category, kpi_bucket="LUMPSUM").status_code == 200
    assert _bucket(category) == "LUMPSUM"


def test_a_pending_intake_fixes_the_bucket_but_not_other_edits(
    client_for, admin_user, category, restricted_rm, client_kyc
):
    _pending(client_for, restricted_rm, client_kyc, product_category=CODE)
    _fixed(_patch(client_for, admin_user, category, kpi_bucket="LUMPSUM"))
    assert _bucket(category) == "NONE"
    # the same bucket, the name, the order and the active flag stay editable
    assert (
        _patch(client_for, admin_user, category, kpi_bucket="NONE", name="Renamed").status_code
        == 200
    )
    assert (
        _patch(client_for, admin_user, category, sort_order=9, is_active=False).status_code == 200
    )


def test_a_refused_intake_releases_its_lock(
    client_for, admin_user, category, restricted_rm, client_kyc, ops
):
    intake = _pending(client_for, restricted_rm, client_kyc, product_category=CODE)
    _fixed(_patch(client_for, admin_user, category, kpi_bucket="LUMPSUM"))
    assert _refuse(client_for, ops, intake).status_code == 200
    assert TransactionIntake.objects.get().status == "NOT_ACCEPTED"
    assert not BusinessTransaction.objects.exists()
    assert _patch(client_for, admin_user, category, kpi_bucket="LUMPSUM").status_code == 200
    assert _bucket(category) == "LUMPSUM"


def test_one_refused_intake_does_not_release_another_pending_one(
    client_for, admin_user, category, restricted_rm, client_kyc, ops
):
    first = _pending(
        client_for, restricted_rm, client_kyc, product_category=CODE, external_ref="A-1"
    )
    _pending(client_for, restricted_rm, client_kyc, product_category=CODE, external_ref="A-2")
    assert _refuse(client_for, ops, first).status_code == 200
    _fixed(_patch(client_for, admin_user, category, kpi_bucket="LUMPSUM"))
    assert _bucket(category) == "NONE"


def test_an_accepted_intake_keeps_the_bucket_fixed_through_its_transaction(
    client_for, admin_user, category, restricted_rm, client_kyc, ops
):
    intake = _pending(client_for, restricted_rm, client_kyc, product_category=CODE)
    response = _accept(client_for, ops, intake)
    assert response.status_code == 200, response.content
    assert TransactionIntake.objects.get().status == "ACCEPTED"
    assert BusinessTransaction.objects.filter(product_category=category).count() == 1
    _fixed(_patch(client_for, admin_user, category, kpi_bucket="LUMPSUM"))
    assert _bucket(category) == "NONE"


def test_a_refused_duplicate_does_not_lock_but_the_real_transaction_still_does(
    client_for, admin_user, category, client_kyc, ops, rm_emp
):
    ordinary_submit(rm_emp.user, client_kyc, "DUP-1", product=CODE)  # before the restriction
    restricted = restrict(rm_emp.user, "direct")
    intake = _pending(
        client_for, restricted, client_kyc, product_category=CODE, external_ref="DUP-1"
    )
    response = _accept(client_for, ops, intake)  # decided as a duplicate: nothing is created
    assert response.status_code == 200 and response.json()["status"] == "NOT_ACCEPTED"
    assert BusinessTransaction.objects.filter(product_category=category).count() == 1
    _fixed(_patch(client_for, admin_user, category, kpi_bucket="LUMPSUM"))  # the real one locks
