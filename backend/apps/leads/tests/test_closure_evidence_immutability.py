"""L-04 (18 Oct, round 2): the denial evidence of a closure request (D-12 / D-16) is immutable AT
THE ENFORCEMENT BOUNDARY - the PostgreSQL trigger leads_closure_guard installed by
leads/migrations/0005 - not only in the service. Raw SQL and ORM .update() both bypass the
service, so they are what is tested here. A legitimate decision (status + decision fields only)
still works, and the stored evidence is exactly what the RM submitted."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.leads.models import ClosureStatus, LeadClosureRequest

from .test_closure import EVIDENCE, ask, assign, decide, mine, version_of  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def pending(client_for, rm_emp, mine):  # noqa: F811
    response = ask(client_for(rm_emp.user), mine)
    assert response.status_code in (200, 201), response.content
    req = LeadClosureRequest.objects.get(lead_id=mine)
    assert (req.status, req.evidence_kind, req.evidence_ref) == (
        ClosureStatus.PENDING,
        EVIDENCE["evidence_kind"],
        EVIDENCE["evidence_ref"],
    )
    return req


def _refused(sql, params):
    with pytest.raises(DatabaseError) as exc, transaction.atomic(), connection.cursor() as cur:
        cur.execute(sql, params)
    return str(exc.value)


DECIDE = (
    "UPDATE leads_closure_request SET status = 'REJECTED', decided_by_id = %s, "
    "decided_at = now(), decision_note = 'reviewed', {extra} WHERE id = %s"
)


@pytest.mark.parametrize(
    "extra",
    [
        "evidence_ref = 'REC-TAMPERED'",
        "evidence_ref = ''",
        "evidence_kind = 'MESSAGE'",
        "denied_at = now() - interval '3 days'",
    ],
)
def test_a_decision_cannot_rewrite_the_submitted_evidence(pending, dm, extra):
    message = _refused(DECIDE.format(extra=extra), [dm.pk, pending.pk])
    assert "immutable" in message
    pending.refresh_from_db()
    assert (pending.status, pending.evidence_kind, pending.evidence_ref) == (
        ClosureStatus.PENDING,
        EVIDENCE["evidence_kind"],
        EVIDENCE["evidence_ref"],
    )


def test_an_orm_update_bypassing_the_service_is_refused_too(pending):
    with pytest.raises(DatabaseError), transaction.atomic():
        LeadClosureRequest.objects.filter(pk=pending.pk).update(evidence_ref="REC-ORM-EDIT")
    pending.refresh_from_db()
    assert pending.evidence_ref == EVIDENCE["evidence_ref"]


def test_after_the_decision_the_evidence_is_final(pending, client_for, dm, mine):  # noqa: F811
    r = decide(client_for(dm), mine, "REJECT", version_of(client_for, dm, mine), "keep working it")
    assert r.status_code == 200, r.content
    message = _refused(
        "UPDATE leads_closure_request SET evidence_ref = 'REC-LATER' WHERE id = %s", [pending.pk]
    )
    assert "final" in message
    pending.refresh_from_db()
    assert pending.status == ClosureStatus.REJECTED
    assert pending.evidence_ref == EVIDENCE["evidence_ref"]


def test_a_decision_that_leaves_the_evidence_alone_is_accepted(pending, dm):
    """Positive control: the guard refuses evidence changes, not decisions."""
    with connection.cursor() as cur:
        cur.execute(
            "UPDATE leads_closure_request SET status = 'REJECTED', decided_by_id = %s, "
            "decided_at = now(), decision_note = 'reviewed' WHERE id = %s",
            [dm.pk, pending.pk],
        )
    pending.refresh_from_db()
    assert pending.status == ClosureStatus.REJECTED
    assert pending.evidence_ref == EVIDENCE["evidence_ref"]


def test_a_closure_request_with_evidence_cannot_be_deleted(pending):
    assert "cannot be deleted" in _refused(
        "DELETE FROM leads_closure_request WHERE id = %s", [pending.pk]
    )
