"""An intake accepted at the same moment as its month is finalized (real PostgreSQL, committed
data, one connection per worker): both succeed, and the finalized figures are those of the month
as it was reviewed."""
# ruff: noqa: F811  (the shared `people` fixture is imported, then requested by name)

import pytest
import time_machine

from apps.crm.models import BusinessTransaction
from apps.crm.tests.intake_support import department_member
from apps.crm.tests.test_zz_transaction_intake_concurrency import (  # noqa: F401
    _start_from_an_empty_database,
    together,
)
from apps.performance import review_services

from .test_kra_finalization_with_insurance_work import (
    _accept,
    _calc,
    _figures,
    _late_proposal,
    _prepared,
    _row,
)
from .test_rm_plan_end_to_end import ist, people  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


def test_acceptance_and_finalization_at_once_are_both_safe(people, make_user):
    txn, _ = _prepared(people)
    intake = _late_proposal(people, txn.client)
    hr = people["hr"]
    record = _row(_calc(people))
    record = review_services.submit(actor=hr, performance=record, version=record.version)
    under_review = _figures(record)
    reviewer = department_member(make_user, "INS", "race.intake@example.com")

    def finalize():
        return review_services.finalize(actor=hr, performance=_row(record), version=record.version)

    with time_machine.travel(ist(2027, 1, 6, 12, 0), tick=True):
        results = together([finalize, lambda: _accept(reviewer, intake)])

    assert not [r for r in results if isinstance(r, Exception)], results
    finalized = _row(record)
    assert finalized.status == "FINALIZED"
    assert _figures(finalized) == under_review
    assert under_review["scores"]["RM_R03"][0] == 24000
    late = BusinessTransaction.objects.get(external_ref="HI-KRA-LATE")
    assert late.status == "VERIFIED"
