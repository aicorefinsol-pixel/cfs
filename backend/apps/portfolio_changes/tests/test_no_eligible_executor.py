"""Package 3 closure: an approved Operations task with no eligible OPS executor stays PENDING and
gets an
Admin-visible NO_ELIGIBLE_EXECUTOR escalation. The escalation is a signal only: it grants nobody
execution authority, never blocks the normal OPS path, and never bypasses the rebaseline
protection."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.core.errors import FieldValidationError
from apps.org.models import Employee
from apps.portfolio_changes import operations
from apps.portfolio_changes.errors import ChangesNotAllowed, ChangesStateError
from apps.portfolio_changes.models import PortfolioEscalation, TaskEvent
from apps.portfolio_changes.tests.p3_fixtures import *  # noqa: F401,F403
from apps.portfolio_changes.tests.p3_fixtures import execute, run
from apps.portfolio_changes.tests.test_rebaseline_safeguard import pending_rebaseline
from apps.portfolio_changes.tests.test_sip_and_loan_corrections import (  # noqa: F401
    sip_client,
    sip_task,
)
from apps.portfolio_holdings import services as holdings_services
from apps.portfolio_holdings.errors import BaselineStateError
from apps.portfolio_holdings.models import LedgerEntry

pytestmark = pytest.mark.django_db
API = "/api/v1"


def nobody_in_ops():
    Employee.objects.filter(department__code="OPS").update(is_active=False)


def ops_is_back():
    Employee.objects.filter(department__code="OPS").update(is_active=True)


def authority_snapshot():
    """Everything an escalation must never touch: group memberships, group permissions, user
    permissions."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT (SELECT count(*) FROM accounts_user_groups), (SELECT count(*) FROM "
            "auth_group_permissions), "
            "(SELECT count(*) FROM accounts_user_user_permissions), "
            "(SELECT coalesce(sum(user_id + group_id), 0) FROM accounts_user_groups)"
        )
        return cursor.fetchone()


@pytest.fixture
def stuck(changes_on, rm_user, admin1, ops1, ops2, sip_client, category, product):  # noqa: F811
    """An approved SIP task while NOBODY in OPS can execute it."""
    nobody_in_ops()
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    return task


def only_escalation(task):
    return task.escalations.get()


def test_no_eligible_executor_creates_one_escalation_and_the_task_stays_pending(stuck):
    escalation = only_escalation(stuck)
    stuck.refresh_from_db()
    assert escalation.status == "OPEN" and escalation.reason_code == "NO_ELIGIBLE_EXECUTOR"
    assert escalation.exec_review_id is None and escalation.task_id == stuck.pk
    assert (
        stuck.status == "PENDING" and stuck.executed_by_id is None
    )  # not discarded, cancelled or claimed
    assert not stuck.cancellation_requests.exists()
    assert operations.open_missing_escalations() == 0  # idempotent: still exactly one open
    assert stuck.escalations.filter(status="OPEN").count() == 1
    with (
        pytest.raises(DatabaseError),
        transaction.atomic(),
    ):  # the database allows one open escalation per task
        run(
            "INSERT INTO portfolio_changes_escalation (task_id, status, reason_code, opened_at, "
            "version) "
            "VALUES (%s, 'OPEN', 'NO_ELIGIBLE_EXECUTOR', now(), 1)",
            [stuck.pk],
        )


def test_no_escalation_is_opened_while_an_eligible_ops_employee_exists(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
    product,
):
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    assert not task.escalations.exists()
    assert operations.open_missing_escalations() == 0


def test_an_escalation_opens_later_when_the_last_eligible_executor_leaves(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
    product,
):
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    assert not task.escalations.exists()
    nobody_in_ops()
    assert operations.open_missing_escalations() == 1
    assert task.escalations.filter(status="OPEN", reason_code="NO_ELIGIBLE_EXECUTOR").count() == 1
    task.refresh_from_db()
    assert task.status == "PENDING"


def test_the_involved_reviewers_do_not_count_as_eligible_executors(
    changes_on,
    rm_user,
    admin1,
    ops1,
    sip_client,  # noqa: F811
    category,
    product,
):
    task = sip_task(rm_user, admin1, sip_client, category, product_id=product.pk)
    assert operations.eligible_executor_exists(task)
    Employee.objects.filter(department__code="OPS").exclude(user=ops1).update(is_active=False)
    assert operations.eligible_executor_exists(task)  # ops1 is not involved in the review
    # make ops1 the proposer's colleague in the review: an involved person is never an executor
    run("SET LOCAL session_replication_role = replica")
    run(
        "UPDATE clients_portfolio_review SET created_by_id = %s WHERE id = %s",
        [ops1.pk, task.portfolio_review_id],
    )
    run("SET LOCAL session_replication_role = origin")
    assert not operations.eligible_executor_exists(task)


def test_the_admin_monitors_the_escalation_and_the_boss_cannot(
    stuck, client_for, admin1, admin2, boss_admin, ops1
):
    escalation = only_escalation(stuck)
    listing = client_for(admin2).get(f"{API}/portfolio-escalations/?status=OPEN")
    assert listing.status_code == 200
    (item,) = [i for i in listing.json()["results"] if i["id"] == escalation.pk]
    assert item["kind"] == "EXECUTION" and item["reason_code"] == "NO_ELIGIBLE_EXECUTOR"
    assert item["task_id"] == stuck.pk and item["task_status"] == "PENDING"
    assert item["eligible_executor_exists"] is False
    assert item["can_resolve"] is False  # nothing to close while nobody can execute
    assert (
        client_for(admin1).get(f"{API}/portfolio-escalations/").status_code == 200
    )  # involved: may monitor
    assert client_for(boss_admin).get(f"{API}/portfolio-escalations/").status_code == 403
    assert client_for(ops1).get(f"{API}/portfolio-escalations/").status_code == 403
    detail = presenters_task(stuck, admin2)
    assert detail["escalation"]["reason_code"] == "NO_ELIGIBLE_EXECUTOR"


def presenters_task(task, user):
    from apps.portfolio_changes.api import presenters

    return presenters.task_detail(task, user)


def test_admin_and_boss_can_never_execute_claim_assign_or_review_and_the_escalation_grants_nothing(
    stuck, admin1, admin2, boss_admin, client_for
):
    escalation = only_escalation(stuck)
    for person in (admin1, admin2, boss_admin):
        assert not operations.can_execute(person) and not operations.can_execute_task(person, stuck)
        assert not operations.can_request_cancellation(person, stuck)
        with pytest.raises(ChangesNotAllowed):
            execute(person, stuck, identifier_value="F-ADM-1", executed_amount="100.00")
        with pytest.raises(ChangesNotAllowed):
            operations.request_cancellation(
                actor=person, task_id=stuck.pk, reason="No executor, so cancel it"
            )
        with pytest.raises(ChangesNotAllowed):
            operations.create_mandate_task(actor=person, task_id=stuck.pk, requirement_note="x")
        api = client_for(person)
        assert api.post(
            f"{API}/portfolio-tasks/{stuck.pk}/execute/", {"version": 1}, format="json"
        ).status_code in (400, 403)
        assert (
            api.get(f"{API}/portfolio-tasks/").status_code == 403
        )  # the Operations queue is not theirs
        for verb in ("claim", "assign", "review"):  # there is no such door at all
            assert (
                api.post(f"{API}/portfolio-tasks/{stuck.pk}/{verb}/", {}, format="json").status_code
                == 404
            )
    # the database refuses an Admin / Boss as the executor even through direct SQL
    for person in (admin1, admin2, boss_admin):
        with pytest.raises(DatabaseError), transaction.atomic():
            run(
                "UPDATE portfolio_changes_task SET status='EXECUTED', version=version+1, "
                "executed_by_id=%s, "
                "executed_at=now(), execution_date=current_date, identifier_kind='FOLIO', "
                "identifier_value='X', "
                "identifier_key='X', execution_evidence='E' WHERE id=%s",
                [person.pk, stuck.pk],
            )
    stuck.refresh_from_db()
    escalation.refresh_from_db()
    assert (stuck.status, stuck.executed_by_id, stuck.version) == ("PENDING", None, 1)
    assert escalation.status == "OPEN"


def test_the_escalation_stays_open_and_visible_until_an_eligible_executor_exists(stuck, admin2):
    escalation = only_escalation(stuck)
    with pytest.raises(ChangesStateError) as caught:
        operations.resolve_escalation(
            actor=admin2, escalation_id=escalation.pk, version=escalation.version, note="Seen"
        )
    assert "no eligible Operations employee" in str(caught.value)
    escalation.refresh_from_db()
    assert escalation.status == "OPEN" and escalation.resolved_by_id is None
    # the database allows a resolution only by an authorized, uninvolved Admin (the service adds
    # the eligibility rule)


def test_when_ops_is_back_the_normal_workflow_runs_and_the_resolution_changes_nothing_else(
    stuck,
    admin1,
    admin2,
    ops1,
    ops2,
    sip_client,  # noqa: F811
):
    escalation = only_escalation(stuck)
    before_authority = authority_snapshot()
    ledger = LedgerEntry.objects.count()
    ops_is_back()  # an eligible OPS employee becomes available
    assert operations.eligible_executor_exists(stuck) and operations.can_execute_task(ops1, stuck)
    for blocked in (admin1, ops1):  # the involved Admin / an OPS employee cannot close it
        with pytest.raises(ChangesNotAllowed):
            operations.resolve_escalation(
                actor=blocked, escalation_id=escalation.pk, version=1, note="x"
            )
    with pytest.raises(FieldValidationError):
        operations.resolve_escalation(
            actor=admin2, escalation_id=escalation.pk, version=1, note=" "
        )
    resolved = operations.resolve_escalation(
        actor=admin2,
        escalation_id=escalation.pk,
        version=escalation.version,
        note="OPS cover restored",
    )
    assert resolved.status == "RESOLVED" and resolved.resolved_by_id == admin2.pk
    stuck.refresh_from_db()
    # resolving changed neither the owner nor the execution state of the task, nor any holding
    assert (stuck.status, stuck.executed_by_id, stuck.executed_at, stuck.version) == (
        "PENDING",
        None,
        None,
        1,
    )
    assert LedgerEntry.objects.count() == ledger
    assert TaskEvent.objects.filter(task=stuck, action="ESCALATION_RESOLVED").exists()
    assert authority_snapshot() == before_authority  # no permission or membership change
    execute(
        ops2, stuck, identifier_value="F-SIP-ESC", executed_amount="500.00"
    )  # the normal OPS execution
    stuck.refresh_from_db()
    assert stuck.status == "EXECUTED" and stuck.executed_by_id == ops2.pk
    assert authority_snapshot() == before_authority


def test_an_escalation_left_open_does_not_block_the_normal_execution(stuck, ops1, admin2):
    escalation = only_escalation(stuck)
    ops_is_back()
    execute(ops1, stuck, identifier_value="F-SIP-ESC2", executed_amount="500.00")
    stuck.refresh_from_db()
    assert stuck.status == "EXECUTED" and stuck.executed_by_id == ops1.pk
    escalation.refresh_from_db()
    assert (
        escalation.status == "OPEN"
    )  # still there for the Admin; it can be closed (nothing is pending)
    operations.resolve_escalation(
        actor=admin2, escalation_id=escalation.pk, version=1, note="Executed by OPS"
    )
    escalation.refresh_from_db()
    assert escalation.status == "RESOLVED"


def test_the_rebaseline_stays_blocked_while_the_task_is_unresolved_whatever_the_escalation_says(
    stuck,
    admin2,
    ops1,
    maker,
    verifier,
    sip_client,  # noqa: F811
    product,
):
    escalation = only_escalation(stuck)
    ops_is_back()
    _, successor = pending_rebaseline(maker, sip_client, product)

    def try_verify():
        successor.refresh_from_db()
        return holdings_services.verify(
            actor=verifier,
            snapshot_id=successor.pk,
            version=successor.version,
            seen_digest=successor.content_digest,
            reason="Checked",
        )

    with pytest.raises(BaselineStateError):  # escalation open: blocked
        try_verify()
    operations.resolve_escalation(
        actor=admin2, escalation_id=escalation.pk, version=1, note="OPS cover restored"
    )
    with pytest.raises(
        BaselineStateError
    ):  # escalation resolved: STILL blocked, the task is unresolved
        try_verify()
    with pytest.raises(DatabaseError), transaction.atomic():  # and the database refuses it directly
        run("SET LOCAL session_replication_role = origin")
        from apps.portfolio_holdings.tests.conftest import move

        move(successor, verifier, "VERIFIED", "Checked", verified_digest=successor.content_digest)
    execute(ops1, stuck, identifier_value="F-SIP-ESC3", executed_amount="500.00")
    assert try_verify().status == "VERIFIED"  # only the real execution lifts it


def test_the_database_resolution_authority_for_a_task_escalation(
    stuck, admin1, admin2, boss_admin, ops1, rm_user
):
    escalation = only_escalation(stuck)
    sql = (
        "UPDATE portfolio_changes_escalation SET status='RESOLVED', resolved_by_id=%s, "
        "resolved_at=now(), "
        "resolution_note='Seen', version=version+1 WHERE id=%s"
    )
    for outsider in (
        ops1,
        rm_user,
        boss_admin,
        admin1,
    ):  # not Admin / a Boss holder / involved in the review
        with pytest.raises(DatabaseError), transaction.atomic():
            run(sql, [outsider.pk, escalation.pk])
    with (
        pytest.raises(DatabaseError) as caught,
        transaction.atomic(),
    ):  # Admin group without the permission
        run(
            "DELETE FROM auth_group_permissions WHERE permission_id IN (SELECT p.id FROM "
            "auth_permission p "
            "JOIN django_content_type ct ON ct.id = p.content_type_id "
            "WHERE ct.app_label = 'clients' AND p.codename = 'approve_portfolio_review')"
        )
        run(sql, [admin2.pk, escalation.pk])
    assert "approve_portfolio_review" in str(caught.value)
    with pytest.raises(DatabaseError), transaction.atomic():  # identity and target never change
        run(
            "UPDATE portfolio_changes_escalation SET reason_code = 'NO_ELIGIBLE_REVIEWER' WHERE "
            "id = %s",
            [escalation.pk],
        )
    with pytest.raises(DatabaseError), transaction.atomic():
        run("DELETE FROM portfolio_changes_escalation WHERE id = %s", [escalation.pk])
    with (
        transaction.atomic()
    ):  # the authorized, uninvolved Admin may resolve it, and that is all it does
        run(sql, [admin2.pk, escalation.pk])
    stuck.refresh_from_db()
    assert stuck.status == "PENDING" and stuck.executed_by_id is None


def test_the_escalation_kind_and_target_are_enforced_by_the_database(stuck):
    with (
        pytest.raises(DatabaseError),
        transaction.atomic(),
    ):  # an executor escalation never points at a review
        run(
            "INSERT INTO portfolio_changes_escalation (task_id, exec_review_id, status, "
            "reason_code, opened_at, version) "
            "VALUES (%s, 1, 'OPEN', 'NO_ELIGIBLE_EXECUTOR', now(), 1)",
            [stuck.pk],
        )
    with pytest.raises(DatabaseError), transaction.atomic():  # nor with the wrong code
        run(
            "INSERT INTO portfolio_changes_escalation (task_id, status, reason_code, opened_at, "
            "version) "
            "VALUES (%s, 'OPEN', 'NO_ELIGIBLE_REVIEWER', now(), 1)",
            [stuck.pk],
        )
    assert PortfolioEscalation.objects.filter(task=stuck).count() == 1
