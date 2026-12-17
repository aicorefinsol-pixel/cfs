"""Builders for the quarterly Portfolio Review Completion tests. Everything is created through the
models with explicit instants (time_machine), so each boundary is exact."""

from datetime import datetime

import time_machine
from django.contrib.auth.models import Group

from apps.accounts import roles
from apps.accounts.tests.factories import UserFactory
from apps.clients.models import (
    Client,
    ClientAssignment,
    ClientEvent,
    DecisionAction,
    DecisionStage,
    PortfolioReview,
    PortfolioReviewDecision,
)
from apps.core.timeutils import IST
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

_counter = {"n": 0}


def ist(*parts, **kw):
    return datetime(*parts, tzinfo=IST, **kw)


def at(*parts):
    return time_machine.travel(ist(*parts), tick=False)


def make_rm(make_user, name="Ravi RM", email=None):
    _counter["n"] += 1
    email = email or f"rm{_counter['n']}@example.com"
    user = make_user(roles.RELATIONSHIP_MANAGER, email=email)
    return EmployeeFactory(
        user=user,
        full_name=name,
        email=email,
        department=Department.objects.get(code="RM"),
        date_of_joining=None,
    )


def make_admin(email=None):
    _counter["n"] += 1
    email = email or f"adm{_counter['n']}@example.com"
    user = UserFactory(email=email)
    user.groups.set(Group.objects.filter(name=roles.ADMIN))
    return user


def make_client(rm, onboarded, *, code=None, active=True, assign=True):
    """A client onboarded at `onboarded` and (by default) assigned to `rm` from that same
    instant."""
    _counter["n"] += 1
    code = code or f"PR{_counter['n']:06d}"[:12]
    client = Client.objects.create(
        client_code=code,
        name=f"Client {code}",
        mobile_raw=f"9{_counter['n']:09d}",
        mobile_normalized=f"9{_counter['n']:09d}",
        assigned_rm=rm,
        onboarded_at=onboarded,
        is_active=active,
        created_by=rm.user,
    )
    if assign:
        assign_at(client, rm, onboarded, close_previous=False)
    return client


def assign_at(client, rm, when, *, close_previous=True):
    """Write an assignment from `when` (ending the open one at the same instant)."""
    if close_previous:
        ClientAssignment.objects.filter(client=client, ended_at__isnull=True).update(ended_at=when)
    with time_machine.travel(when, tick=False):  # assigned_at is auto_now_add
        row = ClientAssignment.objects.create(client=client, rm=rm, assigned_by=rm.user)
    Client.objects.filter(pk=client.pk).update(assigned_rm=rm)
    return row


def set_active(client, active, when):
    """Record a deactivation / reactivation event at `when` (as the services do) and the state."""
    with time_machine.travel(when, tick=False):  # created_at is auto_now_add
        event = ClientEvent.objects.create(
            client=client,
            action="client.reactivated" if active else "client.deactivated",
            actor=client.created_by,
        )
    Client.objects.filter(pk=client.pk).update(is_active=active)
    return event


def review(
    client, status, *, decided_at=None, admin=None, review_date=None, decision=True, created_by=None
):
    """A review in `status`. An APPROVED one gets its ADMIN-stage APPROVE decision (decision=False
    leaves the decision row out, to prove the row is required)."""
    rm_user = created_by or client.created_by
    extra = {}
    if status != "DRAFT":
        extra.update(submitted_by=rm_user, submitted_at=decided_at or ist(2027, 1, 5, 10))
    if status in ("APPROVED", "REJECTED"):
        admin = admin or make_admin()
        extra.update(decided_by=admin, decided_at=decided_at, decision_remarks="ok")
    row = PortfolioReview.objects.create(
        client=client,
        review_date=review_date or (decided_at or ist(2027, 1, 5, 10)).date(),
        status=status,
        created_by=rm_user,
        **extra,
    )
    if status == "APPROVED" and decision:
        decide(row, DecisionAction.APPROVE, admin, when=decided_at)
    return row


def decide(row, action, admin, *, when=None, stage=DecisionStage.ADMIN):
    admin = admin or make_admin()
    kwargs = dict(
        review=row,
        stage=stage,
        action=action,
        actor=admin,
        comment="ok",
        recommendation="please correct" if action == DecisionAction.RETURN else "",
        observed_portfolio_version=1,
    )
    if when is None:
        return PortfolioReviewDecision.objects.create(**kwargs)
    with time_machine.travel(when, tick=False):  # decisions are append-only: set at creation
        return PortfolioReviewDecision.objects.create(**kwargs)
