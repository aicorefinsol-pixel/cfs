"""Real concurrency for Insurance work. Committed data: same pattern as
apps/crm/tests/test_zz_transaction_intake_concurrency.py (flush, run, restore seeded data)."""

import pytest
from django.contrib.auth.models import Group

from apps.accounts import roles
from apps.crm.tests.intake_support import crm_verify, fresh, ordinary_submit
from apps.crm.tests.test_zz_transaction_intake_concurrency import (  # noqa: F401
    _person,
    _start_from_an_empty_database,
    make_rm_client,
    together,
)
from apps.insurance import work
from apps.insurance.models import InsuranceCrmLink, InsuranceWorkItem

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)


def _reviewer():
    user = _person("INS")
    user.groups.add(Group.objects.get(name=roles.INSURANCE))
    return fresh(user)


def _verified(rm_user, client, ref, checker):
    return crm_verify(checker, ordinary_submit(rm_user, client, ref, product="HEALTH_INS"))


def test_concurrent_job_runs_assign_each_item_once():
    rm_user, client = make_rm_client()
    checker = _person("INS")
    for n in range(3):
        _verified(rm_user, client, f"CJ-{n}", checker)  # nobody eligible yet
    reviewer = _reviewer()
    assert {i.assignee_id for i in InsuranceWorkItem.objects.all()} == {None}

    results = together([work.sweep, work.sweep])

    assert not [r for r in results if isinstance(r, Exception)], results
    items = list(InsuranceWorkItem.objects.all())
    assert len(items) == 3  # no backlog item is lost
    for item in items:
        assert item.status == "ASSIGNED"
        assert item.assignee.user_id == reviewer.pk  # one effective reviewer
        assert item.events.filter(event_type="ASSIGNED").count() == 1  # one assignment event
    # the second sweep must not report the same work as newly assigned
    assert sum(r["assigned"] for r in results) == 3, results
    assert sum(r["failed"] for r in results) == 0, results
    assert all(i.last_swept_at is not None for i in items)  # both ran over every item
    # the reviewer is told once (one summary a day), not once per sweep
    from apps.notifications.models import Notification

    assert Notification.objects.filter(recipient=reviewer, kind="INS_WORK").count() == 1


def test_a_second_sweep_after_the_first_changes_nothing():
    rm_user, client = make_rm_client()
    checker = _person("INS")
    _verified(rm_user, client, "CJ-X", checker)
    _reviewer()
    first = work.sweep()
    events = InsuranceWorkItem.objects.get().events.count()
    second = work.sweep()
    assert first["assigned"] == 1 and second["assigned"] == 0
    assert InsuranceWorkItem.objects.get().events.count() == events


def test_two_decisions_on_one_item_make_one_link():
    rm_user, client = make_rm_client()
    checker = _person("INS")
    reviewer = _reviewer()
    _verified(rm_user, client, "CD-1", checker)
    item = InsuranceWorkItem.objects.get()

    def decide():
        return work.create_record(actor=fresh(reviewer), item_id=item.pk, version=item.version)

    results = together([decide, decide])

    assert len([r for r in results if isinstance(r, Exception)]) == 1, results
    assert InsuranceCrmLink.objects.filter(status="ACTIVE").count() == 1


def test_revocation_and_new_business_for_the_same_pair_stay_consistent_over_rounds():
    """Revoking the link of one CRM client while that client's next business is verified: both
    complete (no deadlock, no lost operation), whichever runs first. Several rounds, because the
    original defect appeared only on some interleavings."""
    checker = _person("INS")
    reviewer = _reviewer()
    for round_no in range(4):
        rm_user, client = make_rm_client(phone=f"+91 9876 5{round_no:05d}")
        _verified(rm_user, client, f"CR-{round_no}-1", checker)
        first = InsuranceWorkItem.objects.get(cfs_client_id=client.pk)
        work.create_record(actor=fresh(reviewer), item_id=first.pk, version=first.version)
        link = InsuranceCrmLink.objects.get(work_item=first)
        pending = ordinary_submit(rm_user, client, f"CR-{round_no}-2", product="HEALTH_INS")

        results = together(
            [
                lambda link=link: work.revoke_link(
                    actor=fresh(reviewer), link_id=link.pk, reason="Wrong person"
                ),
                lambda pending=pending: crm_verify(checker, pending),
            ]
        )

        assert not [r for r in results if isinstance(r, Exception)], (round_no, results)
        link.refresh_from_db()
        assert link.status == "REVOKED"  # the revocation was not dropped
        pending.refresh_from_db()
        assert pending.status == "VERIFIED"  # nor the verification
        items = InsuranceWorkItem.objects.filter(cfs_client_id=client.pk)
        assert items.count() == 2
        for item in items:
            active = InsuranceCrmLink.objects.filter(work_item=item, status="ACTIVE").count()
            assert active <= 1  # never a duplicate active link
            assert (item.status == "VERIFIED") == (active == 1)  # status agrees with its link
        for active_link in InsuranceCrmLink.objects.filter(
            cfs_client_id=client.pk, status="ACTIVE", source_link__isnull=False
        ):
            assert active_link.source_link.status == "ACTIVE"
