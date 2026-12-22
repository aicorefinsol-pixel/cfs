"""Dec 2026: Admin-only soft DELETE of a responsibility and the server-side name search.

Delete = the existing deactivation lifecycle plus a deleted marker. Nothing is removed (owners,
schedules, occurrences, tasks, audit all stay); the generator stops; non-Admin roles get 403 in the
BACKEND (hiding the button is not the control).
"""

from datetime import datetime

import pytest
import time_machine

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.org.models import Department
from apps.recurring import generator, services
from apps.recurring.models import (
    RecurringSchedule,
    Responsibility,
    ResponsibilityOwner,
    ScheduleOccurrence,
)
from apps.tasks.models import Task, TaskCategory

pytestmark = pytest.mark.django_db
RESP = "/api/v1/responsibilities/"


def _at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


@pytest.fixture
def feed(resp):
    return resp("FEED_UPLOAD")  # OPS


def _make(admin_user, code, name, dept="OPS"):
    return services.create_responsibility(
        actor=admin_user,
        code=code,
        name=name,
        department=Department.objects.get(code=dept),
        category=TaskCategory.objects.filter(is_active=True).first(),
    )


# --- Admin-only delete ----------------------------------------------------------------------------


def test_admin_deletes_softly_and_it_leaves_the_active_list(admin_client, feed):
    response = admin_client.delete(f"{RESP}{feed.pk}/")
    assert response.status_code == 200
    body = response.json()
    assert body["is_active"] is False and body["deleted_at"] is not None
    feed.refresh_from_db()
    assert feed.deleted_by is not None and feed.is_active is False
    active = admin_client.get(RESP, {"is_active": "true"}).json()
    assert feed.pk not in [r["id"] for r in active]
    # Dec 2026: a deleted responsibility no longer appears in normal lists or filters ...
    still = admin_client.get(RESP, {"is_active": "false"}).json()
    assert feed.pk not in [r["id"] for r in still]
    assert feed.pk not in [r["id"] for r in admin_client.get(RESP).json()]
    # ... but it is kept (only hidden): an explicit opt-in and the detail request still reach it.
    kept = admin_client.get(RESP, {"include_deleted": "true"}).json()
    assert feed.pk in [r["id"] for r in kept]
    assert admin_client.get(f"{RESP}{feed.pk}/").status_code == 200
    entry = AuditLog.objects.get(action="responsibility.deleted", entity_id=str(feed.pk))
    assert entry.actor_user_id is not None and entry.occurred_at is not None


def test_delete_is_idempotent_and_audited_once(admin_client, feed):
    assert admin_client.delete(f"{RESP}{feed.pk}/").status_code == 200
    assert admin_client.delete(f"{RESP}{feed.pk}/").status_code == 200
    assert (
        AuditLog.objects.filter(action="responsibility.deleted", entity_id=str(feed.pk)).count()
        == 1
    )


ROLE_CASES = [
    roles.EMPLOYEE,
    roles.HR,
    roles.OPERATIONS_MANAGER,
    roles.DIGITAL_MARKETING_EXECUTIVE,
    roles.RELATIONSHIP_MANAGER,
    roles.BOSS,
    roles.MIS_EXECUTIVE,
    roles.INSURANCE,
    roles.INSURANCE_MANAGER,
    roles.LOAN,
]


@pytest.mark.parametrize("role", ROLE_CASES)
def test_every_non_admin_role_is_denied_with_403(role, client_for, make_user, feed, staff):
    if role == roles.OPERATIONS_MANAGER:
        user, _ = staff(role, department="OPS")  # own department: visible, still refused
    else:
        user = make_user(role)
    response = client_for(user).delete(f"{RESP}{feed.pk}/")
    assert response.status_code == 403, role
    feed.refresh_from_db()
    assert feed.is_active is True and feed.deleted_at is None
    assert not AuditLog.objects.filter(action="responsibility.deleted").exists()


def test_anonymous_is_refused(api_client, feed):
    assert api_client.delete(f"{RESP}{feed.pk}/").status_code in (401, 403)


def test_serializer_exposes_can_delete_to_admin_only(admin_client, client_for, make_user, feed):
    assert (
        next(r for r in admin_client.get(RESP).json() if r["id"] == feed.pk)["can_delete"] is True
    )
    hr = client_for(make_user(roles.HR))
    assert next(r for r in hr.get(RESP).json() if r["id"] == feed.pk)["can_delete"] is False


def test_history_is_preserved_and_generation_stops(admin_client, ops, feed, own):
    own(feed, ops["rahul_emp"])
    with _at(2026, 10, 5, 10, 0):
        generator.generate_due_occurrences()
    before = {
        "owners": ResponsibilityOwner.objects.filter(responsibility=feed).count(),
        "schedules": list(RecurringSchedule.objects.filter(responsibility=feed).values()),
        "occurrences": ScheduleOccurrence.objects.filter(schedule__responsibility=feed).count(),
        "tasks": list(Task.objects.filter(responsibility=feed).values("id", "assigned_to_id")),
    }
    assert before["occurrences"] == 1 and len(before["tasks"]) == 1
    with _at(2026, 10, 5, 11, 0):
        assert admin_client.delete(f"{RESP}{feed.pk}/").status_code == 200
    for day in (6, 7, 8):
        with _at(2026, 10, day, 10, 30):
            generator.generate_due_occurrences()
    assert ResponsibilityOwner.objects.filter(responsibility=feed).count() == before["owners"]
    assert (
        list(RecurringSchedule.objects.filter(responsibility=feed).values()) == before["schedules"]
    )
    assert ScheduleOccurrence.objects.filter(schedule__responsibility=feed).count() == 1
    assert (
        list(Task.objects.filter(responsibility=feed).values("id", "assigned_to_id"))
        == before["tasks"]
    )
    assert Responsibility.objects.filter(pk=feed.pk).exists()  # never physically removed


def test_only_admin_may_reactivate_a_deleted_responsibility(
    admin_client, client_for, make_user, feed
):
    assert admin_client.delete(f"{RESP}{feed.pk}/").status_code == 200
    feed.refresh_from_db()
    hr = client_for(make_user(roles.HR))
    denied = hr.patch(
        f"{RESP}{feed.pk}/", {"version": feed.version, "is_active": True}, format="json"
    )
    assert denied.status_code == 403
    ok = admin_client.patch(
        f"{RESP}{feed.pk}/", {"version": feed.version, "is_active": True}, format="json"
    )
    assert ok.status_code == 200
    feed.refresh_from_db()
    assert feed.is_active is True and feed.deleted_at is None and feed.deleted_by is None


def test_service_refuses_non_admin_directly(make_user, feed):
    with pytest.raises(services.RecurringPermissionDenied):
        services.delete_responsibility(actor=make_user(roles.HR), responsibility=feed)


# --- Name filter ----------------------------------------------------------------------------------


@pytest.fixture
def many(admin_user):
    """32 'Quarterly review N' in OPS (every 4th inactive) + 3 in RM + 2 unrelated."""
    created = []
    for i in range(32):
        created.append(_make(admin_user, f"QR_OPS_{i:02d}", f"Quarterly review {i:02d}"))
    for i in range(3):
        created.append(_make(admin_user, f"QR_RM_{i}", f"Quarterly RM review {i}", dept="RM"))
    _make(admin_user, "ZZ_ONE", "Zebra filing")
    _make(admin_user, "ZZ_TWO", "Zulu filing")
    for i, r in enumerate(created[:32]):
        if i % 4 == 0:
            Responsibility.objects.filter(pk=r.pk).update(is_active=False)
    return created


def _ids(response):
    assert response.status_code == 200
    return [r["id"] for r in response.json()]


def test_search_covers_the_whole_set_beyond_25(admin_client, many):
    ids = _ids(admin_client.get(RESP, {"search": "quarterly"}))
    assert len(ids) == 35 and len(set(ids)) == 35  # more than one 25-row page, nothing cut off


def test_search_is_case_insensitive_trimmed_and_matches_code(admin_client, many):
    assert len(_ids(admin_client.get(RESP, {"search": "  QUARTERLY RM  "}))) == 3
    assert len(_ids(admin_client.get(RESP, {"search": "zz_t"}))) == 1


def test_clearing_the_search_restores_the_full_allowed_set(admin_client, many):
    full = set(_ids(admin_client.get(RESP)))
    assert set(_ids(admin_client.get(RESP, {"search": ""}))) == full
    assert set(_ids(admin_client.get(RESP, {"search": "   "}))) == full
    assert set(_ids(admin_client.get(RESP, {"search": "zebra"}))) < full


def test_search_combines_with_department_active_and_owner_filters(admin_client, many, own, ops):
    ops_dept = Department.objects.get(code="OPS").pk
    rm_dept = Department.objects.get(code="RM").pk
    assert len(_ids(admin_client.get(RESP, {"search": "quarterly", "department": rm_dept}))) == 3
    in_ops = _ids(admin_client.get(RESP, {"search": "quarterly", "department": ops_dept}))
    assert len(in_ops) == 32
    active = _ids(
        admin_client.get(RESP, {"search": "quarterly", "department": ops_dept, "is_active": "true"})
    )
    inactive = _ids(
        admin_client.get(
            RESP, {"search": "quarterly", "department": ops_dept, "is_active": "false"}
        )
    )
    assert len(active) == 24 and len(inactive) == 8 and not set(active) & set(inactive)
    own(many[1], ops["rahul_emp"])
    owned = _ids(admin_client.get(RESP, {"search": "quarterly", "owner": ops["rahul_emp"].pk}))
    assert owned == [many[1].pk]
    assert _ids(admin_client.get(RESP, {"search": "zebra", "owner": ops["rahul_emp"].pk})) == []


def test_search_never_widens_department_scope(client_for, staff, many):
    manager, _ = staff(roles.OPERATIONS_MANAGER, department="OPS")
    ids = _ids(client_for(manager).get(RESP, {"search": "quarterly"}))
    assert len(ids) == 32  # the 3 RM ones stay invisible to an OPS manager
    rm_names = Responsibility.objects.filter(pk__in=ids, department__code="RM")
    assert not rm_names.exists()


def test_bad_filter_values_are_rejected(admin_client):
    assert admin_client.get(RESP, {"department": "abc"}).status_code == 400
    assert admin_client.get(RESP, {"is_active": "maybe"}).status_code == 400


# --- Dec 2026: deleted responsibilities never appear in lists, searches or filters ---


def test_deleted_responsibility_is_left_out_of_every_list_search_and_filter(
    admin_client, feed, own, ops
):
    own(feed, ops["rahul_emp"])
    dept = feed.department_id
    before = {
        "plain": {},
        "search": {"search": "feed"},
        "department": {"department": dept},
        "owner": {"owner": ops["rahul_emp"].pk},
        "combined": {"search": "feed", "department": dept, "owner": ops["rahul_emp"].pk},
    }
    for name, params in before.items():
        assert feed.pk in _ids(admin_client.get(RESP, params)), name
    assert admin_client.delete(f"{RESP}{feed.pk}/").status_code == 200
    for name, params in before.items():
        assert feed.pk not in _ids(admin_client.get(RESP, params)), name
        assert feed.pk in _ids(admin_client.get(RESP, {**params, "include_deleted": "true"})), name
    # history is preserved: the row, its owner and its audit entry all still exist
    assert Responsibility.objects.filter(pk=feed.pk, deleted_at__isnull=False).exists()
    assert ResponsibilityOwner.objects.filter(responsibility=feed).exists()


def test_a_deleted_responsibility_cannot_be_assigned_again_but_can_be_restored(
    admin_client, feed, ops
):
    assert admin_client.delete(f"{RESP}{feed.pk}/").status_code == 200
    feed.refresh_from_db()
    owners = admin_client.post(
        f"{RESP}{feed.pk}/owners/",
        {"employee": ops["rahul_emp"].pk, "effective_from": "2026-12-20"},
        format="json",
    )
    assert owners.status_code in (400, 409, 422), owners.content  # inactive: blocked
    restored = admin_client.patch(
        f"{RESP}{feed.pk}/", {"version": feed.version, "is_active": True}, format="json"
    )
    assert restored.status_code == 200
    assert feed.pk in _ids(admin_client.get(RESP))  # back in the normal list after the restore
