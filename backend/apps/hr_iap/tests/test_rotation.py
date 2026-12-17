import pytest
from django.db import connection

from apps.hr_iap import rotation
from apps.hr_iap.errors import HrIapConflict, HrIapNotAllowed, HrIapNotFound
from apps.hr_iap.models import Participant, RotationBatch, RotationCursor
from apps.leads.models import Lead, LeadStage

pytestmark = pytest.mark.django_db


@pytest.fixture
def ready(submitted, dme):
    rotation.accept_handover(actor=dme, event_id=submitted.pk)
    return submitted


def ids(rms):
    return [r.pk for r in rms]


def test_preview_classifies_and_rotates_only_qualified(ready, dme, rms):
    out = rotation.preview(actor=dme, event_id=ready.pk, rm_ids=ids(rms))
    assert (
        out["counts"]["NEW_LEAD"] == 3
        and out["counts"]["NO_CONSENT"] == 1
        and out["counts"]["NOT_ICP"] == 1
    )
    assert [s["rm_id"] for s in out["sequence"]] == sorted(ids(rms))  # one by one, RM1, RM2, RM3
    assert sum(r["count"] for r in out["per_rm"]) == 3


def test_only_active_authoritative_rms_selectable(ready, dme, rms, hr):
    with pytest.raises(Exception):  # noqa: B017 - a non-RM (HR) employee id
        rotation.preview(actor=dme, event_id=ready.pk, rm_ids=[hr.employee.pk])
    rms[0].user.is_active = False
    rms[0].user.save()
    with pytest.raises(Exception):  # noqa: B017 - inactive RM
        rotation.preview(actor=dme, event_id=ready.pk, rm_ids=ids(rms))


def test_commit_creates_leads_assigns_round_robin_and_matches_preview(ready, dme, rms):
    pre = rotation.preview(actor=dme, event_id=ready.pk, rm_ids=ids(rms))
    res = rotation.commit(actor=dme, event_id=ready.pk, rm_ids=ids(rms), token=pre["token"])
    assert res["assigned"] == 3 and res["status"] == "ASSIGNED"
    assert [r["rm_id"] for r in res["rows"]] == [
        s["rm_id"] for s in pre["sequence"]
    ]  # same mapping
    lead = Lead.objects.get(phone_normalized="9876500001")
    assert lead.stage == LeadStage.ASSIGNED and lead.assigned_rm_id == sorted(ids(rms))[0]
    assert lead.original_source.source_code == "IAP"
    assert not Lead.objects.filter(
        phone_normalized__in=["9876500002", "9876500003"]
    ).exists()  # no-consent / non-ICP
    p = Participant.objects.get(phone_normalized="9876500001")
    assert p.lead_id == lead.pk and p.lead_was_created is True


def test_commit_idempotent_and_stale_token_refused(ready, dme, rms):
    with pytest.raises(HrIapConflict):
        rotation.commit(actor=dme, event_id=ready.pk, rm_ids=ids(rms), token="stale")
    pre = rotation.preview(actor=dme, event_id=ready.pk, rm_ids=ids(rms))
    rotation.commit(actor=dme, event_id=ready.pk, rm_ids=ids(rms), token=pre["token"])
    again = rotation.commit(
        actor=dme, event_id=ready.pk, rm_ids=ids(rms), token=pre["token"]
    )  # retry
    assert (
        again["assigned"] == 3 and Lead.objects.count() == 3 and RotationBatch.objects.count() == 1
    )


def test_cursor_persists_across_events(ready, dme, rms, hr, held):
    pre = rotation.preview(actor=dme, event_id=ready.pk, rm_ids=ids(rms))
    rotation.commit(actor=dme, event_id=ready.pk, rm_ids=ids(rms), token=pre["token"])
    cursor = RotationCursor.objects.get(pk=1)
    assert cursor.last_rm_id == sorted(ids(rms))[2]
    # A second event: the sequence continues after the last RM (wraps to RM 1), not always RM 1.
    cursor.last_rm_id = sorted(ids(rms))[0]
    cursor.save()
    from apps.leads import selectors

    qualified = [
        p for p in Participant.objects.filter(event=ready).order_by("row_no") if p.qualified
    ]
    chosen = [e for e in selectors.assignable_rms() if e.pk in ids(rms)]
    mapping = rotation.build_mapping(qualified, {}, chosen, cursor.last_rm_id)
    assert mapping[0]["rm"].pk == sorted(ids(rms))[1]


def test_existing_lead_is_linked_never_overwritten_or_reassigned(ready, dme, rms):
    from apps.leads import services as lead_services

    existing = lead_services.create_lead(
        actor=dme, data={"name": "Old Name", "phone": "9876500004", "source": "WEBSITE"}
    )
    lead_services.assign_lead(
        actor=dme, lead_id=existing.pk, rm_id=rms[2].pk, version=existing.version
    )
    pre = rotation.preview(actor=dme, event_id=ready.pk, rm_ids=ids(rms))
    assert pre["counts"]["EXISTING_KEPT"] == 1
    rotation.commit(actor=dme, event_id=ready.pk, rm_ids=ids(rms), token=pre["token"])
    existing.refresh_from_db()
    assert existing.name == "Old Name" and existing.assigned_rm_id == rms[2].pk
    assert existing.original_source.source_code == "WEBSITE"  # existing lead keeps its source
    assert Participant.objects.get(phone_normalized="9876500004").lead_id == existing.pk
    assert Lead.objects.filter(phone_normalized="9876500004").count() == 1


def test_participant_lead_link_is_immutable(ready, dme, rms):
    pre = rotation.preview(actor=dme, event_id=ready.pk, rm_ids=ids(rms))
    rotation.commit(actor=dme, event_id=ready.pk, rm_ids=ids(rms), token=pre["token"])
    other = Lead.objects.exclude(
        pk=Participant.objects.get(phone_normalized="9876500001").lead_id
    ).first()
    with pytest.raises(Exception):  # noqa: B017 - trigger
        with connection.cursor() as cur:
            cur.execute(
                "UPDATE hr_iap_participant SET lead_id=%s WHERE phone_normalized='9876500001'",
                [other.pk],
            )


def test_rm_sees_assigned_leads_in_existing_workspace(ready, dme, rms, client_for):
    pre = rotation.preview(actor=dme, event_id=ready.pk, rm_ids=ids(rms))
    rotation.commit(actor=dme, event_id=ready.pk, rm_ids=ids(rms), token=pre["token"])
    first = sorted(rms, key=lambda e: e.pk)[0]
    names = [
        x["name"] for x in client_for(first.user).get("/api/v1/my-leads/").json().get("results", [])
    ] or [x["name"] for x in client_for(first.user).get("/api/v1/my-leads/").json()]
    assert "Asha Verma" in names


def test_role_boundaries(ready, hr, admin, rms, client_for):
    for user in (hr, admin, rms[0].user):
        with pytest.raises(HrIapNotAllowed):
            rotation.preview(actor=user, event_id=ready.pk, rm_ids=ids(rms))
    assert client_for(rms[0].user).get("/api/v1/hr-iap/dm/handovers/").status_code == 403
    assert client_for(hr).get("/api/v1/hr-iap/dm/rms/").status_code == 403


def test_not_ready_event_is_not_found_for_dm(confirmed, dme, rms):
    with pytest.raises(HrIapNotFound):
        rotation.preview(actor=dme, event_id=confirmed.pk, rm_ids=ids(rms))
