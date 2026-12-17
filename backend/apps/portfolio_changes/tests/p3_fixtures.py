"""Shared fixtures and builders of the Package 3 tests (product-change workflow). Test data only."""

from decimal import Decimal

import pytest
from django.db import connection

from apps.accounts import roles
from apps.clients import portfolio as cp
from apps.core.timeutils import now_ist
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.portfolio_changes import operations, product_changes
from apps.portfolio_holdings.context import content_actor
from apps.portfolio_holdings.models import HoldingPosition
from apps.portfolio_holdings.tests.conftest import (  # noqa: F401 (fixtures)
    add_evidence,
    add_line,
    approver,
    boss_admin,
    category,
    make_ops,
    maker,
    manager,
    move,
    new_snapshot,
    other_ops,
    product,
    product_b,
    rm_client,
    second_client,
    settle,
    verifier,
)

TODAY = now_ist().date()


@pytest.fixture
def changes_on(settings):
    """BOTH Portfolio flags on (they are OFF everywhere else)."""
    settings.PORTFOLIO_BASELINE_ENABLED = True
    settings.PORTFOLIO_CHANGES_ENABLED = True
    return settings


@pytest.fixture
def rm_user(rm_client):  # noqa: F811
    return rm_client.assigned_rm.user


@pytest.fixture
def admin1(make_user):
    return make_user(roles.ADMIN, email="p3-admin1@example.com")


@pytest.fixture
def admin2(make_user):
    return make_user(roles.ADMIN, email="p3-admin2@example.com")


@pytest.fixture
def ops1(make_ops):  # noqa: F811
    return make_ops("p3-ops1@example.com")


@pytest.fixture
def ops2(make_ops):  # noqa: F811
    return make_ops("p3-ops2@example.com")


@pytest.fixture
def ops_admin(make_user):
    """An Admin who ALSO belongs to the OPS department (never eligible)."""
    user = make_user(roles.ADMIN, email="p3-ops-admin@example.com")
    EmployeeFactory(user=user, email=user.email, department=Department.objects.get(code="OPS"))
    return user


def verify_baseline(maker, verifier, snapshot):  # noqa: F811
    snapshot = move(snapshot, maker, "PENDING", "Submitted")
    settle()
    snapshot.refresh_from_db()
    move(snapshot, verifier, "VERIFIED", "Checked", verified_digest=snapshot.content_digest)
    settle()


@pytest.fixture
def holdings_client(rm_client, maker, verifier, product, product_b):  # noqa: F811
    """The client with a VERIFIED baseline: ABC fund 1,00,000; policy 20,00,000; loan 75,000; one
    account with NO amount. Returns (client, {name: position})."""
    snapshot = new_snapshot(maker, rm_client)
    for value, item, kind, amount in (
        ("F-1001", product, "FOLIO", Decimal("100000.00")),
        ("POL-1", product_b, "POLICY", Decimal("2000000.00")),
        ("LOAN-1", product_b, "LOAN", Decimal("75000.00")),
        ("ACC-9", product, "ACCOUNT", None),
    ):
        with content_actor(maker):
            line = add_line(
                snapshot, item, value, kind=kind, basis="DISPLAY_VALUE", reported=amount
            )
        add_evidence(maker, line=line)
    verify_baseline(maker, verifier, snapshot)
    positions = {p.identifier_value: p for p in HoldingPosition.objects.filter(client=rm_client)}
    return rm_client, positions


def section(area="LUMP_SUM", **over):
    base = {
        "area": area,
        "existing_position_id": None,
        "product_id": None,
        "manual_product_name": "",
        "category_id": None,
        "amount": None,
        "reason": "Better fit for the client's goal",
        "evidence_reference": "Meeting note 2026-11-10",
    }
    base.update(over)
    return base


def open_review(rm_user, client):
    review = cp.create_review(actor=rm_user, client_id=client.pk, review_date=TODAY)
    return review


def draft_and_submit(rm_user, review, sections, **kw):
    draft = review.revisions.filter(status="DRAFT").first()
    product_changes.save_draft(
        actor=rm_user, review_id=review.pk, revision_version=draft.version, sections=sections, **kw
    )
    review.refresh_from_db()
    product_changes.submit(actor=rm_user, review_id=review.pk, review_version=review.version)
    review.refresh_from_db()
    return review


def approved_review(rm_user, admin, client, sections):
    review = open_review(rm_user, client)
    review = draft_and_submit(rm_user, review, sections)
    product_changes.accept_all(
        actor=admin,
        review_id=review.pk,
        review_version=review.version,
        remarks="Approved as proposed",
    )
    review.refresh_from_db()
    return review


def execute(actor, task, **over):
    args = {
        "actor": actor,
        "task_id": task.pk,
        "version": task.version,
        "execution_date": TODAY,
        "closure": "",
        "executed_amount": None,
        "identifier_kind": "FOLIO",
        "identifier_value": "F-NEW-1",
        "evidence_reference": "Contract note 884",
        "remarks": "",
    }
    args.update(over)
    return operations.execute_task(**args)


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, list(params))
        return cursor.fetchall() if cursor.description else None
