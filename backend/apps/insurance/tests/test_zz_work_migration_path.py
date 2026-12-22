"""The real migration path of Insurance work on a PostgreSQL TEST database: from the schema before
insurance 0014 (0013) with CRM business already verified, forward to the current schema through
0014-0017, and back. Uses `migrate`, so it needs committed data: transaction=True with
serialized_rollback, starting from an empty database like the other *_concurrency tests. All values
are TEST values; only the disposable test database is touched.

Every test ends by migrating the whole project forward again in a `finally` (as in
leave/tests/test_requests_migration_db.py), so a failure never leaves a partly reversed schema."""

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.crm.models import BusinessTransaction
from apps.crm.tests.intake_support import fresh, ordinary_submit
from apps.crm.tests.test_zz_transaction_intake_concurrency import (  # noqa: F401
    _person,
    _start_from_an_empty_database,
    make_rm_client,
)
from apps.insurance import work
from apps.insurance.models import (
    InsuranceBusinessReceipt,
    InsuranceClient,
    InsuranceCrmLink,
    InsuranceWorkEvent,
    InsuranceWorkItem,
)
from apps.insurance.services import name_key
from apps.notifications.models import Notification

pytestmark = pytest.mark.django_db(transaction=True, serialized_rollback=True)
WORK_MIGRATIONS = (
    "0014_crm_identity_work",
    "0015_crm_identity_work_backfill",
    "0016_crm_link_reuse_and_access",
    "0017_work_sweep_cursor",
    "0018_merge_20261215_0851",  # joins Insurance work and CFS ONE
    # 19 Dec 2026: depends on 0018, so it is reversed with it (data-only, no-op reverse).
    "0019_insurance_type_set_health_general_life_other",
)
WORK_TABLES = ("insurance_work_item", "insurance_crm_link", "insurance_work_event")


def _back_to_before_insurance_work():
    """Reverse exactly the Insurance work branch (0014-0017) and the merge 0018 that joins it to the
    CFS ONE branch, and nothing else. `migrate insurance 0013` would also reverse CFS ONE (insurance
    0014-0016 of that branch) and everything built on it (sourcing, crm 0006_rm_pipeline onwards),
    which is not the schema "before Insurance work". One transaction, like a single `migrate` step
    on PostgreSQL: a refused reverse leaves nothing reversed, not even the no-op merge."""
    executor = MigrationExecutor(connection)
    graph = executor.loader.graph
    branch = {("insurance", name) for name in WORK_MIGRATIONS}
    order = []  # every node in dependency order
    for leaf in graph.leaf_nodes():
        order += [node for node in graph.forwards_plan(leaf) if node not in order]
    applied = executor.loader.applied_migrations
    nodes = [node for node in reversed(order) if node in branch and node in applied]
    plan = [(executor.loader.graph.nodes[node], True) for node in nodes]
    with transaction.atomic():
        executor.migrate([], plan=plan)


def unapplied():
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [(m.app_label, m.name) for m, _backwards in plan]


def tables():
    with connection.cursor() as cursor:
        cursor.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        return {row[0] for row in cursor.fetchall()}


@pytest.fixture(autouse=True)
def _restore_the_full_migration_state():
    assert unapplied() == []
    try:
        yield
    finally:
        call_command("migrate", verbosity=0)
        assert unapplied() == []
        assert set(WORK_TABLES) <= tables()


def _verify_directly(txn, checker):
    """Verified before the work module existed: no hook ran."""
    BusinessTransaction.objects.filter(pk=txn.pk).update(
        status="VERIFIED", verified_by=checker, verified_at=timezone.now(), evidence_ref="OLD"
    )


def _business_before_the_module():
    """Schema at 0013 plus CRM business: a verified Insurance record with no receipt, a verified
    one that an earlier release linked automatically, a pending one and a non-Insurance one."""
    _back_to_before_insurance_work()
    assert not (set(WORK_TABLES) & tables())
    rm_user, client = make_rm_client()
    checker = _person("INS")
    plain = ordinary_submit(rm_user, client, "OLD-1", product="HEALTH_INS")
    linked = ordinary_submit(rm_user, client, "OLD-2", product="LIFE_INS")
    ordinary_submit(rm_user, client, "OLD-3", product="HEALTH_INS")  # still pending
    other = ordinary_submit(rm_user, client, "OLD-4", product="LUMPSUM_MF", amount="1000")
    for txn in (plain, linked, other):
        _verify_directly(txn, checker)
    creator = _person("INS")
    record = InsuranceClient.objects.create(
        name="Concurrent Client",
        name_key=name_key("Concurrent Client"),
        mobile="90000 11111",  # not the CRM client's mobile: it must not block the new business
        mobile_key="9000011111",
        created_by=creator,
        updated_by=creator,
    )
    receipt = InsuranceBusinessReceipt.objects.create(
        client=record,
        referring_rm=rm_user.employee,
        received_on=timezone.localdate(),
        source_transaction=linked,
        created_by=creator,
        updated_by=creator,
    )
    return plain, linked, receipt


def _stored():
    return (
        list(
            InsuranceBusinessReceipt.objects.order_by("pk").values_list(
                "pk", "version", "client_id", "source_transaction_id"
            )
        ),
        list(BusinessTransaction.objects.order_by("pk").values_list("pk", "status", "version")),
        Notification.objects.count(),
    )


def test_forward_from_before_0014_creates_pending_work_and_changes_nothing_else():
    plain, linked, receipt = _business_before_the_module()
    before = _stored()

    call_command("migrate", verbosity=0)

    assert unapplied() == []
    items = {i.business_transaction_id: i for i in InsuranceWorkItem.objects.all()}
    assert set(items) == {plain.pk, linked.pk}  # nothing for the pending or non-Insurance record
    assert (items[plain.pk].kind, items[linked.pk].kind) == ("NEW_BUSINESS", "LEGACY_REVIEW")
    assert items[linked.pk].source_receipt_id == receipt.pk
    for item in items.values():  # nothing approved, linked, assigned or notified
        assert (item.status, item.assignee_id, item.attention) == ("PENDING", None, "")
    assert not InsuranceCrmLink.objects.exists()
    assert set(InsuranceWorkEvent.objects.values_list("event_type", flat=True)) == {"CREATED"}
    assert _stored() == before


def test_a_round_trip_with_no_link_recreates_the_same_pending_work():
    plain, linked, _ = _business_before_the_module()
    call_command("migrate", verbosity=0)
    first = sorted(InsuranceWorkItem.objects.values_list("business_transaction_id", "kind"))

    _back_to_before_insurance_work()  # nothing was verified: allowed
    assert not (set(WORK_TABLES) & tables())
    call_command("migrate", verbosity=0)

    assert sorted(InsuranceWorkItem.objects.values_list("business_transaction_id", "kind")) == first
    assert InsuranceBusinessReceipt.objects.count() == 1  # the earlier link is never deleted


def test_the_reverse_is_refused_once_an_identity_link_exists_and_loses_nothing():
    plain, _, _ = _business_before_the_module()
    call_command("migrate", verbosity=0)
    reviewer = _person("INS")
    from django.contrib.auth.models import Group

    from apps.accounts import roles

    reviewer.groups.set(Group.objects.filter(name__in=[roles.EMPLOYEE, roles.INSURANCE]))
    work.sweep()
    item = InsuranceWorkItem.objects.get(business_transaction=plain)
    assert item.assignee is not None
    work.create_record(actor=fresh(item.assignee.user), item_id=item.pk, version=item.version)
    links = InsuranceCrmLink.objects.count()
    assert links == 1

    with pytest.raises(RuntimeError, match="insurance 0017 reverse"):
        _back_to_before_insurance_work()

    assert unapplied() == []  # refused by the newest step: nothing was reversed at all
    assert InsuranceCrmLink.objects.count() == links  # the refusal changed nothing
    assert InsuranceWorkItem.objects.filter(business_transaction=plain).exists()
