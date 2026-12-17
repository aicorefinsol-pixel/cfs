"""Prospect and prospect follow-up rules that the existing tests leave unchecked: required and
malformed input, partial edits, out-of-scope ids answering exactly like missing ones, the
follow-up queue filters and cancelling a follow-up."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.core.errors import FieldValidationError
from apps.insurance import services
from apps.insurance.errors import InsuranceFollowUpNotFound, ProspectNotFound
from apps.insurance.models import InsuranceFollowUp, Prospect, ProspectEvent

pytestmark = pytest.mark.django_db

PROSPECTS = "/api/v1/insurance/prospects/"
FOLLOWUPS = "/api/v1/insurance/follow-ups/"


def _fields(exc_info):
    return exc_info.value.fields


# --- create: required and malformed input ------------------------------------------------------


def test_a_prospect_needs_a_name_a_listed_type_and_a_valid_status(ins_user, options):
    base = {
        "name": "Ravi Kumar",
        "insurance_type": options["term"].pk,
        "source_category": options["referral"].pk,
        "estimated_premium": "10,000",
    }
    with pytest.raises(FieldValidationError) as caught:
        services.create_prospect(actor=ins_user, data={**base, "name": "   "})
    assert _fields(caught) == {"name": ["This field is required."]}
    with pytest.raises(FieldValidationError) as caught:
        services.create_prospect(actor=ins_user, data={**base, "name": "N" * 151})
    assert _fields(caught) == {"name": ["At most 150 characters."]}
    for missing in (None, ""):
        with pytest.raises(FieldValidationError) as caught:
            services.create_prospect(actor=ins_user, data={**base, "insurance_type": missing})
        assert _fields(caught) == {"insurance_type": ["This field is required."]}
    for malformed in ([options["term"].pk], {"id": 1}, 12.5, True, "1.5", "-3", 0):
        with pytest.raises(FieldValidationError) as caught:
            services.create_prospect(actor=ins_user, data={**base, "insurance_type": malformed})
        assert _fields(caught) == {"insurance_type": ["Choose one of the listed options."]}
    with pytest.raises(FieldValidationError) as caught:
        services.create_prospect(actor=ins_user, data={**base, "status": "ARCHIVED"})
    assert _fields(caught) == {"status": ["Not a valid status."]}
    assert not Prospect.objects.exists()


def test_a_prospect_status_must_be_a_string_of_the_known_set(ins_user, options):
    with pytest.raises(FieldValidationError) as caught:
        services.create_prospect(
            actor=ins_user,
            data={
                "name": "Ravi Kumar",
                "insurance_type": options["term"].pk,
                "source_category": options["referral"].pk,
                "estimated_premium": "10,000",
                "status": ["NEW"],
            },
        )
    assert _fields(caught) == {"status": ["Not a valid status."]}


# --- update: scope, partial edits --------------------------------------------------------------


def test_an_out_of_scope_prospect_answers_like_a_missing_one(
    make_prospect, ins_client, ins_client_two, ins_user
):
    prospect = make_prospect()
    other = ins_client_two.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": prospect["version"], "name": "Hijacked"},
        format="json",
    )
    missing = ins_client_two.patch(
        f"{PROSPECTS}999999/", {"version": 1, "name": "Hijacked"}, format="json"
    )
    assert other.status_code == missing.status_code == 404
    assert other.json() == missing.json()
    with pytest.raises(ProspectNotFound):  # the service itself behaves the same way
        services.update_prospect(
            actor=ins_user, prospect_id=999999, version=1, data={"name": "Nobody"}
        )
    assert Prospect.objects.get(pk=prospect["id"]).name == "Kavita Sharma"


def test_editing_only_the_source_leaves_the_type_and_premium_untouched(
    make_prospect, ins_client, options
):
    prospect = make_prospect()
    response = ins_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": prospect["version"], "source_details": "Referred by Mrs. Jain"},
        format="json",
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["source_details"] == "Referred by Mrs. Jain"
    assert body["insurance_type"]["id"] == options["term"].pk
    assert body["estimated_premium"] == "25000.00"
    event = ProspectEvent.objects.filter(prospect_id=prospect["id"]).order_by("-id").first()
    assert list(event.changes["fields"]) == ["source_details"]


def test_editing_only_the_name_does_not_touch_type_source_or_premium(make_prospect, ins_client):
    prospect = make_prospect()
    response = ins_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": prospect["version"], "name": "Kavita S. Sharma"},
        format="json",
    )
    assert response.status_code == 200, response.content
    stored = Prospect.objects.get(pk=prospect["id"])
    assert stored.name == "Kavita S. Sharma" and stored.version == prospect["version"] + 1
    assert stored.source_details == "Referred by Mr. Jain"
    assert AuditLog.objects.filter(
        action="insurance.prospect_updated", entity_id=str(prospect["id"])
    ).exists()


def test_an_edit_cannot_blank_the_type_or_the_source_and_changes_nothing(
    make_prospect, ins_client, ins_user, options
):
    prospect = make_prospect()
    for field in ("insurance_type", "source_category"):
        with pytest.raises(FieldValidationError) as caught:
            services.update_prospect(
                actor=ins_user,
                prospect_id=prospect["id"],
                version=prospect["version"],
                data={field: ""},
            )
        assert _fields(caught) == {field: ["This field is required."]}
    with pytest.raises(FieldValidationError) as caught:
        services.update_prospect(
            actor=ins_user,
            prospect_id=prospect["id"],
            version=prospect["version"],
            data={"status": "SOMEDAY"},
        )
    assert _fields(caught) == {"status": ["Not a valid status."]}
    stored = Prospect.objects.get(pk=prospect["id"])
    assert stored.version == prospect["version"]
    assert stored.insurance_type_id == options["term"].pk


def test_changing_to_an_other_type_needs_details_on_edit(
    make_prospect, ins_client, ins_user, options
):
    prospect = make_prospect()
    with pytest.raises(FieldValidationError) as caught:
        services.update_prospect(
            actor=ins_user,
            prospect_id=prospect["id"],
            version=prospect["version"],
            data={"insurance_type": options["other_type"].pk},
        )
    assert list(_fields(caught)) == ["insurance_type_details"]
    with pytest.raises(FieldValidationError) as caught:
        services.update_prospect(
            actor=ins_user,
            prospect_id=prospect["id"],
            version=prospect["version"],
            data={"source_category": options["other_source"].pk, "source_details": ""},
        )
    assert list(_fields(caught)) == ["source_details"]


# --- contacts ----------------------------------------------------------------------------------


def test_logging_a_contact_for_a_missing_or_foreign_prospect_is_a_plain_404(
    make_prospect, ins_client_two, ins_user_two
):
    prospect = make_prospect()
    body = {
        "contacted_at": timezone.now().isoformat(),
        "mode": "CALL",
        "outcome": "CONNECTED",
        "notes": "Tried to log it",
    }
    foreign = ins_client_two.post(f"{PROSPECTS}{prospect['id']}/contacts/", body, format="json")
    missing = ins_client_two.post(f"{PROSPECTS}999999/contacts/", body, format="json")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    with pytest.raises(ProspectNotFound):
        services.create_insurance_contact(
            actor=ins_user_two,
            prospect_id=prospect["id"],
            data={
                "contacted_at": timezone.now(),
                "mode": "CALL",
                "outcome": "CONNECTED",
                "notes": "x",
            },
        )


# --- follow-ups: filters and cancelling ---------------------------------------------------------


def _schedule(client, prospect_id, days=1):
    response = client.post(
        FOLLOWUPS,
        {
            "prospect_id": prospect_id,
            "scheduled_at": (timezone.now() + timedelta(days=days)).isoformat(),
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    return response.json()


def test_the_follow_up_list_rejects_an_unknown_queue_and_a_bad_prospect_id(
    ins_client, make_prospect
):
    prospect = make_prospect()
    _schedule(ins_client, prospect["id"])
    bad_queue = ins_client.get(FOLLOWUPS, {"queue": "someday"})
    assert bad_queue.status_code == 400
    assert bad_queue.json()["fields"]["queue"] == ["Invalid queue filter."]
    for raw in ("abc", "0", "-4"):
        response = ins_client.get(FOLLOWUPS, {"prospect": raw})
        assert response.status_code == 400, raw
        assert response.json()["fields"]["prospect"] == ["Enter a valid prospect ID."]
    assert ins_client.get(FOLLOWUPS, {"queue": "UPCOMING"}).status_code == 200


def test_filtering_follow_ups_by_prospect_is_limited_to_the_callers_own(
    ins_client, ins_client_two, make_prospect
):
    prospect = make_prospect()
    other_prospect = make_prospect(name="Second Person")
    _schedule(ins_client, prospect["id"])
    _schedule(ins_client, other_prospect["id"], days=2)
    filtered = ins_client.get(FOLLOWUPS, {"prospect": prospect["id"]})
    assert filtered.status_code == 200
    assert [row["prospect"] for row in filtered.json()["results"]] == [prospect["id"]]
    foreign = ins_client_two.get(FOLLOWUPS, {"prospect": prospect["id"]})
    missing = ins_client_two.get(FOLLOWUPS, {"prospect": 999999})
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()


def test_cancelling_a_follow_up_keeps_its_history_and_cannot_be_repeated(
    ins_client, ins_client_two, make_prospect
):
    prospect = make_prospect()
    followup = _schedule(ins_client, prospect["id"])
    url = f"{FOLLOWUPS}{followup['id']}/cancel/"
    with_body = ins_client.post(url, {"reason": "not needed"}, format="json")
    assert with_body.status_code == 400
    assert with_body.json()["fields"]["body"] == ["This endpoint does not accept a request body."]
    stranger = ins_client_two.post(url, format="json")
    assert stranger.status_code == 404
    cancelled = ins_client.post(url, format="json")
    assert cancelled.status_code == 200, cancelled.content
    assert cancelled.json()["status"] == "CANCELLED"
    stored = InsuranceFollowUp.objects.get(pk=followup["id"])
    assert stored.status == "CANCELLED" and stored.cancelled_by is not None
    assert AuditLog.objects.filter(action="insurance.followup_cancelled").count() == 1
    again = ins_client.post(url, format="json")
    assert again.status_code == 400
    assert again.json()["fields"]["followup"] == ["Only pending follow-ups can be cancelled."]
    assert AuditLog.objects.filter(action="insurance.followup_cancelled").count() == 1


def test_the_service_reports_a_missing_follow_up(ins_user):
    with pytest.raises(InsuranceFollowUpNotFound):
        services.cancel_insurance_followup(actor=ins_user, followup_id=424242)


def test_resending_the_same_premium_keeps_the_original_wording(make_prospect, ins_client):
    prospect = make_prospect()  # entered as "25,000"
    response = ins_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {
            "version": prospect["version"],
            "estimated_premium": "25000",
            "initial_remarks": "Call after Diwali",
        },
        format="json",
    )
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["estimated_premium"] == "25000.00"
    assert body["estimated_premium_input"] == "25,000"
    assert body["initial_remarks"] == "Call after Diwali"
    changed = ins_client.patch(
        f"{PROSPECTS}{prospect['id']}/",
        {"version": body["version"], "estimated_premium": "30,000"},
        format="json",
    )
    assert changed.status_code == 200
    assert changed.json()["estimated_premium"] == "30000.00"
    assert changed.json()["estimated_premium_input"] == "30,000"
