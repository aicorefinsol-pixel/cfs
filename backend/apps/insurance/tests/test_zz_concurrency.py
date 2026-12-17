"""Concurrent creates of the same name + type: the advisory lock makes the second one see the
first, so only one is saved without confirmation. transaction=True (real commits, two
connections). pytest-django runs transactional tests after the others, and a flush removes
migration-seeded rows, so this module creates what it needs itself."""

import threading

import pytest
from django.db import connection

from apps.insurance import services
from apps.insurance.errors import DuplicateProspectFound
from apps.insurance.models import InsuranceOption, OptionKind, Prospect


def _qualified_user(email):
    from django.contrib.auth.models import Group, Permission

    from apps.accounts import roles
    from apps.accounts.tests.factories import UserFactory
    from apps.org.models import Department
    from apps.org.tests.factories import EmployeeFactory

    group, _ = Group.objects.get_or_create(name=roles.INSURANCE)
    group.permissions.add(
        Permission.objects.get(content_type__app_label="insurance", codename="access_prospects")
    )
    department, _ = Department.objects.get_or_create(code="INS", defaults={"name": "Insurance"})
    user = UserFactory(email=email)
    user.groups.add(group)
    EmployeeFactory(user=user, email=email, department=department)
    return user


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_creates_of_the_same_prospect_save_only_one():
    # Assigned-only model: the duplicate review only looks at the caller's own prospects, so the
    # race is between two requests of the SAME user (a double submit / two browser tabs).
    first = _qualified_user("zz-ins1@example.com")
    second = first
    term = InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE, code="ZZ_TERM", label="Term"
    )
    source = InsuranceOption.objects.create(
        kind=OptionKind.SOURCE_CATEGORY, code="ZZ_REF", label="Referral"
    )
    data = {"name": "Kavita Sharma", "insurance_type": term.pk, "source_category": source.pk}
    barrier = threading.Barrier(2)
    outcomes = []

    def go(actor):
        try:
            barrier.wait(timeout=10)
            services.create_prospect(actor=actor, data=dict(data))
            outcomes.append("created")
        except DuplicateProspectFound:
            outcomes.append("duplicate")
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(u,)) for u in (first, second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(outcomes) == ["created", "duplicate"]
    assert Prospect.objects.filter(name_key="kavita sharma").count() == 1


@pytest.mark.django_db(transaction=True)
def test_two_users_creating_the_same_name_concurrently_do_not_see_each_other():
    """Isolation under concurrency: another user's prospect is never reported as a duplicate, so
    both saves succeed and each stays in its owner's scope."""
    first, second = _qualified_user("zz-ins3@example.com"), _qualified_user("zz-ins4@example.com")
    term = InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE, code="ZZ_TERM2", label="Term"
    )
    source = InsuranceOption.objects.create(
        kind=OptionKind.SOURCE_CATEGORY, code="ZZ_REF2", label="Referral"
    )
    data = {"name": "Meera Iyer", "insurance_type": term.pk, "source_category": source.pk}
    barrier = threading.Barrier(2)
    outcomes = []

    def go(actor):
        try:
            barrier.wait(timeout=10)
            services.create_prospect(actor=actor, data=dict(data))
            outcomes.append("created")
        except Exception as exc:  # noqa: BLE001 - surfaced in the assertion
            outcomes.append(repr(exc))
        finally:
            connection.close()

    threads = [threading.Thread(target=go, args=(u,)) for u in (first, second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert outcomes == ["created", "created"]
    assert Prospect.objects.filter(name_key="meera iyer").count() == 2
    for user in (first, second):
        assert (
            Prospect.objects.filter(responsible_employee__user=user, name_key="meera iyer").count()
            == 1
        )
