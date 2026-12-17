"""RM Add Client: what is rejected and what a refusal records. RM-internal confidentiality:
the lookups that decide who may be told about an internal client."""

import uuid

import pytest

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.clients import confidentiality, intake
from apps.clients.errors import ClientIntakeRefused, IntakeKeyReused
from apps.clients.models import Client, ClientIntake
from apps.core.errors import FieldValidationError
from apps.crm.tests.intake_support import fresh, restrict
from apps.notifications.models import Notification

pytestmark = pytest.mark.django_db

MOBILE = "+91 91234 56780"


def body(**overrides):
    data = {
        "name": "Internal Person",
        "mobile": MOBILE,
        "acquisition_source": "SELF_GENERATED",
        "idempotency_key": str(uuid.uuid4()),
    }
    data.update(overrides)
    return data


def add(employee, data):
    return intake.add_own_client(actor=fresh(employee.user), data=data)


@pytest.mark.parametrize(
    "data,field",
    [
        (["not", "a", "form"], "non_field_errors"),
        (body(assigned_rm="7"), "assigned_rm"),
        (body(name=42), "name"),
        (body(idempotency_key="not-a-uuid"), "idempotency_key"),
        (body(acquisition_source="BILLBOARD"), "acquisition_source"),
        (body(referral_name="Mr Jain"), "referral_name"),
    ],
)
def test_a_bad_form_is_refused_by_field_and_creates_nothing(data, field, rm_emp):
    with pytest.raises(FieldValidationError) as refused:
        add(rm_emp, data)
    assert field in refused.value.fields
    assert not ClientIntake.objects.exists()


def _refusals():
    return AuditLog.objects.filter(action="client.intake_refused")


def test_a_number_already_added_gets_the_one_answer_and_a_masked_record(rm_emp, rm2_emp):
    add(rm_emp, body())
    with pytest.raises(ClientIntakeRefused):
        add(rm2_emp, body(name="Somebody Else"))
    assert Client.objects.count() == 1
    row = _refusals().get()
    assert row.new_value["matched"] == "lead"  # the first add's internal Lead is found first
    assert "9123456780" not in str(row.new_value).replace(" ", "")


def test_an_existing_lead_number_is_refused_the_same_way(rm_emp, make_lead, payload):
    lead = make_lead()
    phone = payload()["phone"]
    assert lead["id"]
    with pytest.raises(ClientIntakeRefused):
        add(rm_emp, body(mobile=phone))
    assert not ClientIntake.objects.exists()
    assert _refusals().get().new_value["matched"] == "lead"


def test_a_reused_form_key_with_other_details_is_refused(rm_emp):
    data = body()
    client, created = add(rm_emp, data)
    assert created and add(rm_emp, data) == (client, False)
    with pytest.raises(IntakeKeyReused):
        add(rm_emp, {**data, "name": "Changed Name"})
    assert Client.objects.count() == 1


def test_nobody_without_a_live_authorised_login_may_add(rm_emp, make_user):
    assert intake.can_add_client(fresh(rm_emp.user))
    assert not intake.can_add_client(None)
    assert not intake.can_add_client(make_user(roles.ADMIN, email="no.employee@example.com"))
    rm_emp.user.is_active = False
    rm_emp.user.save(update_fields=["is_active"])
    assert not intake.can_add_client(fresh(rm_emp.user))


@pytest.fixture
def internal_client(rm_emp):
    return add(rm_emp, body())[0]


def test_only_a_restricted_viewer_has_the_internal_client_hidden(internal_client, make_user):
    plain = make_user(roles.ADMIN, email="plain.admin@example.com")
    marketing = restrict(make_user(roles.ADMIN, email="dm.admin@example.com"), "direct")
    ids = [internal_client.pk, None, 999999]

    assert confidentiality.hidden_ids(fresh(plain), ids) == set()
    assert confidentiality.hidden_ids(marketing, ids) == {internal_client.pk}
    assert confidentiality.hidden_ids(marketing, [None]) == set()

    people = [plain, None, marketing]
    assert confidentiality.users_allowed_for_client(people, internal_client.pk) == [plain]
    assert confidentiality.users_allowed_for_client(people, 999999) == [plain, marketing]
    pks = [plain.pk, marketing.pk]
    assert confidentiality.user_ids_allowed_for_task(pks, None) == pks


def test_stored_payloads_lose_only_the_hidden_clients_ids():
    key = next(iter(confidentiality.OTHER_INSURANCE_CLIENT_KEYS))
    payload = {key: [1, 2, 3], "other": [1, 2]}
    assert confidentiality.without_hidden_clients(payload, set()) is payload
    assert confidentiality.without_hidden_clients("text", {1}) == "text"
    cleaned = confidentiality.without_hidden_clients(payload, {2})
    assert cleaned == {key: [1, 3], "other": [1, 2]}
    assert payload[key] == [1, 2, 3]  # the stored value is untouched


def test_notices_naming_an_internal_client_are_hidden_from_a_restricted_viewer(
    internal_client, make_user
):
    plain = make_user(roles.ADMIN, email="plain.reader@example.com")
    marketing = restrict(make_user(roles.ADMIN, email="dm.reader@example.com"), "direct")
    for user in (plain, marketing):
        for number, (title, key) in enumerate(
            [
                (f"Follow up {internal_client.client_code}", f"test:{user.pk}:1"),
                ("Something general", f"test:{user.pk}:2"),
                ("Renewal", f"ins-renewal-due:999999:{user.pk}"),
                ("Renewal", f"ins-renewal-assign:999999:{user.pk}"),
                ("Renewal", f"ins-renewal-flag:not-a-number:{user.pk}"),
            ]
        ):
            Notification.objects.create(
                recipient=user,
                kind=Notification._meta.get_field("kind").choices[0][0],
                title=title,
                body=f"Notice {number}",
                dedup_key=key,
            )

    def titles(user):
        rows = Notification.objects.filter(recipient=user)
        visible = confidentiality.visible_notifications(rows, fresh(user))
        return sorted(visible.values_list("title", flat=True))

    assert len(titles(plain)) == 5
    assert f"Follow up {internal_client.client_code}" not in titles(marketing)
    assert "Something general" in titles(marketing)
