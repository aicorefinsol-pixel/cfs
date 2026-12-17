"""Commit-time behaviour of the DEFERRED completeness constraint, for real: no SET CONSTRAINTS,
PostgreSQL itself refuses at COMMIT. A transaction test flushes every table afterwards (including
the seeded departments), so this file is kept apart: pytest-django runs transaction tests last,
and a reused test database must be recreated (--create-db) after a run that included it."""

import pytest
from django.db import DatabaseError, connection, transaction

from apps.portfolio_holdings.models import BaselineSnapshot
from apps.portfolio_holdings.tests.conftest import LONG_AGO, TODAY, YESTERDAY


@pytest.mark.django_db(transaction=True)
def test_the_deferred_completeness_check_fires_at_the_real_commit():
    """No SET CONSTRAINTS here: PostgreSQL itself refuses at COMMIT. The fixtures are created by
    hand because a transaction test starts from flushed tables."""
    from apps.accounts.tests.factories import UserFactory
    from apps.clients.models import Client
    from apps.core.timeutils import now_ist
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory
    from apps.portfolio_holdings.context import set_context
    from apps.portfolio_holdings.models import PilotClient

    ops, _ = Department.objects.get_or_create(code="OPS", defaults={"name": "Operations"})
    rm_dept, _ = Department.objects.get_or_create(code="RM", defaults={"name": "RM"})
    maker = UserFactory(email="commit-maker@example.com")
    EmployeeFactory(user=maker, email=maker.email, department=ops)
    rm_user = UserFactory(email="commit-rm@example.com")
    rm = EmployeeFactory(user=rm_user, email=rm_user.email, department=rm_dept)
    client = Client.objects.create(
        client_code="COMMIT-1",
        name="Commit",
        mobile_raw="9000000009",
        mobile_normalized="9000000009",
        assigned_rm=rm,
        onboarded_at=now_ist(),
        created_by=rm_user,
    )
    PilotClient.objects.create(client=client, approval_ref="T", approved_by=rm_user)

    with transaction.atomic():  # a draft is not checked: it commits
        set_context(maker, "Opened")
        snapshot = BaselineSnapshot.objects.create(
            client=client,
            kind="INITIAL",
            source_as_of_date=YESTERDAY,
            created_by=maker,
            updated_by=maker,
            last_reason="x",
        )
    with pytest.raises(DatabaseError, match="at least one line"):  # submitting an empty one is not
        with transaction.atomic():
            set_context(maker, "Submitted")
            BaselineSnapshot.objects.filter(pk=snapshot.pk).update(status="PENDING", version=2)
    assert BaselineSnapshot.objects.get(pk=snapshot.pk).status == "DRAFT"
    assert connection.vendor == "postgresql" and LONG_AGO < TODAY
