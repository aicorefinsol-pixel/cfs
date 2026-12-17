"""Fixtures and builders of the Phase 2A snapshot tests. The builders go through the ORM, so every
snapshot creation and change first sets its OWN transaction-local actor and reason (context.py);
the database guards then do the rest. Nothing here selects real clients or touches real data."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection

from apps.accounts import roles
from apps.clients.models import Client
from apps.core.timeutils import now_ist
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.portfolio_changes.tests.conftest import (  # noqa: F401
    baseline_on,
    category,
    manager,
    new_product,
)
from apps.portfolio_holdings.context import content_actor, set_content_actor, set_context
from apps.portfolio_holdings.models import (
    BaselineSnapshot,
    PilotClient,
    SnapshotEvidence,
    SnapshotLine,
    SnapshotLineLot,
    SnapshotMandateLine,
)

TODAY = now_ist().date()
LONG_AGO = TODAY - timedelta(days=400)
YESTERDAY = TODAY - timedelta(days=1)


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, list(params))
        return cursor.fetchall() if cursor.description else None


def scalar(sql, params=()):
    return run(sql, params)[0][0]


# --- people ---------------------------------------------------------------------------------------


@pytest.fixture
def make_ops(make_user):
    """An Operations employee with an active login (a possible maker or verifier)."""

    def _make(email):
        user = make_user(roles.EMPLOYEE, email=email)
        EmployeeFactory(user=user, email=email, department=Department.objects.get(code="OPS"))
        return user

    return _make


@pytest.fixture
def maker(make_ops):
    return make_ops("holdings-maker@example.com")


@pytest.fixture
def verifier(make_ops):
    return make_ops("holdings-verifier@example.com")


@pytest.fixture
def other_ops(make_ops):
    return make_ops("holdings-other@example.com")


@pytest.fixture
def boss_admin(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="holdings-boss@example.com")


@pytest.fixture
def rm_client(make_user):
    """A client assigned to a Relationship Manager (clients are never created from fixtures of
    real data)."""
    rm_user = make_user(roles.RELATIONSHIP_MANAGER, email="holdings-rm@example.com")
    rm = EmployeeFactory(
        user=rm_user, email=rm_user.email, department=Department.objects.get(code="RM")
    )
    return Client.objects.create(
        client_code="PILOT-0001",
        name="Pilot Client One",
        mobile_raw="9000000001",
        mobile_normalized="9000000001",
        assigned_rm=rm,
        onboarded_at=now_ist(),
        created_by=rm_user,
    )


@pytest.fixture
def approver(make_user):
    return make_user(roles.ADMIN, email="holdings-approver@example.com")


@pytest.fixture
def pilot(rm_client, approver):
    """The client is on the pilot allow-list (test data only)."""
    PilotClient.objects.create(
        client=rm_client, approval_ref="TEST-APPROVAL-1", approved_by=approver
    )
    return rm_client


@pytest.fixture
def second_pilot(make_user, pilot, approver):
    rm_user = make_user(roles.RELATIONSHIP_MANAGER, email="holdings-rm2@example.com")
    rm = EmployeeFactory(
        user=rm_user, email=rm_user.email, department=Department.objects.get(code="RM")
    )
    client = Client.objects.create(
        client_code="PILOT-0002",
        name="Pilot Client Two",
        mobile_raw="9000000002",
        mobile_normalized="9000000002",
        assigned_rm=rm,
        onboarded_at=now_ist(),
        created_by=rm_user,
    )
    PilotClient.objects.create(client=client, approval_ref="TEST-APPROVAL-2", approved_by=approver)
    return client


@pytest.fixture
def second_client(make_user, rm_client):
    """A second client that is NOT on any pilot list (the pilot workflow was cancelled): the
    baseline path must work for it exactly as for any client."""
    rm_user = make_user(roles.RELATIONSHIP_MANAGER, email="holdings-rm3@example.com")
    rm = EmployeeFactory(
        user=rm_user, email=rm_user.email, department=Department.objects.get(code="RM")
    )
    return Client.objects.create(
        client_code="PLAIN-0002",
        name="Plain Client Two",
        mobile_raw="9000000004",
        mobile_normalized="9000000004",
        assigned_rm=rm,
        onboarded_at=now_ist(),
        created_by=rm_user,
    )


# --- products -------------------------------------------------------------------------------------


@pytest.fixture
def product(new_product):  # noqa: F811 (shared fixtures)
    return new_product()


@pytest.fixture
def product_b(new_product):  # noqa: F811
    return new_product(
        code="EXAMPLE_FUND_B", name="Example Fund B", provider="  Example   Asset  Mgmt "
    )


# --- builders -------------------------------------------------------------------------------------


def new_snapshot(maker, client, *, kind="INITIAL", supersedes=None, as_of=None, reason="Opened"):
    set_context(maker, reason)
    snapshot = BaselineSnapshot.objects.create(
        client=client,
        kind=kind,
        supersedes=supersedes,
        source_as_of_date=as_of or YESTERDAY,
        created_by=maker,
        updated_by=maker,
        last_reason="placeholder",
    )
    snapshot.refresh_from_db()
    return snapshot


def move(snapshot, actor, to, reason="Moved", **fields):
    """One state change with its own fresh actor and reason, as a bare UPDATE."""
    set_context(actor, reason)
    BaselineSnapshot.objects.filter(pk=snapshot.pk).update(
        status=to, version=snapshot.version + 1, **fields
    )
    snapshot.refresh_from_db()
    return snapshot


def add_line(
    snapshot,
    product,
    value="F-1001",
    *,
    kind="FOLIO",
    basis="UNITS",
    total_units=Decimal("30.0000"),
    reported=Decimal("1500.00"),
):
    if basis == "DISPLAY_VALUE":
        total_units = None
    line = SnapshotLine.objects.create(
        snapshot=snapshot,
        product=product,
        identifier_kind=kind,
        identifier_value=value,
        identifier_key=value.strip(),
        holding_basis=basis,
        reported_value=reported,
        total_units=total_units,
    )
    line.refresh_from_db()
    return line


def add_lot(line, no, units, value, *, state="FREE_CONFIRMED", until=None, acquired=LONG_AGO):
    lot = SnapshotLineLot.objects.create(
        line=line,
        lot_no=no,
        units=units,
        value=value,
        acquired_on=acquired,
        lock_in_state=state,
        lock_in_until=until,
    )
    lot.refresh_from_db()
    return lot


def add_mandate(snapshot, product, reference="MANDATE-0001", **over):
    values = {
        "provider_key": "placeholder",
        "mandate_reference": reference,
        "reference_key": reference.strip(),
        "amount": Decimal("5000.00"),
        "frequency_code": "M",
        "frequency_label": "Monthly (as supplied)",
        "start_date": LONG_AGO,
        "end_date": None,
        "source_status": "LIVE",
        "active_as_of_asserted": True,
        **over,
    }
    mandate = SnapshotMandateLine.objects.create(snapshot=snapshot, product=product, **values)
    mandate.refresh_from_db()
    return mandate


def add_evidence(
    actor,
    *,
    kind="STATEMENT",
    reference="Statement of 2026-11-01, page 3",
    supersedes=None,
    version=1,
    **target,
):
    """Evidence is authored by `actor`: the content author is set to the same person (the database
    requires the evidence author to be the content actor)."""
    with content_actor(actor):
        return SnapshotEvidence.objects.create(
            kind=kind,
            reference=reference,
            created_by=actor,
            supersedes=supersedes,
            version=version,
            **target,
        )


@pytest.fixture(autouse=True)
def _default_content_author(request):
    """The content guards fail closed without a content author (migration 0005). A test that uses
    the `maker` fixture writes content AS the maker unless it says otherwise (content_actor(...),
    or clear_content_actor() to test the refusal). Tests without a maker write no content."""
    if "maker" in request.fixturenames:
        maker = request.getfixturevalue("maker")
        # a transaction=True test has no atomic block: it sets the author itself through the
        # services
        if connection.in_atomic_block:
            set_content_actor(maker)
    yield


def complete_units_draft(maker, client, product, *, as_of=None):
    """A DRAFT that would pass every completeness check: one UNITS line, two lots (one free, one
    locked until a date), each with current evidence, and snapshot-level evidence."""
    snapshot = new_snapshot(maker, client, as_of=as_of)
    line = add_line(snapshot, product)
    free = add_lot(line, 1, Decimal("10.5000"), Decimal("600.00"))
    locked = add_lot(
        line,
        2,
        Decimal("19.5000"),
        Decimal("900.00"),
        state="LOCKED_UNTIL",
        until=TODAY + timedelta(days=365),
    )
    add_evidence(maker, lot=free)
    add_evidence(maker, lot=locked, kind="CUSTODIAN_RECORD", reference="Custodian letter 7")
    add_evidence(maker, snapshot=snapshot, reference="Source statement bundle")
    return snapshot, line, (free, locked)


def complete_product_draft(maker, client, product, *, as_of=None, reported=Decimal("1500.00")):
    """The simplified (Package 2) draft: ONE product-level line - a product, its identifier and an
    OPTIONAL amount - with its evidence. No units, no lots."""
    snapshot = new_snapshot(maker, client, as_of=as_of)
    line = add_line(snapshot, product, basis="DISPLAY_VALUE", reported=reported)
    add_evidence(maker, line=line)
    return snapshot, line


def settle():
    """Run the deferred constraint triggers now (a test transaction never COMMITs)."""
    run("SET CONSTRAINTS ALL IMMEDIATE")
    run("SET CONSTRAINTS ALL DEFERRED")


def submitted_product(maker, client, product, **kw):
    snapshot, line = complete_product_draft(maker, client, product, **kw)
    snapshot = move(snapshot, maker, "PENDING", "Submitted for verification")
    settle()
    return snapshot, line


def submitted(maker, client, product, **kw):
    snapshot, line, lots = complete_units_draft(maker, client, product, **kw)
    snapshot = move(snapshot, maker, "PENDING", "Submitted for verification")
    settle()
    return snapshot, line, lots
