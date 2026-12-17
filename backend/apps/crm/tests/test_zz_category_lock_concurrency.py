"""A KPI-bucket change and a new intake for the same product, started at the same moment, are
serialized on the product row (crm.options.save_category and crm.transaction_intake.submit_intake).
Every round must end in exactly one of two consistent states:
  A. the intake was stored and the bucket stayed (the change was refused), or
  B. the bucket changed and the intake was validated against the NEW bucket (a one-time amount is
     not valid for a SIP bucket, so no intake was stored).
Never: a pending intake that was validated under a bucket the product no longer has."""

import uuid

import pytest
from django.utils import timezone

from apps.accounts import roles
from apps.core.errors import FieldValidationError
from apps.crm import options, transaction_intake
from apps.crm.models import ProductCategory, TransactionIntake

from .intake_support import fresh, restrict
from .test_zz_transaction_intake_concurrency import (  # noqa: F401
    _person,
    _start_from_an_empty_database,
    make_rm_client,
    together,
)

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
ROUNDS = 4


def _submit(actor, client, code, ref):
    return transaction_intake.submit_intake(
        actor=fresh(actor),
        client_id=client.pk,
        idempotency_key=str(uuid.uuid4()),
        product_category=code,
        transaction_date=timezone.localdate(),
        amount="25000.00",
        frequency="ONE_TIME",
        external_ref=ref,
    )


def test_a_bucket_change_and_a_new_intake_never_leave_a_stale_pending_intake():
    rm_user, client = make_rm_client()
    rm_user = restrict(rm_user, "direct")
    admin = _person("OPS", roles.ADMIN)
    seen = set()
    for n in range(ROUNDS):
        code = f"LOCK_RACE_{n}"
        category = ProductCategory.objects.create(code=code, name=code, kpi_bucket="LUMPSUM")

        results = together(
            [
                lambda code=code, n=n: _submit(rm_user, client, code, f"RACE-{n}"),
                lambda category=category: options.save_category(
                    actor=fresh(admin), category_id=category.pk, kpi_bucket="SIP"
                ),
            ]
        )

        bucket = ProductCategory.objects.get(pk=category.pk).kpi_bucket
        stored = TransactionIntake.objects.filter(product_category=category).count()
        errors = [r for r in results if isinstance(r, Exception)]
        if bucket == "LUMPSUM":  # A
            assert stored == 1 and [type(e) for e in errors] == [options.OptionInUse], results
            seen.add("A")
        else:  # B
            assert bucket == "SIP" and stored == 0, (bucket, stored, results)
            assert [type(e) for e in errors] == [FieldValidationError], results
            seen.add("B")
    assert seen  # at least one of the two orders happened


def test_a_change_made_before_the_intake_is_validated_against_the_new_bucket():
    rm_user, client = make_rm_client()
    rm_user = restrict(rm_user, "direct")
    admin = _person("OPS", roles.ADMIN)
    category = ProductCategory.objects.create(code="LOCK_SEQ", name="Seq", kpi_bucket="LUMPSUM")
    options.save_category(actor=fresh(admin), category_id=category.pk, kpi_bucket="SIP")
    with pytest.raises(FieldValidationError):  # a SIP is its MONTHLY instalment
        _submit(rm_user, client, "LOCK_SEQ", "SEQ-1")
    assert not TransactionIntake.objects.exists()
