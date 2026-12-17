"""Round 3 (WS-B, clients 0003): an APPROVED or REJECTED portfolio review cannot be changed in
the database; drafts and submitted reviews follow the normal workflow."""

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate()


def _review(client_for, rm_emp, client_obj):
    rm = client_for(rm_emp.user)
    review = rm.post(
        f"/api/v1/clients/{client_obj.pk}/reviews/",
        {"review_date": TODAY.isoformat(), "notes": "Q4"},
        format="json",
    ).json()
    # Release B (30 Oct 2026): a review without value changes says so explicitly.
    assert (
        rm.post(
            f"/api/v1/clients/reviews/{review['id']}/submit/",
            {"version": 1, "confirms_no_change": True},
            format="json",
        ).status_code
        == 200
    )
    return review["id"]


def _update(review_id, sql_set):
    with connection.cursor() as cur:
        cur.execute(f"UPDATE clients_portfolio_review SET {sql_set} WHERE id = %s", [review_id])
        return cur.rowcount


@pytest.mark.parametrize("decision", ["APPROVED", "REJECTED"])
def test_a_decided_review_is_frozen(client_for, rm_emp, client_obj, boss, decision):
    review_id = _review(client_for, rm_emp, client_obj)
    from apps.clients.tests.workflow import final_admin

    assert _update(review_id, "notes = 'edited while submitted'") == 1  # not decided yet
    if decision == "REJECTED":  # only a legacy RECOMMENDED review can still be rejected
        from apps.clients.models import PortfolioReview
        from apps.clients.tests.workflow import legacy_recommend

        legacy_recommend(PortfolioReview.objects.get(pk=review_id), final_admin())
    decided = client_for(final_admin()).post(
        f"/api/v1/clients/reviews/{review_id}/decide/",
        {"decision": decision, "remarks": "Checked", "version": 3 if decision == "REJECTED" else 2},
        format="json",
    )  # N3: the recommended review's version
    assert decided.status_code == 200, decided.content
    for change in (
        "status = 'SUBMITTED'",
        "decision_remarks = 'rewritten'",
        "review_date = review_date - 30",
    ):
        with pytest.raises(DatabaseError, match="decided portfolio review"), transaction.atomic():
            _update(review_id, change)
