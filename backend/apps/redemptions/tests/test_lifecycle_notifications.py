"""Package 9: lifecycle notifications and ids-only realtime signals.

The event-to-recipient matrix lives in `apps.redemptions.lifecycle`; these tests pin it. They
run the real services; the realtime publisher is replaced by a recorder (the socket stack itself
is covered by apps.realtime's tests), and `on_commit` callbacks run only where a test says so."""

import logging

import pytest
from django.db import transaction

from apps.notifications.models import Notification, NotificationKind
from apps.org.models import Department, Employee
from apps.org.tests.factories import EmployeeFactory
from apps.redemptions import executions as exec_services
from apps.redemptions import lifecycle, portfolio_updates, services
from apps.redemptions.models import PortfolioUpdateItem, PortfolioUpdateObligation
from apps.redemptions.tests.exec_helpers import rec, reject, verify, void
from apps.redemptions.tests.pu_helpers import (
    approve as admin_approve,
)
from apps.redemptions.tests.pu_helpers import at, draft_review, line, submit

pytestmark = pytest.mark.django_db
R, P = NotificationKind.REDEMPTION, NotificationKind.PORTFOLIO_UPDATE


@pytest.fixture(autouse=True)
def on(settings, open_recording):
    settings.REDEMPTIONS_ENABLED = True


@pytest.fixture
def published(monkeypatch):
    sent = []
    monkeypatch.setattr(
        lifecycle,
        "publish_to_user",
        lambda uid, event, data: sent.append((uid, event, data)) or True,
    )
    return sent


@pytest.fixture
def run(django_capture_on_commit_callbacks):
    def _run(fn, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            return fn(*args, **kwargs)

    return _run


@pytest.fixture
def outsiders(make_user):
    from apps.accounts import roles

    people = {}
    for name, dept in (("hr", "HR"), ("plain", "INS")):
        user = make_user(roles.EMPLOYEE, email=f"{name}-lifecycle@example.com")
        EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code=dept))
        people[name] = user
    return people


@pytest.fixture
def manager(make_user, rm_emp, rm2_emp):
    user = make_user(email="manager-lifecycle@example.com")
    employee = EmployeeFactory(
        user=user,
        email=user.email,
        full_name="Manager Mona",
        department=Department.objects.get(code="INS"),
    )
    Employee.objects.filter(pk__in=[rm_emp.pk, rm2_emp.pk]).update(reporting_manager=employee)
    return user


def notes(user, kind=None):
    qs = Notification.objects.filter(recipient=user)
    return list(qs.filter(kind=kind) if kind else qs)


def titles(user, kind=None):
    return [n.title for n in notes(user, kind)]


def create(rm_emp, kyc_client, actor=None):
    return services.create_request(
        actor=actor or rm_emp.user,
        client_id=kyc_client.pk,
        product_category="LUMPSUM_MF",
        requested_amount="100000",
    )


def approved(rm_emp, kyc_client, ops_a, run):
    req = run(create, rm_emp, kyc_client)
    return run(
        services.approve,
        actor=ops_a,
        request_id=req.pk,
        version=req.version,
        approved_amount="100000",
    )


# --- requests ------------------------------------------------------------------------------------


def test_a_request_from_an_rm_notifies_the_handlers_only(
    rm_emp, ops_a, ops_b, ops_c, rm2_emp, outsiders, kyc_client, run, published
):
    req = run(create, rm_emp, kyc_client)
    for handler in (ops_a, ops_b, ops_c):
        assert titles(handler, R) == [f"Redemption request #{req.pk} submitted"]
    for nobody in (rm_emp.user, rm2_emp.user, *outsiders.values()):
        assert notes(nobody) == []  # the actor and everyone without an interest
    body = notes(ops_a, R)[0].body
    assert "Waiting for Operations approval" in body and kyc_client.client_code in body


def test_a_request_recorded_by_operations_also_tells_the_frozen_rm(
    rm_emp, ops_a, ops_b, ops_c, kyc_client, run, published
):
    req = run(create, rm_emp, kyc_client, ops_a)
    assert titles(ops_a) == []  # the acting handler
    assert len(titles(ops_b, R)) == 1 and len(titles(ops_c, R)) == 1
    assert titles(rm_emp.user, R) == [f"Redemption request #{req.pk} submitted"]


def test_approval_return_rejection_resubmission_cancel_and_close_follow_the_matrix(
    rm_emp, ops_a, ops_b, ops_c, kyc_client, run, published
):
    req = approved(rm_emp, kyc_client, ops_a, run)
    n = req.pk
    assert titles(rm_emp.user, R) == [f"Redemption request #{n} approved"]  # initiator = RM: once
    assert f"Redemption request #{n} approved" in titles(ops_b, R)  # ready to record
    assert f"Redemption request #{n} approved" not in titles(ops_a, R)  # the actor
    run(services.cancel, actor=ops_a, request_id=n, version=req.version, reason="Client withdrew")
    assert f"Redemption request #{n} cancelled" in titles(rm_emp.user, R)
    assert f"Redemption request #{n} cancelled" in titles(ops_c, R)
    # returned -> resubmitted -> rejected
    second = run(create, rm_emp, kyc_client)
    returned = run(
        services.return_for_correction,
        actor=ops_a,
        request_id=second.pk,
        version=second.version,
        reason="Amount unclear",
    )
    assert titles(rm_emp.user, R)[0] == f"Redemption request #{second.pk} returned"
    assert all("returned" not in t for t in titles(ops_b))  # handlers are not told of a return
    again = run(
        services.resubmit,
        actor=rm_emp.user,
        request_id=second.pk,
        version=returned.version,
        requested_amount="80000",
    )
    assert titles(ops_b, R)[0] == f"Redemption request #{second.pk} resubmitted"
    run(
        services.reject,
        actor=ops_a,
        request_id=second.pk,
        version=again.version,
        reason="Not allowed",
    )
    assert titles(rm_emp.user, R)[0] == f"Redemption request #{second.pk} rejected"
    # closing an approved request
    third = approved(rm_emp, kyc_client, ops_a, run)
    run(
        services.close,
        actor=ops_a,
        request_id=third.pk,
        version=third.version,
        reason="Rest not needed",
    )
    assert titles(rm_emp.user, R)[0] == f"Redemption request #{third.pk} closed"
    assert all(
        "reason" not in n.body.lower() or "on the request" in n.body.lower()
        for n in Notification.objects.filter(kind=R)
    )  # no reason text is copied


# --- executions ----------------------------------------------------------------------------------


def test_execution_events_reach_the_right_people(
    rm_emp, ops_a, ops_b, ops_c, kyc_client, run, published
):
    req = approved(rm_emp, kyc_client, ops_a, run)
    n = req.pk
    ex = run(rec, ops_b, req, "40000", "UTR LN-1")
    assert f"Execution recorded for request #{n}" in titles(ops_a, R)
    assert f"Execution recorded for request #{n}" in titles(ops_c, R)
    assert f"Execution recorded for request #{n}" not in titles(ops_b, R)  # the recorder
    assert all("Execution" not in t for t in titles(rm_emp.user))  # the RM is not asked to verify
    ex = run(verify, ops_c, ex)
    assert f"Execution verified for request #{n}" in titles(ops_b, R)  # the recorder
    # the RM (initiator and responsible RM) gets the package-3 portfolio-update notice instead
    assert all("Execution verified" not in t for t in titles(rm_emp.user, R))
    assert any(t.startswith("Portfolio update needed") for t in titles(rm_emp.user, P))
    run(void, ops_a, ex)
    assert f"Execution voided for request #{n}" in titles(rm_emp.user, R)
    assert f"Execution voided for request #{n}" in titles(ops_b, R)  # recorder
    assert f"Execution voided for request #{n}" in titles(ops_c, R)  # verifier
    assert f"Execution voided for request #{n}" not in titles(ops_a, R)  # the voider
    ex2 = run(rec, ops_b, req, "20000", "UTR LN-2")
    run(reject, ops_c, ex2)
    assert f"Execution rejected for request #{n}" in titles(rm_emp.user, R)
    assert f"Execution rejected for request #{n}" in titles(ops_b, R)


def test_a_verified_execution_does_not_duplicate_the_package_3_notification(
    rm_emp, ops_a, ops_b, ops_c, kyc_client, run, published
):
    req = approved(rm_emp, kyc_client, ops_a, run)
    run(verify, ops_c, run(rec, ops_b, req, "40000", "UTR LN-3"))
    pu = notes(rm_emp.user, P)
    assert len(pu) == 1 and pu[0].dedup_key.startswith("pu:") and ":open:" in pu[0].dedup_key
    assert len(PortfolioUpdateItem.objects.all()) == 1


# --- portfolio-update lifecycle ------------------------------------------------------------------


def verified(rm_emp, kyc_client, ops, run, ref="UTR LN-9"):
    req = approved(rm_emp, kyc_client, ops[0], run)
    return run(verify, ops[2], run(rec, ops[1], req, "40000", ref))


def test_covering_unable_resume_and_resolution_notify_the_right_people(
    rm_emp, ops_a, ops_b, ops_c, admin_user, manager, kyc_client, run, published
):
    with at(0):
        ex = verified(rm_emp, kyc_client, (ops_a, ops_b, ops_c), run)
    item = PortfolioUpdateItem.objects.get(execution=ex)
    obligation = item.obligation
    before = len(notes(rm_emp.user, P))
    with at(0.5):  # the follow-up date must be after "today": judge it at the base instant
        run(
            portfolio_updates.record_unable,
            actor=rm_emp.user,
            obligation_id=obligation.pk,
            reason="Client abroad",
            next_followup_on=__import__("datetime").date(2026, 11, 25),
        )
    assert titles(manager, P) and "Unable to assess" in titles(manager, P)[0]
    assert len(notes(rm_emp.user, P)) == before  # the RM is the actor
    run(portfolio_updates.resume_assessment, actor=rm_emp.user, obligation_id=obligation.pk)
    assert "Assessment resumed" in titles(manager, P)[0]
    with at(1):
        review = draft_review(rm_emp.user, kyc_client, [(item, "Call note")], lines=[line()])
        run(submit, rm_emp.user, review)
    assert not any(t.startswith("Portfolio update covered") for t in titles(rm_emp.user, P))
    with at(2):
        run(admin_approve, review, admin_user)
    mine = titles(rm_emp.user, P)
    assert any(t.startswith("Portfolio update covered:") for t in mine)
    assert any(t.startswith("Portfolio update resolved:") for t in mine)
    assert titles(admin_user) == []  # the approving Admin is the actor
    assert not any(h for h in (titles(ops_a, P), titles(ops_b, P), titles(ops_c, P)))


def test_a_round_that_does_not_cover_tells_the_rm_what_is_still_open(
    rm_emp, ops_a, ops_b, ops_c, admin_user, kyc_client, run, published
):
    with at(0):  # submitted at the instant of the redemption: not strictly after it
        ex = verified(rm_emp, kyc_client, (ops_a, ops_b, ops_c), run)
        item = PortfolioUpdateItem.objects.get(execution=ex)
        review = draft_review(rm_emp.user, kyc_client, [(item, "Call note")], lines=[line()])
        run(submit, rm_emp.user, review)
    with at(1):
        run(admin_approve, review, admin_user)
    assert any(t.startswith("Portfolio update not covered") for t in titles(rm_emp.user, P))


def test_a_void_before_coverage_closes_the_update_and_a_reassignment_tells_the_old_rm(
    rm_emp, rm2_emp, ops_a, ops_b, ops_c, admin_user, kyc_client, run, published
):
    from apps.clients import services as client_services

    req = approved(rm_emp, kyc_client, ops_a, run)
    ex = run(verify, ops_c, run(rec, ops_b, req, "40000", "UTR LN-5"))
    run(
        client_services.reassign,
        actor=admin_user,
        client_id=kyc_client.pk,
        rm_id=rm2_emp.pk,
        reason="Territory change",
    )
    assert any(t.startswith("Portfolio update moved") for t in titles(rm_emp.user, P))
    assert any(t.startswith("Portfolio update now with you") for t in titles(rm2_emp.user, P))
    run(void, ops_a, ex)  # voided before any coverage: the update is closed
    assert any(t.startswith("Portfolio update closed") for t in titles(rm2_emp.user, P))
    assert not any(t.startswith("Portfolio update closed") for t in titles(rm_emp.user, P))
    # the frozen RM keeps hearing about the request; the new RM is not given it
    assert f"Execution voided for request #{req.pk}" in titles(rm_emp.user, R)
    assert titles(rm2_emp.user, R) == []


def test_declaring_and_withdrawing_send_a_signal_but_no_notification(
    rm_emp, ops_a, ops_b, ops_c, kyc_client, run, published
):
    with at(0):
        ex = verified(rm_emp, kyc_client, (ops_a, ops_b, ops_c), run)
        item = PortfolioUpdateItem.objects.get(execution=ex)
        review = draft_review(rm_emp.user, kyc_client)
        count = Notification.objects.count()
        published.clear()
        run(
            portfolio_updates.declare_items,
            actor=rm_emp.user,
            review_id=review.pk,
            declarations=[{"item": item.pk, "evidence_reference": "Call note"}],
        )
        run(
            portfolio_updates.withdraw_declaration,
            actor=rm_emp.user,
            review_id=review.pk,
            item_id=item.pk,
        )
    assert Notification.objects.count() == count
    assert [(uid, ev) for uid, ev, _ in published].count(
        (rm_emp.user.pk, "portfolio_update.changed")
    ) == 2


# --- integrity: idempotency, rollback, commit timing, failure -----------------------------------


def test_a_retried_notification_for_the_same_event_writes_nothing_new(
    rm_emp, ops_a, ops_b, kyc_client, run, published
):
    req = run(create, rm_emp, kyc_client)
    event = req.events.get()
    before = Notification.objects.count()
    run(lifecycle.request_event, req, rm_emp.user, "submitted", event)
    run(lifecycle.request_event, req, rm_emp.user, "submitted", event)
    assert Notification.objects.count() == before
    assert len({n.dedup_key for n in Notification.objects.all()}) == Notification.objects.count()


def test_a_rolled_back_transition_leaves_no_notification_and_no_signal(
    rm_emp, ops_a, kyc_client, django_capture_on_commit_callbacks, published
):
    before = Notification.objects.count()
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(RuntimeError), transaction.atomic():
            create(rm_emp, kyc_client)
            assert Notification.objects.count() > before  # written inside the transaction ...
            raise RuntimeError("roll back")
    assert Notification.objects.count() == before  # ... and gone with it
    assert published == []


def test_nothing_is_published_before_the_commit(
    rm_emp, ops_a, kyc_client, django_capture_on_commit_callbacks, published
):
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        create(rm_emp, kyc_client)
    assert callbacks and published == []  # queued, not sent
    for callback in callbacks:
        callback()
    assert published and all(ev == "redemption.changed" for _, ev, _ in published)


def test_a_failing_publication_never_undoes_the_committed_change(
    rm_emp, ops_a, ops_b, kyc_client, run, monkeypatch, caplog
):
    def boom(uid, event, data):
        raise OSError("channel layer down")

    monkeypatch.setattr(lifecycle, "publish_to_user", boom)
    with caplog.at_level(logging.WARNING, logger="apps.redemptions.lifecycle"):
        req = run(create, rm_emp, kyc_client)
        run(services.approve, actor=ops_a, request_id=req.pk, version=1, approved_amount="100000")
    req.refresh_from_db()
    assert req.status == "APPROVED"  # the business change committed
    assert titles(ops_b, R)  # and the persisted notification (the polling fallback) exists
    assert "was not published" in caplog.text
    monkeypatch.setattr(lifecycle, "publish_to_user", lambda *a: False)
    with caplog.at_level(logging.WARNING, logger="apps.redemptions.lifecycle"):
        run(create, rm_emp, kyc_client)
    assert "was not delivered" in caplog.text


# --- signals: recipients and privacy -------------------------------------------------------------


def test_signals_carry_ids_only_and_go_only_to_server_chosen_users(
    rm_emp, rm2_emp, ops_a, ops_b, ops_c, outsiders, kyc_client, run, published
):
    req = approved(rm_emp, kyc_client, ops_a, run)
    ex = run(rec, ops_b, req, "40000", "UTR LN-7")
    sent = {(uid, ev, tuple(sorted(data.items()))) for uid, ev, data in published}
    assert all(ev == "redemption.changed" for _, ev, _ in sent)
    allowed = {rm_emp.user.pk, ops_a.pk, ops_b.pk, ops_c.pk}
    assert {uid for uid, _, _ in sent} == allowed  # no other RM, HR or employee
    for _, _, data in sent:
        assert {k for k, _ in data} == {"request", "execution"}
    assert any(dict(d).get("execution") == ex.pk for _, _, d in sent)
    assert not ({rm2_emp.user.pk} | {u.pk for u in outsiders.values()}) & {u for u, _, _ in sent}


def test_notification_texts_hold_no_exception_reason_evidence_or_ids(
    rm_emp, ops_a, kyc_client, run, published
):
    req = run(create, rm_emp, kyc_client, ops_a)  # Operations raised it, so the same person
    # approving it is a recorded exception
    run(
        services.approve,
        actor=ops_a,
        request_id=req.pk,
        version=1,
        approved_amount="100000",
        exception_reason="Only Operations member on leave cover",
        exception_reference="Leave note 3 Nov",
    )
    ex = run(rec, ops_a, req, "40000", "UTR LN-8")
    run(
        exec_services.verify_execution,
        actor=ops_a,
        execution_id=ex.pk,
        version=1,
        exception_reason="Only Operations member on leave cover",
        exception_reference="Roster entry 4 Nov",
    )
    ours = Notification.objects.filter(dedup_key__regex=r"^(rq|ex):")
    assert ours.count() > 0
    text = " ".join(f"{n.title} {n.body}" for n in ours)
    for secret in (
        "leave cover",
        "Leave note",
        "Roster entry",
        "UTR LN-8",
        rm_emp.user.email,
        ops_a.email,
    ):
        assert secret not in text, secret
    assert "Rs 100,000.00" in text or "Rs 40,000.00" in text


def test_nothing_is_created_or_published_while_the_flag_is_off(
    settings, rm_emp, ops_a, ops_b, ops_c, kyc_client, run, published
):
    settings.REDEMPTIONS_ENABLED = False
    req = run(create, rm_emp, kyc_client)
    run(services.approve, actor=ops_a, request_id=req.pk, version=1, approved_amount="100000")
    run(verify, ops_c, run(rec, ops_b, req, "40000", "UTR LN-0"))
    assert not Notification.objects.filter(kind=R).exists()
    assert published == []
    assert PortfolioUpdateObligation.objects.count() == 1  # the business flow itself is unchanged


def test_inactive_users_are_never_notified(rm_emp, ops_a, ops_b, ops_c, kyc_client, run, published):
    ops_c.is_active = False
    ops_c.save(update_fields=["is_active"])
    run(create, rm_emp, kyc_client)
    assert notes(ops_c) == []
    assert ops_c.pk not in {uid for uid, _, _ in published}


def test_the_new_kind_is_listed_by_the_notifications_api(
    rm_emp, ops_a, kyc_client, run, published, client_for
):
    run(create, rm_emp, kyc_client)
    res = client_for(ops_a).get("/api/v1/notifications/")
    assert res.status_code == 200
    rows = res.json()["results"]
    assert rows and rows[0]["kind"] == "REDEMPTION" and rows[0]["title"].startswith("Redemption")
