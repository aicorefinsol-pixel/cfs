from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.insurance import services
from apps.insurance.models import (
    EventKind,
    InsuranceContact,
    InsuranceOption,
    OptionKind,
    Prospect,
    ProspectEvent,
)
from apps.org.tests.factories import EmployeeFactory

from .conftest import PROSPECTS

pytestmark = pytest.mark.django_db


def _detail(pid):
    return f"{PROSPECTS}{pid}/"


def _history(pid):
    return f"{PROSPECTS}{pid}/history/"


def _contacts(pid):
    return f"{PROSPECTS}{pid}/contacts/"


# --- create -----------------------------------------------------------------------------------


def test_create_assigns_a_system_serial_and_records_creation(ins_client, ins_user, payload):
    response = ins_client.post(PROSPECTS, payload(), format="json")
    assert response.status_code == 201, response.content

    body = response.json()
    prospect = Prospect.objects.get(pk=body["id"])

    assert body["serial"] == f"IP-{prospect.pk:06d}"
    assert body["status"] == "NEW"
    assert body["status_label"] == "New"
    assert body["insurance_type"]["label"] == "Term Life"
    assert body["estimated_premium"] == "25000.00"
    assert body["estimated_premium_input"] == "25,000"
    # Assigned-only model: a new prospect is assigned to its creator by default.
    assert body["responsible_employee"] == {
        "id": ins_user.employee.pk,
        "full_name": ins_user.employee.full_name,
        "is_active": True,
    }
    assert prospect.responsible_employee_id == ins_user.employee.pk
    assert prospect.created_by == ins_user
    assert prospect.updated_by == ins_user

    event = ProspectEvent.objects.get(prospect=prospect)
    assert (
        event.kind,
        event.old_status,
        event.new_status,
    ) == (EventKind.CREATED, "", "NEW")
    assert event.actor == ins_user

    audit = AuditLog.objects.get(action="insurance.prospect_created")
    assert audit.entity_type == "insurance_prospect"
    assert audit.entity_id == str(prospect.pk)
    assert audit.actor_user == ins_user
    assert audit.new_value["status"] == "NEW"


def test_a_body_that_is_not_an_object_is_refused(ins_client):
    response = ins_client.post(PROSPECTS, [1, 2], format="json")
    assert response.status_code == 400


def test_serial_and_metadata_cannot_be_chosen(ins_client, payload):
    for key, value in (
        ("serial", "IP-000001"),
        ("id", 99),
        ("created_by", 1),
        ("version", 5),
    ):
        response = ins_client.post(
            PROSPECTS,
            payload(**{key: value}),
            format="json",
        )
        assert response.status_code == 400, key
        assert key in response.json()["fields"]

    assert not Prospect.objects.exists()


def test_create_with_a_chosen_status_and_responsible_employee(
    manager_client, payload, ins_department, make_member
):
    # Only an Insurance Manager may hand a new prospect to somebody else (a non-manager gets 400,
    # see test_a_non_manager_may_assign_only_to_themselves).
    # The target needs a valid, active Insurance login (assignee rule).
    colleague = make_member("neha.ins@example.com", full_name="Neha INS").employee

    response = manager_client.post(
        PROSPECTS,
        payload(
            status="QUOTED",
            responsible_employee=colleague.pk,
        ),
        format="json",
    )

    assert response.status_code == 201, response.content
    body = response.json()

    assert body["status"] == "QUOTED"
    assert body["responsible_employee"] == {
        "id": colleague.pk,
        "full_name": "Neha INS",
        "is_active": True,
    }

    event = ProspectEvent.objects.get(prospect_id=body["id"])
    assert event.new_status == "QUOTED"


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"name": ""}, "name"),
        ({"name": "   "}, "name"),
        ({"name": "x" * 151}, "name"),
        ({"insurance_type": None}, "insurance_type"),
        ({"insurance_type": 999999}, "insurance_type"),
        ({"source_category": 999999}, "source_category"),
        ({"status": "WON"}, "status"),
        ({"status": "new"}, "status"),
        ({"estimated_premium": "2.5 lakh"}, "estimated_premium"),
        ({"estimated_premium": "-100"}, "estimated_premium"),
        ({"estimated_premium": "25k"}, "estimated_premium"),
        ({"estimated_premium": "12.345"}, "estimated_premium"),
        ({"estimated_premium": "1,0000"}, "estimated_premium"),
        ({"estimated_premium": "123,45"}, "estimated_premium"),
        ({"estimated_premium": "25 000"}, "estimated_premium"),
        ({"estimated_premium": "1e5"}, "estimated_premium"),
        ({"estimated_premium": "9" * 13}, "estimated_premium"),
        ({"source_details": "y" * 201}, "source_details"),
        ({"initial_remarks": "z" * 2001}, "initial_remarks"),
        ({"responsible_employee": 999999}, "responsible_employee"),
    ],
)
def test_create_validation(ins_client, payload, overrides, field):
    response = ins_client.post(
        PROSPECTS,
        payload(**overrides),
        format="json",
    )

    assert response.status_code == 400, response.content
    assert field in response.json()["fields"]
    assert not Prospect.objects.exists()


def test_type_and_source_must_be_active_options_of_the_right_kind(ins_client, payload, options):
    response = ins_client.post(
        PROSPECTS,
        payload(insurance_type=options["referral"].pk),
        format="json",
    )
    assert "insurance_type" in response.json()["fields"]

    response = ins_client.post(
        PROSPECTS,
        payload(source_category=options["term"].pk),
        format="json",
    )
    assert "source_category" in response.json()["fields"]

    InsuranceOption.objects.filter(pk=options["health"].pk).update(is_active=False)

    response = ins_client.post(
        PROSPECTS,
        payload(insurance_type=options["health"].pk),
        format="json",
    )
    assert response.status_code == 400
    assert "insurance_type" in response.json()["fields"]


def test_other_needs_details(ins_client, payload, options):
    response = ins_client.post(
        PROSPECTS,
        payload(insurance_type=options["other_type"].pk),
        format="json",
    )
    assert response.status_code == 400
    assert "insurance_type_details" in response.json()["fields"]

    response = ins_client.post(
        PROSPECTS,
        payload(
            source_category=options["other_source"].pk,
            source_details="",
        ),
        format="json",
    )
    assert "source_details" in response.json()["fields"]

    response = ins_client.post(
        PROSPECTS,
        payload(
            insurance_type=options["other_type"].pk,
            insurance_type_details="Travel cover",
        ),
        format="json",
    )
    assert response.status_code == 201
    assert response.json()["insurance_type_details"] == "Travel cover"


def test_responsible_employee_must_be_an_active_employee(
    manager_client, payload, ins_department, ops_department, make_member
):
    outsider = EmployeeFactory(department=ops_department)
    former = EmployeeFactory(
        department=ins_department,
        is_active=False,
    )

    # 4 Nov 2026 (Requirement 6): an active employee of another department is now refused by
    # the API (previously allowed); an active Insurance-department employee is accepted.
    response = manager_client.post(
        PROSPECTS,
        payload(responsible_employee=outsider.pk),
        format="json",
    )
    assert response.status_code == 400
    assert "responsible_employee" in response.json()["fields"]
    insider = make_member("insider.ins@example.com").employee
    response = manager_client.post(
        PROSPECTS,
        payload(responsible_employee=insider.pk),
        format="json",
    )
    assert response.status_code == 201

    # Inactive employee should be rejected.
    response = manager_client.post(
        PROSPECTS,
        payload(responsible_employee=former.pk),
        format="json",
    )
    assert response.status_code == 400
    assert "responsible_employee" in response.json()["fields"]


def test_a_non_manager_may_assign_only_to_themselves(ins_client, ins_user, payload, ins_department):
    other = EmployeeFactory(department=ins_department)

    refused = ins_client.post(PROSPECTS, payload(responsible_employee=other.pk), format="json")
    assert refused.status_code == 400
    assert "responsible_employee" in refused.json()["fields"]
    assert not Prospect.objects.exists()

    own = ins_client.post(
        PROSPECTS,
        payload(responsible_employee=ins_user.employee.pk),
        format="json",
    )
    assert own.status_code == 201, own.content
    assert own.json()["responsible_employee"]["id"] == ins_user.employee.pk


@pytest.mark.parametrize(
    ("raw", "amount"),
    [
        ("25000", "25000.00"),
        ("1,25,000.50", "125000.50"),
        ("Rs. 40,000", "40000.00"),
        ("₹ 9,999.9", "9999.90"),
        ("INR 500", "500.00"),
        (12000, "12000.00"),
        ("", None),
        (None, None),
    ],
)
def test_premium_is_parsed_and_the_original_text_kept(ins_client, payload, raw, amount):
    response = ins_client.post(
        PROSPECTS,
        payload(estimated_premium=raw),
        format="json",
    )
    assert response.status_code == 201, response.content

    body = response.json()
    assert body["estimated_premium"] == amount

    expected_input = "" if raw in ("", None) else str(raw).strip()
    assert body["estimated_premium_input"] == expected_input


def test_duplicate_name_and_type_needs_confirmation(ins_client, payload, make_prospect):
    first = make_prospect(name="Kavita Sharma")

    response = ins_client.post(
        PROSPECTS,
        payload(name="  kavita   SHARMA "),
        format="json",
    )
    assert response.status_code == 409

    body = response.json()
    assert body["code"] == "duplicate_prospect_found"
    assert body["fields"]["duplicates"][0]["serial"] == first["serial"]
    assert Prospect.objects.count() == 1

    confirmed = ins_client.post(
        PROSPECTS,
        payload(
            name="kavita sharma",
            confirm_duplicate=True,
        ),
        format="json",
    )
    assert confirmed.status_code == 201

    event = ProspectEvent.objects.get(prospect_id=confirmed.json()["id"])
    assert event.changes["duplicate_confirmed"] == [first["serial"]]


def test_same_name_with_another_type_is_not_a_duplicate(
    ins_client, payload, make_prospect, options
):
    make_prospect()

    response = ins_client.post(
        PROSPECTS,
        payload(insurance_type=options["health"].pk),
        format="json",
    )
    assert response.status_code == 201


# --- list, search, retrieve -------------------------------------------------------------------


def test_list_is_paginated_searchable_and_filterable_within_the_callers_scope(
    ins_client, ins_user, make_prospect, options
):
    a = make_prospect(name="Asha Verma")
    b = make_prospect(
        name="Bharat Singh",
        status="INTERESTED",
    )
    make_prospect(
        name="Chitra Rao",
        insurance_type=options["health"].pk,
    )
    me = ins_user.employee.pk

    body = ins_client.get(PROSPECTS).json()
    assert body["count"] == 3
    assert body["results"][0]["name"] == "Chitra Rao"

    assert ins_client.get(PROSPECTS, {"page_size": 2}).json()["next"] is not None

    assert [r["id"] for r in ins_client.get(PROSPECTS, {"q": "asha"}).json()["results"]] == [
        a["id"]
    ]

    assert [r["id"] for r in ins_client.get(PROSPECTS, {"q": b["serial"]}).json()["results"]] == [
        b["id"]
    ]

    assert [r["id"] for r in ins_client.get(PROSPECTS, {"q": str(b["id"])}).json()["results"]] == [
        b["id"]
    ]

    assert [
        r["id"] for r in ins_client.get(PROSPECTS, {"status": "INTERESTED"}).json()["results"]
    ] == [b["id"]]

    assert ins_client.get(PROSPECTS, {"insurance_type": options["health"].pk}).json()["count"] == 1

    # New prospects are assigned to their creator, so "no responsible employee" is empty.
    assert ins_client.get(PROSPECTS, {"responsible": "none"}).json()["count"] == 0
    assert ins_client.get(PROSPECTS, {"responsible": me}).json()["count"] == 3

    assert ins_client.get(PROSPECTS, {"status": "WON"}).status_code == 400
    assert ins_client.get(PROSPECTS, {"insurance_type": "x"}).status_code == 400
    assert ins_client.get(PROSPECTS, {"responsible": "abc"}).status_code == 400


def test_prospects_are_isolated_between_insurance_users(ins_client, ins_client_two, make_prospect):
    """Replaces the old team-wide 'shared list' expectation: a colleague sees nothing of mine,
    by list, search, serial, id, history, contacts, filters and counts."""
    a = make_prospect(name="Asha Verma")
    make_prospect(name="Bharat Singh")

    assert ins_client_two.get(PROSPECTS).json()["count"] == 0
    assert ins_client_two.get(PROSPECTS, {"q": "asha"}).json()["count"] == 0
    assert ins_client_two.get(PROSPECTS, {"q": a["serial"]}).json()["count"] == 0
    assert ins_client_two.get(PROSPECTS, {"q": str(a["id"])}).json()["count"] == 0
    assert ins_client_two.get(PROSPECTS, {"status": "NEW"}).json()["count"] == 0
    assert (
        ins_client_two.get(PROSPECTS, {"responsible": a["responsible_employee"]["id"]}).json()[
            "count"
        ]
        == 0
    )

    for url in (_detail(a["id"]), _history(a["id"]), _contacts(a["id"])):
        foreign = ins_client_two.get(url)
        missing = ins_client_two.get(url.replace(str(a["id"]), "999999"))
        assert foreign.status_code == 404, url
        assert foreign.json() == missing.json()

    patched = ins_client_two.patch(
        _detail(a["id"]), {"version": 1, "status": "CONTACTED"}, format="json"
    )
    assert patched.status_code == 404
    assert Prospect.objects.get(pk=a["id"]).status == "NEW"
    assert ins_client.get(PROSPECTS).json()["count"] == 2


def test_an_unassigned_prospect_is_visible_only_to_its_creator(
    ins_client, ins_client_two, manager_client, make_prospect
):
    mine = make_prospect()
    Prospect.objects.filter(pk=mine["id"]).update(responsible_employee=None)

    assert ins_client.get(_detail(mine["id"])).status_code == 200
    assert ins_client.get(PROSPECTS, {"responsible": "none"}).json()["count"] == 1
    assert ins_client_two.get(_detail(mine["id"])).status_code == 404
    assert manager_client.get(_detail(mine["id"])).status_code == 404
    assert manager_client.get(PROSPECTS).json()["count"] == 0


def test_a_prospect_assigned_to_someone_else_is_not_visible_to_its_creator(
    ins_client, ins_user_two, make_prospect
):
    mine = make_prospect()
    Prospect.objects.filter(pk=mine["id"]).update(responsible_employee=ins_user_two.employee)
    assert ins_client.get(_detail(mine["id"])).status_code == 404
    assert ins_client.get(PROSPECTS).json()["count"] == 0


def test_the_same_name_of_a_colleague_is_neither_a_duplicate_nor_revealed(
    ins_client_two, payload, make_prospect
):
    make_prospect(name="Kavita Sharma")
    response = ins_client_two.post(PROSPECTS, payload(name="kavita sharma"), format="json")
    assert response.status_code == 201, response.content


def test_retrieve_and_unknown_prospect(ins_client, make_prospect):
    prospect = make_prospect()

    body = ins_client.get(_detail(prospect["id"])).json()

    assert body["initial_remarks"] == "Wants cover before March."
    assert body["source_details"] == "Referred by Mr. Jain"
    assert body["created_by_name"]
    assert body["updated_by_name"]

    assert ins_client.get(_detail(999999)).status_code == 404

    response = ins_client.patch(
        _detail(999999),
        {"version": 1, "name": "X"},
        format="json",
    )
    assert response.status_code == 404


def test_option_and_responsible_lists(
    ins_client, manager_client, ins_department, ops_department, options
):
    body = ins_client.get("/api/v1/insurance/options/").json()

    # 3 Nov 2026 (Requirement 3): migration 0010 seeds LIFE, MOTOR and FIRE next to OTHER.
    assert [o["code"] for o in body["insurance_types"]] == [
        "LIFE",
        "TERM_LIFE",
        "HEALTH",
        "MOTOR",
        "FIRE",
        "OTHER",
    ]

    assert [o["code"] for o in body["source_categories"]] == ["REFERRAL", "OTHER"]

    assert [s["code"] for s in body["statuses"]] == [
        "NEW",
        "CONTACTED",
        "INTERESTED",
        "QUOTED",
        "CONVERTED",
        "NOT_INTERESTED",
        "ON_HOLD",
    ]

    EmployeeFactory(
        full_name="Zed OPS",
        department=ops_department,
    )
    EmployeeFactory(
        full_name="Old INS",
        department=ins_department,
        is_active=False,
    )

    names = [
        e["full_name"] for e in ins_client.get("/api/v1/insurance/responsible-options/").json()
    ]

    # 4 Nov 2026 (Requirement 6): only active Insurance-department employees are offered.
    assert "Zed OPS" not in names
    assert "Old INS" not in names
    # Assigned-only: a non-manager is offered only themselves.
    assert names == ["ins.one"]

    EmployeeFactory(full_name="Neha INS", department=ins_department)
    manager_names = [
        e["full_name"] for e in manager_client.get("/api/v1/insurance/responsible-options/").json()
    ]
    assert "Neha INS" in manager_names and "ins.manager" in manager_names
    assert "Zed OPS" not in manager_names and "Old INS" not in manager_names


# --- update and status audit ------------------------------------------------------------------


def test_a_detail_edit_never_writes_a_status_event(ins_client, ins_user, make_prospect):
    prospect = make_prospect()

    response = ins_client.patch(
        _detail(prospect["id"]),
        {
            "version": 1,
            "name": "Kavita S. Sharma",
            "estimated_premium": "30000",
        },
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["version"] == 2

    kinds = list(
        ProspectEvent.objects.filter(prospect_id=prospect["id"]).values_list(
            "kind", "old_status", "new_status"
        )
    )

    assert kinds == [
        ("CREATED", "", "NEW"),
        ("DETAILS_UPDATED", "", ""),
    ]

    edit = ProspectEvent.objects.get(kind=EventKind.DETAILS_UPDATED)

    assert edit.changes["fields"]["name"] == {
        "old": "Kavita Sharma",
        "new": "Kavita S. Sharma",
    }
    assert edit.changes["fields"]["estimated_premium"] == {
        "old": "25000.00",
        "new": "30000.00",
    }
    assert "status" not in edit.changes["fields"]

    assert not AuditLog.objects.filter(action="insurance.prospect_status_changed").exists()

    # The general audit row carries field names only (no personal data); the values stay in the
    # prospect history above.
    audit = AuditLog.objects.get(action="insurance.prospect_updated")
    assert audit.old_value is None
    assert audit.new_value == {"fields": ["estimated_premium", "estimated_premium_input", "name"]}


def test_a_status_change_records_old_new_actor_and_time(
    ins_client, ins_user, client_for, make_member, make_prospect
):
    prospect = make_prospect()
    colleague = ins_user
    outsider = client_for(make_member(email="ins.four@example.com"))

    # a colleague who does not hold the prospect cannot change it (404, nothing written)
    assert (
        outsider.patch(
            _detail(prospect["id"]),
            {"version": 1, "status": "CONTACTED"},
            format="json",
        ).status_code
        == 404
    )
    assert not ProspectEvent.objects.filter(kind=EventKind.STATUS_CHANGED).exists()

    response = ins_client.patch(
        _detail(prospect["id"]),
        {"version": 1, "status": "CONTACTED"},
        format="json",
    )

    assert response.status_code == 200

    event = ProspectEvent.objects.get(kind=EventKind.STATUS_CHANGED)
    assert (
        event.old_status,
        event.new_status,
        event.actor,
    ) == ("NEW", "CONTACTED", colleague)
    assert event.created_at is not None

    assert not ProspectEvent.objects.filter(kind=EventKind.DETAILS_UPDATED).exists()

    audit = AuditLog.objects.get(action="insurance.prospect_status_changed")
    assert audit.old_value == {"status": "NEW"}
    assert audit.new_value == {"status": "CONTACTED"}
    assert audit.actor_user == colleague

    assert Prospect.objects.get(pk=prospect["id"]).updated_by == colleague

    history = ins_client.get(_history(prospect["id"])).json()

    assert [(h["kind"], h["old_status"], h["new_status"]) for h in history] == [
        ("CREATED", "", "NEW"),
        ("STATUS_CHANGED", "NEW", "CONTACTED"),
    ]
    assert history[1]["actor_name"]


def test_status_and_details_in_one_save_write_one_event_each(ins_client, make_prospect):
    prospect = make_prospect()

    ins_client.patch(
        _detail(prospect["id"]),
        {
            "version": 1,
            "status": "QUOTED",
            "initial_remarks": "Quote sent.",
        },
        format="json",
    )

    kinds = list(
        ProspectEvent.objects.filter(prospect_id=prospect["id"])
        .order_by("id")
        .values_list("kind", flat=True)
    )

    assert kinds == [
        "CREATED",
        "DETAILS_UPDATED",
        "STATUS_CHANGED",
    ]


def test_update_rules(ins_client, make_prospect, options):
    prospect = make_prospect()
    url = _detail(prospect["id"])

    assert ins_client.patch(url, {"status": "QUOTED"}, format="json").status_code == 400

    stale = ins_client.patch(
        url,
        {"version": 7, "status": "QUOTED"},
        format="json",
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "version_conflict"

    same = ins_client.patch(
        url,
        {"version": 1, "status": "NEW"},
        format="json",
    )
    assert same.status_code == 400
    assert "non_field_errors" in same.json()["fields"]

    for key in ("serial", "created_by", "created_at", "id"):
        response = ins_client.patch(
            url,
            {"version": 1, key: 1},
            format="json",
        )
        assert response.status_code == 400

    assert (
        ins_client.patch(
            url,
            {"version": 1, "status": "LOST"},
            format="json",
        ).status_code
        == 400
    )

    switched = ins_client.patch(
        url,
        {
            "version": 1,
            "insurance_type": options["other_type"].pk,
        },
        format="json",
    )
    assert "insurance_type_details" in switched.json()["fields"]

    response = ins_client.patch(
        url,
        {
            "version": 1,
            "insurance_type": options["other_type"].pk,
            "insurance_type_details": "Pet cover",
        },
        format="json",
    )
    assert response.status_code == 200

    assert Prospect.objects.get(pk=prospect["id"]).serial == prospect["serial"]


def test_keeping_a_since_deactivated_option_is_allowed(ins_client, make_prospect, options):
    prospect = make_prospect()

    InsuranceOption.objects.filter(pk=options["term"].pk).update(is_active=False)

    response = ins_client.patch(
        _detail(prospect["id"]),
        {
            "version": 1,
            "insurance_type": options["term"].pk,
            "status": "CONTACTED",
        },
        format="json",
    )

    assert response.status_code == 200


def test_renaming_into_a_duplicate_needs_confirmation(ins_client, make_prospect):
    make_prospect(name="Asha Verma")
    other = make_prospect(name="Asha V")
    url = _detail(other["id"])

    response = ins_client.patch(
        url,
        {"version": 1, "name": "asha verma"},
        format="json",
    )
    assert response.status_code == 409

    response = ins_client.patch(
        url,
        {
            "version": 1,
            "name": "asha verma",
            "confirm_duplicate": True,
        },
        format="json",
    )
    assert response.status_code == 200


def test_a_manager_clears_their_own_prospects_responsible_employee(
    manager_client, ins_manager, payload
):
    prospect = manager_client.post(PROSPECTS, payload(), format="json").json()
    url = _detail(prospect["id"])

    cleared = manager_client.patch(url, {"version": 1, "responsible_employee": None}, format="json")
    assert cleared.status_code == 200, cleared.content
    assert cleared.json()["responsible_employee"] is None

    event = ProspectEvent.objects.filter(kind=EventKind.DETAILS_UPDATED).last()
    assert event.changes["fields"]["responsible_employee"] == {
        "old": ins_manager.employee.full_name,
        "new": None,
    }
    # the creator keeps seeing a prospect nobody is responsible for
    assert manager_client.get(url).status_code == 200


def test_a_manager_hands_a_prospect_over_and_the_response_is_still_well_formed(
    manager_client, payload, client_for, make_member
):
    receiver = make_member(email="ins.receiver@example.com")
    prospect = manager_client.post(PROSPECTS, payload(), format="json").json()
    url = _detail(prospect["id"])

    response = manager_client.patch(
        url,
        {"version": 1, "responsible_employee": receiver.employee.pk},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert response.json()["responsible_employee"]["id"] == receiver.employee.pk

    # it left the manager's own scope (assigned-only) and arrived in the receiver's
    assert manager_client.get(url).status_code == 404
    assert client_for(receiver).get(url).status_code == 200


def test_a_non_manager_cannot_change_the_responsible_employee(
    ins_client, make_prospect, ins_department
):
    prospect = make_prospect()
    other = EmployeeFactory(department=ins_department)
    url = _detail(prospect["id"])

    refused = ins_client.patch(
        url,
        {"version": 1, "responsible_employee": other.pk},
        format="json",
    )
    assert refused.status_code == 400
    assert "responsible_employee" in refused.json()["fields"]
    assert Prospect.objects.get(pk=prospect["id"]).responsible_employee_id != other.pk


def test_services_refuse_a_caller_without_access(admin_user, ins_user, payload, make_prospect):
    from apps.insurance.errors import InsuranceAccessDenied

    prospect = make_prospect()

    with pytest.raises(InsuranceAccessDenied):
        services.create_prospect(
            actor=admin_user,
            data=payload(),
        )

    with pytest.raises(InsuranceAccessDenied):
        services.update_prospect(
            actor=admin_user,
            prospect_id=prospect["id"],
            version=1,
            data={"status": "QUOTED"},
        )

    with pytest.raises(FieldValidationError):
        services.update_prospect(
            actor=ins_user,
            prospect_id=prospect["id"],
            version=1,
            data={"serial": "x"},
        )


# --- database protection ----------------------------------------------------------------------


def test_database_refuses_deletes_history_edits_and_serial_changes(make_prospect):
    prospect = Prospect.objects.get(pk=make_prospect()["id"])
    event = ProspectEvent.objects.get(prospect=prospect)

    actions = (
        lambda: Prospect.objects.filter(pk=prospect.pk).delete(),
        lambda: ProspectEvent.objects.filter(pk=event.pk).update(new_status="QUOTED"),
        lambda: ProspectEvent.objects.filter(pk=event.pk).delete(),
        lambda: Prospect.objects.filter(pk=prospect.pk).update(id=prospect.pk + 1000),
        lambda: Prospect.objects.filter(pk=prospect.pk).update(created_by_id=None),
    )

    for action in actions:
        with pytest.raises(IntegrityError), transaction.atomic():
            action()


def test_database_refuses_a_status_on_a_details_event(make_prospect, ins_user):
    prospect = Prospect.objects.get(pk=make_prospect()["id"])

    with pytest.raises(IntegrityError), transaction.atomic():
        ProspectEvent.objects.create(
            prospect=prospect,
            kind=EventKind.DETAILS_UPDATED,
            old_status="NEW",
            new_status="QUOTED",
            actor=ins_user,
        )

    with pytest.raises(IntegrityError), transaction.atomic():
        ProspectEvent.objects.create(
            prospect=prospect,
            kind=EventKind.STATUS_CHANGED,
            old_status="NEW",
            new_status="NEW",
            actor=ins_user,
        )

    with pytest.raises(IntegrityError), transaction.atomic():
        Prospect.objects.filter(pk=prospect.pk).update(status="WON")

    with pytest.raises(IntegrityError), transaction.atomic():
        Prospect.objects.filter(pk=prospect.pk).update(estimated_premium=Decimal("-1"))


def test_option_codes_are_unique_per_kind(db):
    with pytest.raises(IntegrityError), transaction.atomic():
        InsuranceOption.objects.create(
            kind=OptionKind.INSURANCE_TYPE,
            code="OTHER",
            label="X",
        )

    # 3 Nov 2026: MOTOR is now seeded (migration 0010); any other new code is still accepted.
    InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE,
        code="MARINE",
        label="Marine",
    )


# --- audit fixes (23 Oct) ---------------------------------------------------------------------


@pytest.mark.parametrize("value", ["false", "true", "0", "1"])
def test_confirm_duplicate_is_a_real_boolean_in_the_service(
    ins_user, payload, make_prospect, value
):
    make_prospect()

    with pytest.raises(FieldValidationError) as exc:
        services.create_prospect(
            actor=ins_user,
            data={
                **payload(),
                "confirm_duplicate": value,
            },
        )

    assert "confirm_duplicate" in exc.value.fields
    assert Prospect.objects.count() == 1


def test_confirm_duplicate_false_over_the_api_is_not_a_confirmation(
    ins_client, payload, make_prospect
):
    make_prospect()

    for value in ("false", False, 0):
        response = ins_client.post(
            PROSPECTS,
            payload(confirm_duplicate=value),
            format="json",
        )
        assert response.status_code == 409, value

    response = ins_client.post(
        PROSPECTS,
        payload(confirm_duplicate="maybe"),
        format="json",
    )
    assert response.status_code == 400
    assert Prospect.objects.count() == 1


@pytest.mark.parametrize(
    "bad",
    [True, 1.5, "1.0", "abc", -1, 0, "\u0661"],
)
def test_option_and_employee_ids_must_be_whole_positive_numbers(ins_user, payload, bad):
    for field in (
        "insurance_type",
        "source_category",
        "responsible_employee",
    ):
        with pytest.raises(FieldValidationError) as exc:
            services.create_prospect(
                actor=ins_user,
                data={**payload(), field: bad},
            )

        assert field in exc.value.fields

    assert not Prospect.objects.exists()


def test_duplicate_key_ignores_unicode_width_case_and_spacing(ins_client, payload, make_prospect):
    make_prospect(name="Kavita Sharma")

    response = ins_client.post(
        PROSPECTS,
        payload(name="\uff2bavita\u3000 SHARMA"),
        format="json",
    )
    assert response.status_code == 409


def test_a_failed_update_leaves_no_partial_change(ins_client, make_prospect):
    make_prospect(name="Asha Verma")
    other = make_prospect(name="Asha V")

    before = Prospect.objects.get(pk=other["id"])
    events_before = ProspectEvent.objects.count()
    audits_before = AuditLog.objects.count()
    url = _detail(other["id"])

    for body in (
        {"version": 1, "name": "asha verma", "status": "QUOTED"},
        {
            "version": 1,
            "status": "QUOTED",
            "estimated_premium": "123,45",
        },
        {
            "version": 1,
            "status": "QUOTED",
            "responsible_employee": 999999,
        },
    ):
        response = ins_client.patch(url, body, format="json")
        assert response.status_code in (400, 409)

    after = Prospect.objects.get(pk=other["id"])

    assert (
        after.name,
        after.status,
        after.version,
        after.estimated_premium,
    ) == (
        before.name,
        before.status,
        before.version,
        before.estimated_premium,
    )

    assert ProspectEvent.objects.count() == events_before
    assert AuditLog.objects.count() == audits_before


def test_a_successful_update_writes_exactly_its_history_and_audit_rows(
    ins_client, ins_user, make_prospect
):
    prospect = make_prospect()
    events_before = ProspectEvent.objects.count()

    response = ins_client.patch(
        _detail(prospect["id"]),
        {
            "version": 1,
            "status": "QUOTED",
            "initial_remarks": "Sent.",
        },
        format="json",
    )

    assert response.status_code == 200
    assert response.json()["version"] == 2
    assert ProspectEvent.objects.count() == events_before + 2

    rows = AuditLog.objects.filter(
        entity_type="insurance_prospect",
        entity_id=str(prospect["id"]),
    ).order_by("id")

    assert [row.action for row in rows] == [
        "insurance.prospect_created",
        "insurance.prospect_updated",
        "insurance.prospect_status_changed",
    ]
    assert all(row.actor_user == ins_user for row in rows)


# --- Insurance Contact Log --------------------------------------------------------------------


def test_contact_log_can_be_created_and_is_audited(ins_client, ins_user, make_prospect):
    prospect = make_prospect()

    response = ins_client.post(
        _contacts(prospect["id"]),
        {
            "contacted_at": "2026-10-26T10:30:00+05:30",
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": "Discussed insurance requirements.",
            "next_followup_at": "2026-10-28T11:00:00+05:30",
        },
        format="json",
    )

    assert response.status_code == 201, response.content
    body = response.json()

    contact = InsuranceContact.objects.get(pk=body["id"])
    assert contact.prospect_id == prospect["id"]
    assert contact.logged_by == ins_user
    assert contact.mode == "CALL"
    assert contact.outcome == "CONNECTED"
    assert contact.notes == "Discussed insurance requirements."
    assert contact.next_followup_at is not None
    assert body["mode_label"] == "Call"
    assert body["outcome_label"] == "Connected"
    assert body["logged_by_name"]
    assert body["created_at"]

    audit = AuditLog.objects.get(
        action="insurance.contact_logged",
        entity_type="insurance_contact",
        entity_id=str(contact.pk),
    )
    assert audit.actor_user == ins_user
    assert audit.new_value["prospect_id"] == prospect["id"]
    assert audit.new_value["mode"] == "CALL"
    assert audit.new_value["outcome"] == "CONNECTED"


def test_contact_log_can_be_listed_and_is_separate_from_prospect_history(ins_client, make_prospect):
    prospect = make_prospect()
    url = _contacts(prospect["id"])

    first = ins_client.post(
        url,
        {
            "contacted_at": "2026-10-20T10:00:00+05:30",
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": "First contact.",
        },
        format="json",
    )
    assert first.status_code == 201, first.content

    second = ins_client.post(
        url,
        {
            "contacted_at": "2026-10-22T10:00:00+05:30",
            "mode": "WHATSAPP",
            "outcome": "CALLBACK_REQUIRED",
            "notes": "Second contact.",
        },
        format="json",
    )
    assert second.status_code == 201, second.content

    response = ins_client.get(url)
    assert response.status_code == 200, response.content

    body = response.json()
    assert [row["notes"] for row in body] == [
        "Second contact.",
        "First contact.",
    ]

    history = ins_client.get(_history(prospect["id"]))
    assert history.status_code == 200, history.content
    assert [item["kind"] for item in history.json()] == ["CREATED"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mode", "INVALID_MODE"),
        ("outcome", "INVALID_OUTCOME"),
        ("contacted_at", "not-a-date"),
        ("next_followup_at", "not-a-date"),
        ("notes", ""),
        ("notes", "x" * 4001),
    ],
)
def test_contact_log_validation(ins_client, make_prospect, field, value):
    prospect = make_prospect()

    payload = {
        "contacted_at": "2026-10-26T10:30:00+05:30",
        "mode": "CALL",
        "outcome": "CONNECTED",
        "notes": "Valid contact notes.",
    }
    payload[field] = value

    response = ins_client.post(
        _contacts(prospect["id"]),
        payload,
        format="json",
    )

    assert response.status_code == 400, response.content
    assert field in response.json()["fields"]
    assert not InsuranceContact.objects.filter(prospect_id=prospect["id"]).exists()


def test_contact_log_rejects_client_controlled_metadata(ins_client, make_prospect):
    prospect = make_prospect()

    response = ins_client.post(
        _contacts(prospect["id"]),
        {
            "contacted_at": "2026-10-26T10:30:00+05:30",
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": "Test contact.",
            "id": 999,
            "prospect": prospect["id"],
            "logged_by": 1,
            "created_at": "2026-10-26T10:00:00Z",
        },
        format="json",
    )

    assert response.status_code == 400, response.content
    assert not InsuranceContact.objects.filter(prospect_id=prospect["id"]).exists()


def test_contact_log_for_unknown_prospect_returns_404(ins_client):
    url = _contacts(999999)

    response = ins_client.get(url)
    assert response.status_code == 404

    response = ins_client.post(
        url,
        {
            "contacted_at": "2026-10-26T10:30:00+05:30",
            "mode": "CALL",
            "outcome": "CONNECTED",
            "notes": "Unknown prospect.",
        },
        format="json",
    )

    assert response.status_code == 404
    assert not InsuranceContact.objects.exists()


def test_contact_log_service_refuses_user_without_insurance_access(admin_user, make_prospect):
    from apps.insurance.errors import InsuranceAccessDenied

    prospect = make_prospect()

    with pytest.raises(InsuranceAccessDenied):
        services.create_insurance_contact(
            actor=admin_user,
            prospect_id=prospect["id"],
            data={
                "contacted_at": "2026-10-26T10:30:00+05:30",
                "mode": "CALL",
                "outcome": "CONNECTED",
                "notes": "Unauthorized attempt.",
            },
        )

    assert not InsuranceContact.objects.filter(prospect_id=prospect["id"]).exists()


def test_contact_log_rows_are_append_only_in_database(make_prospect, ins_user):
    prospect = Prospect.objects.get(pk=make_prospect()["id"])

    contact = InsuranceContact.objects.create(
        prospect=prospect,
        contacted_at="2026-10-26T10:30:00+05:30",
        mode="CALL",
        outcome="CONNECTED",
        notes="Original contact notes.",
        logged_by=ins_user,
    )

    with pytest.raises(IntegrityError), transaction.atomic():
        InsuranceContact.objects.filter(pk=contact.pk).update(notes="Changed notes.")

    with pytest.raises(IntegrityError), transaction.atomic():
        InsuranceContact.objects.filter(pk=contact.pk).delete()

    contact.refresh_from_db()
    assert contact.notes == "Original contact notes."
