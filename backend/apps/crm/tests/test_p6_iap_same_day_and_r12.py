"""P6 (owner decisions, 27 Oct 2026, 20:47).

Same-day IAP filing: one IAP engagement may hold several genuine sessions (batches) on one day,
so distinct sessions filed the same day are allowed. The SAME actual session - same IAP, same
day, same signed attendance sheet - is never filed twice. A scheduled IAP is linked to at most
one filed session; when other sessions were filed directly that day, the RM links the plan to
the one it was or confirms it was a different session.

R12: EXCLUDE_REJECTED stays the interim mode; the VERIFIED_ONLY shadow is reviewed on the date
in settings (informational). There is no automatic switch: a mode without a recorded approval is
a system-check error (crm.E012). Finalized KRA months are never recalculated."""

from datetime import date, datetime

import pytest
import time_machine
from django.test import override_settings

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.core.timeutils import IST
from apps.crm import checks, dashboards
from apps.crm import services as crm
from apps.crm.models import IapScheduledSession, IapSession
from apps.performance import metrics

pytestmark = pytest.mark.django_db
SESSIONS = "/api/v1/crm/iaps/{}/sessions/"
NOW = (2026, 11, 2, 9, 0)


def at(*parts):
    return time_machine.travel(datetime(*parts, tzinfo=IST), tick=False)


def iso(*parts):
    return datetime(*parts, tzinfo=IST).isoformat()


@pytest.fixture
def rm(rm_emp, client_for):
    return client_for(rm_emp.user)


@pytest.fixture
def iap(rm_emp):
    with at(2026, 11, 1, 10, 0):
        return crm.create_iap(actor=rm_emp.user, company="Acme Hospital")


def _direct(api, iap, sheet, held_on="2026-11-05", when=(2026, 11, 5, 19, 0), **extra):
    with at(*when):
        return api.post(
            SESSIONS.format(iap.pk),
            {
                "held_on": held_on,
                "attendee_count": 20,
                "attendance_evidence_ref": sheet,
                "lead_list_evidence_ref": "Leads",
                **extra,
            },
            format="json",
        )


def _schedule(api, iap, start=(2026, 11, 5, 10, 0), end=(2026, 11, 5, 12, 0)):
    with at(*NOW):
        response = api.post(
            f"/api/v1/crm/iaps/{iap.pk}/schedule/",
            {
                "starts_at": iso(*start),
                "ends_at": iso(*end),
                "topic": "Retirement planning",
                "venue": "Auditorium",
                "mode": "IN_PERSON",
                "expected_attendees": 25,
            },
            format="json",
        )
    assert response.status_code == 201, response.content
    return response.json()


def _file(api, plan, sheet, version=1, when=(2026, 11, 5, 19, 0), **extra):
    with at(*when):
        return api.post(
            f"/api/v1/crm/iap-schedule/{plan['id']}/file/",
            {
                "version": version,
                "held_on": "2026-11-05",
                "attendee_count": 22,
                "attendance_evidence_ref": sheet,
                "lead_list_evidence_ref": "Leads",
                **extra,
            },
            format="json",
        )


def _link(api, plan, session_id, version=1, when=(2026, 11, 5, 19, 30)):
    with at(*when):
        return api.post(
            f"/api/v1/crm/iap-schedule/{plan['id']}/link/",
            {"version": version, "session": session_id},
            format="json",
        )


def _r12(rm_emp):
    with at(2026, 12, 1, 9, 0):
        return metrics.compute("RM_R12", dashboards.month_context(rm_emp, 2026, 11))


# --- same-day filing ---------------------------------------------------------------------------


def test_distinct_sessions_of_one_iap_on_the_same_day_are_all_filed(rm, iap, rm_emp):
    """Morning and afternoon batches: two attendance sheets, two sessions, both count."""
    morning = _direct(rm, iap, "Sheet batch 1")
    afternoon = _direct(rm, iap, "Sheet batch 2", when=(2026, 11, 5, 19, 5))
    assert (morning.status_code, afternoon.status_code) == (201, 201), afternoon.content
    assert IapSession.objects.filter(engagement=iap, held_on=date(2026, 11, 5)).count() == 2
    with override_settings(IAP_R12_COUNTING="FILED"):
        assert _r12(rm_emp).actual == 2


@pytest.mark.parametrize("again", ["Sheet batch 1", "  sheet   BATCH 1 "])
def test_the_same_session_is_never_filed_twice(again, rm, iap):
    first = _direct(rm, iap, "Sheet batch 1")
    twice = _direct(rm, iap, again, when=(2026, 11, 5, 20, 0))
    assert twice.status_code == 409
    body = twice.json()
    assert body["code"] == "iap_session_duplicate"
    assert body["fields"]["existing_session"] == [str(first.json()["id"])]
    assert IapSession.objects.count() == 1


def test_the_same_sheet_reference_on_another_day_or_iap_is_a_different_session(rm, iap, rm_emp):
    _direct(rm, iap, "Sheet A")
    with at(2026, 11, 1, 10, 0):
        other = crm.create_iap(actor=rm_emp.user, company="Beta Corp")
    assert (
        _direct(rm, iap, "Sheet A", held_on="2026-11-06", when=(2026, 11, 6, 19, 0)).status_code
        == 201
    )
    assert _direct(rm, other, "Sheet A").status_code == 201
    assert IapSession.objects.count() == 3


def test_a_rejected_session_is_corrected_not_filed_again(rm, iap, make_user, client_for):
    rejected = _direct(rm, iap, "Sheet batch 1").json()
    hr = client_for(make_user(roles.HR, email="hr-p6@example.com"))
    with at(2026, 11, 6, 10, 0):
        assert (
            hr.post(
                f"/api/v1/crm/iap-sessions/{rejected['id']}/decide/",
                {"decision": "REJECTED", "reason": "Sheet unsigned"},
                format="json",
            ).status_code
            == 200
        )
    fresh = _direct(rm, iap, "Sheet batch 1", when=(2026, 11, 6, 11, 0))
    assert fresh.status_code == 409 and fresh.json()["code"] == "iap_session_duplicate"
    corrected = _direct(
        rm, iap, "Sheet batch 1", when=(2026, 11, 6, 11, 5), corrects=rejected["id"]
    )
    assert corrected.status_code == 201, corrected.content
    # the correction now stands for that session: filing the sheet again is still a duplicate
    again = _direct(rm, iap, "Sheet batch 1", when=(2026, 11, 6, 11, 10))
    assert again.status_code == 409
    assert again.json()["fields"]["existing_session"] == [str(corrected.json()["id"])]


# --- scheduled IAPs ----------------------------------------------------------------------------


def test_a_plan_filed_with_a_sheet_already_filed_is_linked_not_duplicated(rm, iap):
    plan = _schedule(rm, iap)
    direct = _direct(rm, iap, "Sheet batch 1").json()
    twice = _file(rm, plan, "Sheet batch 1")
    assert twice.status_code == 409 and twice.json()["code"] == "iap_session_duplicate"
    assert twice.json()["fields"]["linkable_session"] == [str(direct["id"])]
    linked = _link(rm, plan, direct["id"])
    assert linked.status_code == 200 and linked.json()["filed_session"] == direct["id"]
    assert IapSession.objects.count() == 1
    # a second plan cannot be filed as, or linked to, the same session
    second = _schedule(rm, iap, start=(2026, 11, 5, 14, 0), end=(2026, 11, 5, 16, 0))
    dup = _file(rm, second, "Sheet batch 1", when=(2026, 11, 5, 19, 40))
    assert dup.status_code == 409 and dup.json()["code"] == "iap_session_duplicate"
    assert "linkable_session" not in dup.json()["fields"]
    taken = _link(rm, second, direct["id"], when=(2026, 11, 5, 19, 45))
    assert taken.status_code == 409 and taken.json()["code"] == "iap_session_already_linked"


def test_a_different_batch_is_filed_after_the_rm_confirms_it(rm, iap, rm_emp):
    plan = _schedule(rm, iap)
    direct = _direct(rm, iap, "Sheet morning").json()
    asked = _file(rm, plan, "Sheet afternoon")
    assert asked.status_code == 409 and asked.json()["code"] == "iap_same_day_session_filed"
    assert asked.json()["fields"]["same_day_sessions"] == [str(direct["id"])]
    assert IapScheduledSession.objects.get().status == "SCHEDULED"
    filed = _file(rm, plan, "Sheet afternoon", confirm_distinct=True)
    assert filed.status_code == 200, filed.content
    assert filed.json()["status"] == "FILED"
    assert filed.json()["filed_session"] not in (None, direct["id"])
    assert IapSession.objects.count() == 2
    log = AuditLog.objects.get(action="crm.iap_scheduled_session_filed")
    assert log.new_value["confirmed_distinct_from"] == [direct["id"]]
    with override_settings(IAP_R12_COUNTING="FILED"):
        assert _r12(rm_emp).actual == 2


def test_two_planned_batches_on_one_day_are_filed_without_questions(rm, iap):
    """A session already linked to another plan is known to be distinct: no confirmation."""
    morning = _schedule(rm, iap)
    afternoon = _schedule(rm, iap, start=(2026, 11, 5, 14, 0), end=(2026, 11, 5, 16, 0))
    assert _file(rm, morning, "Sheet morning").status_code == 200
    second = _file(rm, afternoon, "Sheet afternoon", when=(2026, 11, 5, 19, 10))
    assert second.status_code == 200, second.content
    assert IapSession.objects.count() == 2
    assert set(IapScheduledSession.objects.values_list("status", flat=True)) == {"FILED"}


def test_a_plan_is_linked_to_at_most_one_session(rm, iap):
    plan = _schedule(rm, iap)
    assert _file(rm, plan, "Sheet morning").status_code == 200
    other = _direct(rm, iap, "Sheet afternoon").json()
    assert _file(rm, plan, "Sheet evening", version=2).status_code == 409
    assert _link(rm, plan, other["id"], version=2).status_code == 409
    assert IapScheduledSession.objects.get().filed_session_id != other["id"]


# --- R12: interim mode, review date, no automatic switch ---------------------------------------


def test_the_interim_mode_and_its_review_date_are_configured():
    from django.conf import settings

    assert settings.IAP_R12_COUNTING == "EXCLUDE_REJECTED"
    assert settings.IAP_R12_REVIEW_DUE_ON == "2026-11-30"
    assert checks.check_r12_mode_approval(None) == []


def test_the_mode_does_not_switch_by_itself_after_the_review_date():
    with at(2026, 12, 15, 10, 0):
        assert crm.iap_r12_mode() == "EXCLUDE_REJECTED"
        assert checks.check_r12_mode_approval(None) == []


@pytest.mark.parametrize(
    "approval",
    [
        None,
        {
            "mode": "EXCLUDE_REJECTED",
            "approved_by": "Owner",
            "approved_on": "2026-10-27",
            "impact_review": "Interim",
        },  # the old record does not cover a new mode
        {
            "mode": "VERIFIED_ONLY",
            "approved_by": "Boss",
            "approved_on": "2026-12-01",
            "impact_review": "  ",
        },  # no documented impact review
    ],
)
def test_a_mode_switch_without_a_recorded_approval_is_a_check_error(approval):
    with override_settings(IAP_R12_COUNTING="VERIFIED_ONLY", IAP_R12_MODE_APPROVAL=approval):
        errors = checks.check_r12_mode_approval(None)
    assert [e.id for e in errors] == ["crm.E012"]


def test_an_approved_and_reviewed_switch_passes_the_check():
    approval = {
        "mode": "VERIFIED_ONLY",
        "approved_by": "Boss",
        "approved_on": "2026-12-01",
        "impact_review": "Impact review document ref",
    }
    with override_settings(IAP_R12_COUNTING="VERIFIED_ONLY", IAP_R12_MODE_APPROVAL=approval):
        assert checks.check_r12_mode_approval(None) == []


@override_settings(
    IAP_R12_COUNTING="SOMETHING_ELSE",
    IAP_R12_MODE_APPROVAL={
        "mode": "SOMETHING_ELSE",
        "approved_by": "x",
        "approved_on": "x",
        "impact_review": "x",
    },
)
def test_an_unknown_mode_is_a_check_error_too():
    assert [e.id for e in checks.check_r12_mode_approval(None)] == ["crm.E012"]
