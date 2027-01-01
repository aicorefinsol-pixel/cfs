"""Unread lead badge: who counts what, per-user read state, reassignment, events."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.utils import timezone

from apps.accounts import roles
from apps.lead_inbox import services, signals
from apps.lead_inbox.models import LeadReadReceipt
from apps.leads.models import Lead, LeadStage
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.sourcing.models import SourcedProspect

pytestmark = pytest.mark.django_db

SUMMARY = "/api/v1/lead-inbox/summary/"
SUBMIT = "/api/v1/sourcing/prospects/"


def dm_read(pk):
    return f"/api/v1/lead-inbox/dm/{pk}/read/"


def biz_read(pk):
    return f"/api/v1/lead-inbox/business/{pk}/read/"


@pytest.fixture
def member(make_user):
    counter = iter(range(1, 100))

    def _make(dept, held=(roles.EMPLOYEE,)):
        n = next(counter)
        user = make_user(*held, email=f"m{n}.{dept.lower()}@example.com")
        EmployeeFactory(
            user=user,
            email=user.email,
            department=Department.objects.get(code=dept),
            full_name=f"{dept} person {n}",
        )
        return user

    return _make


@pytest.fixture
def rm(member):
    return member("RM", held=(roles.RELATIONSHIP_MANAGER,))


@pytest.fixture
def rm2(member):
    return member("RM", held=(roles.RELATIONSHIP_MANAGER,))


@pytest.fixture
def marketing(make_user):
    user = make_user(email="dm@example.com")
    user.user_permissions.set(
        Permission.objects.filter(
            content_type__app_label="leads",
            codename__in=["create_lead", "assign_lead", "view_all_leads", "view_lead_source"],
        )
    )
    return user


@pytest.fixture
def dm_lead(client_for, marketing):
    counter = iter(range(10, 99))

    def _make(to=None):
        n = next(counter)
        api = client_for(marketing)
        r = api.post(
            "/api/v1/leads/",
            {
                "name": f"Lead {n}",
                "organization_name": "Verma Exports",
                "phone": f"+91 98765 432{n}",
                "source": "META_ADS",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        lead = Lead.objects.get(pk=r.json()["id"])
        if to is not None:
            assign(api, lead, to)
        lead.refresh_from_db()
        return lead

    return _make


def assign(api, lead, user):
    r = api.post(
        f"/api/v1/leads/{lead.pk}/assign/",
        {
            "version": Lead.objects.get(pk=lead.pk).version,
            "rm": user.employee.pk,
            "reason": "Workload balancing",
        },
        format="json",
    )
    assert r.status_code == 200, r.content


@pytest.fixture
def loan_lead(client_for):
    counter = iter(range(10, 99))

    def _make(source):
        n = next(counter)
        r = client_for(source).post(
            SUBMIT,
            {
                "product": "LOAN",
                "name": f"Borrower {n}",
                "organization_name": "Kapoor Textiles",
                "mobile": f"98290 111{n}",
                "estimated_value": "2500000",
                "details": "Home loan",
            },
            format="json",
        )
        assert r.status_code == 201, r.content
        return SourcedProspect.objects.get(pk=r.json()["id"])

    return _make


def get(client_for, user):
    r = client_for(user).get(SUMMARY)
    assert r.status_code == 200, r.content
    return r.json()


def test_rm_sees_only_own_marketing_leads_and_opening_marks_one(client_for, dm_lead, rm, rm2):
    first, second = dm_lead(to=rm), dm_lead(to=rm)
    other = dm_lead(to=rm2)
    assert get(client_for, rm)["dm_ids"] == [first.pk, second.pk]

    # reading the lists marks nothing
    assert client_for(rm).get("/api/v1/my-leads/").status_code == 200
    assert client_for(rm).get(f"/api/v1/my-leads/{first.pk}/").status_code == 200
    assert get(client_for, rm)["dm"] == 2

    assert client_for(rm).post(dm_read(first.pk)).status_code == 204
    assert client_for(rm).post(dm_read(first.pk)).status_code == 204  # idempotent
    assert get(client_for, rm)["dm_ids"] == [second.pk]
    assert get(client_for, rm2)["dm_ids"] == [other.pk]
    assert LeadReadReceipt.objects.count() == 1


def test_inaccessible_lead_cannot_be_marked(client_for, dm_lead, loan_lead, member, rm, rm2):
    lead = dm_lead(to=rm)
    assert client_for(rm2).post(dm_read(lead.pk)).status_code == 404
    assert client_for(member("HR")).post(dm_read(lead.pk)).status_code == 403
    prospect = loan_lead(member("RM"))
    assert client_for(member("HR")).post(biz_read(prospect.pk)).status_code == 404
    assert LeadReadReceipt.objects.count() == 0


def test_reassignment_moves_the_unread_lead_and_flags_it_again(
    client_for, dm_lead, marketing, rm, rm2
):
    lead = dm_lead(to=rm)
    client_for(rm).post(dm_read(lead.pk))
    assign(client_for(marketing), lead, rm2)
    assert get(client_for, rm)["total"] == 0
    assert get(client_for, rm2)["dm_ids"] == [lead.pk]
    client_for(rm2).post(dm_read(lead.pk))
    assign(client_for(marketing), lead, rm)  # back again: new to rm once more
    assert get(client_for, rm)["dm_ids"] == [lead.pk]


@pytest.mark.parametrize("stage", [LeadStage.CLOSED, LeadStage.CONVERTED])
def test_closed_and_converted_marketing_leads_are_not_counted(dm_lead, rm, stage):
    lead = dm_lead(to=rm)
    Lead.objects.filter(pk=lead.pk).update(stage=stage)  # one way: the database forbids reopening
    assert services.summary(rm)["total"] == 0


def test_queue_counts_for_processing_department_and_admin_only(
    client_for, loan_lead, member, admin_user
):
    source = member("HR")
    loan_a, loan_b, ops = member("LOAN"), member("LOAN"), member("OPS")
    lead = loan_lead(source)
    assert get(client_for, loan_a)["business_ids"] == [lead.pk]
    assert get(client_for, loan_b)["business_ids"] == [lead.pk]
    assert get(client_for, admin_user)["business_ids"] == [lead.pk]
    assert get(client_for, ops)["total"] == 0
    assert get(client_for, source)["total"] == 0  # "Sent by me" is not counted

    # read state is per user
    assert client_for(loan_a).post(biz_read(lead.pk)).status_code == 204
    assert get(client_for, loan_a)["total"] == 0
    assert get(client_for, loan_b)["total"] == 1
    assert get(client_for, admin_user)["total"] == 1


def test_claiming_a_read_lead_keeps_it_read_and_removes_it_from_colleagues(
    client_for, loan_lead, member
):
    claimer, colleague = member("LOAN"), member("LOAN")
    lead = loan_lead(member("HR"))
    client_for(claimer).post(biz_read(lead.pk))
    r = client_for(claimer).post(
        f"{SUBMIT}{lead.pk}/assign/", {"version": lead.version, "claim": True}, format="json"
    )
    assert r.status_code == 200, r.content
    assert get(client_for, claimer)["total"] == 0
    assert get(client_for, colleague)["total"] == 0


def test_assignment_by_someone_else_after_reading_flags_again(
    client_for, loan_lead, member, admin_user
):
    processor = member("LOAN")
    lead = loan_lead(member("HR"))
    client_for(processor).post(biz_read(lead.pk))
    r = client_for(admin_user).post(
        f"{SUBMIT}{lead.pk}/assign/",
        {"version": lead.version, "employee": processor.employee.pk},
        format="json",
    )
    assert r.status_code == 200, r.content
    assert get(client_for, processor)["business_ids"] == [lead.pk]


def test_existing_leads_start_unread_and_closed_ones_do_not(loan_lead, member, admin_user):
    lead = loan_lead(member("HR"))
    SourcedProspect.objects.filter(pk=lead.pk).update(
        created_at=timezone.now() - timedelta(days=400)
    )
    assert services.summary(admin_user)["business_ids"] == [lead.pk]
    for status in ("COMPLETED", "CANCELLED", "FAILED", "NOT_INTERESTED"):
        SourcedProspect.objects.filter(pk=lead.pk).update(status=status)
        assert services.summary(admin_user)["total"] == 0


def test_flag_off_hides_the_endpoints(client_for, rm, settings):
    settings.LEAD_UNREAD_BADGE_ENABLED = False
    assert client_for(rm).get(SUMMARY).status_code == 404
    assert client_for(rm).post(biz_read(1)).status_code == 404


def test_anonymous_is_refused(api_client):
    assert api_client.get(SUMMARY).status_code in (401, 403)


def test_events_go_only_to_affected_users(
    monkeypatch, django_capture_on_commit_callbacks, dm_lead, rm, rm2, admin_user
):
    sent = []
    monkeypatch.setattr(signals, "publish_to_user", lambda uid, event: sent.append((uid, event)))
    with django_capture_on_commit_callbacks(execute=True):
        dm_lead(to=rm)
    assert {uid for uid, _ in sent} == {rm.pk}
    assert {event for _, event in sent} == {"lead_inbox.changed"}


def test_business_events_reach_queue_and_admin_not_others(
    monkeypatch, django_capture_on_commit_callbacks, loan_lead, member, admin_user
):
    loan, ops, source = member("LOAN"), member("OPS"), member("HR")
    sent = set()
    monkeypatch.setattr(signals, "publish_to_user", lambda uid, event: sent.add(uid))
    with django_capture_on_commit_callbacks(execute=True):
        loan_lead(source)
    assert loan.pk in sent and admin_user.pk in sent
    assert ops.pk not in sent and source.pk not in sent


def test_a_publishing_failure_never_breaks_the_lead_write(
    monkeypatch, django_capture_on_commit_callbacks, dm_lead, rm
):
    def boom(*args):
        raise ConnectionError("redis down")

    monkeypatch.setattr(signals, "publish_to_user", boom)
    with django_capture_on_commit_callbacks(execute=True):
        lead = dm_lead(to=rm)
    assert lead.assigned_rm_id == rm.employee.pk
