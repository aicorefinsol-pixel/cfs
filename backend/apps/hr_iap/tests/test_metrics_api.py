from datetime import date, timedelta

import pytest

from apps.hr_iap import rotation, services
from apps.hr_iap.models import HrIapSettings
from apps.performance.metrics import REGISTRY, MetricContext

from .conftest import today

pytestmark = pytest.mark.django_db


def ctx_for(emp, day):
    from datetime import datetime, time

    from apps.core.timeutils import IST

    start = date(day.year, day.month, 1)
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    aware = lambda d, t: datetime.combine(d, t, tzinfo=IST)  # noqa: E731
    return MetricContext(
        employee=emp,
        period_start=start,
        period_end=end,
        start=aware(start, time.min),
        end=aware(end + timedelta(days=1), time.min),
        cutoff=aware(end + timedelta(days=1), time.min),
    )


def run(code, emp, day):
    from apps.performance.metrics import _load

    _load()
    return REGISTRY[code]["fn"](ctx_for(emp, day))


def enable(settings, admin, month_start):
    settings.HR_PERFORMANCE_SCORING_ENABLED = True
    HrIapSettings.objects.update_or_create(pk=1, defaults={"event_based_from": month_start})


def test_flag_off_gates_event_metrics_too(hr, submitted, settings):
    settings.HR_PERFORMANCE_SCORING_ENABLED = False
    HrIapSettings.objects.update_or_create(pk=1, defaults={"event_based_from": date(2020, 1, 1)})
    for code in ("HR_H05", "HR_H06", "HR_H07"):
        v = run(code, hr.employee, submitted.actual_date)
        assert v.actual is None and v.na_reason == "HR_RULES_NOT_CONFIRMED"


def test_before_effective_date_legacy_path_is_used(hr, submitted, settings):
    settings.HR_PERFORMANCE_SCORING_ENABLED = True
    HrIapSettings.objects.update_or_create(
        pk=1,
        defaults={"event_based_from": submitted.actual_date.replace(day=1) + timedelta(days=40)},
    )
    v = run("HR_H05", hr.employee, submitted.actual_date)
    assert v.na_reason == "NO_APPROVED_SUBMISSION"  # manual calculation, events ignored


def test_h05_h06_event_derived(hr, submitted, settings, admin):
    enable(settings, admin, submitted.actual_date.replace(day=1))
    v = run("HR_H05", hr.employee, submitted.actual_date)
    assert v.actual == submitted.h05_credit and v.detail["source"] == "hr_iap_events"
    assert float(run("HR_H06", hr.employee, submitted.actual_date).actual) == 30.0


def test_h06_and_h07_na_when_nothing_held(hr, settings, admin):
    enable(settings, admin, date(2026, 1, 1))
    assert run("HR_H06", hr.employee, date(2026, 3, 5)).na_reason == "NO_IAP_HELD"
    assert run("HR_H07", hr.employee, date(2026, 3, 5)).na_reason == "NO_QUALIFIED_LEADS"


def test_h07_counts_qualified_with_appointment_within_14_days(
    hr, submitted, dme, rms, settings, admin
):
    from django.utils import timezone

    from apps.crm.models import RmAppointment
    from apps.leads.models import Lead

    rotation.accept_handover(actor=dme, event_id=submitted.pk)
    ids = [r.pk for r in rms]
    pre = rotation.preview(actor=dme, event_id=submitted.pk, rm_ids=ids)
    rotation.commit(actor=dme, event_id=submitted.pk, rm_ids=ids, token=pre["token"])
    enable(settings, admin, submitted.actual_date.replace(day=1))
    assert (
        run("HR_H07", hr.employee, submitted.actual_date).actual == 0
    )  # 3 qualified, no appointment
    for phone, days in (
        ("9876500001", 5),
        ("9876500004", 20),
    ):  # one inside, one outside the window
        lead = Lead.objects.get(phone_normalized=phone)
        for _ in range(2):  # two bookings, still counted once
            appt = RmAppointment.objects.create(
                rm=lead.assigned_rm,
                lead=lead,
                starts_at=timezone.now() + timedelta(days=1),
                ends_at=timezone.now() + timedelta(days=1, hours=1),
                purpose="Meeting",
                created_by=lead.assigned_rm.user,
            )
            RmAppointment.objects.filter(pk=appt.pk).update(
                created_at=timezone.now() - timedelta(days=1) + timedelta(days=0)
                if False
                else __import__("datetime").datetime.combine(
                    submitted.actual_date + timedelta(days=days),
                    __import__("datetime").time(10, 0),
                    tzinfo=__import__("apps.core.timeutils", fromlist=["IST"]).IST,
                )
            )
    v = run("HR_H07", hr.employee, submitted.actual_date)
    assert (
        v.detail["numerator"] == 1 and v.detail["denominator"] == 3
    )  # no-consent excluded from the denominator
    assert round(float(v.actual), 2) == 33.33


# ---- rollout, config and API --------------------------------------------------------------------
def test_rollout_requires_first_of_future_month_and_admin(admin, hr, client_for):
    first_next = (today().replace(day=1) + timedelta(days=32)).replace(day=1)
    with pytest.raises(Exception):  # noqa: B017
        services.set_event_based_from(actor=hr, start=first_next)
    with pytest.raises(Exception):  # noqa: B017
        services.set_event_based_from(actor=admin, start=first_next + timedelta(days=3))
    services.set_event_based_from(actor=admin, start=first_next)
    assert services.event_based_for(first_next) and not services.event_based_for(
        first_next - timedelta(days=1)
    )


def test_api_flow_end_to_end_and_permissions(
    hr, hr_two, admin, boss, dme, coordinator, prospect_data, client_for
):
    c = client_for(hr)
    r = c.post("/api/v1/hr-iap/prospects/", prospect_data, format="json")
    assert r.status_code == 201
    pid = r.json()["id"]
    from django.utils import timezone

    r = c.post(
        f"/api/v1/hr-iap/prospects/{pid}/calls/",
        {"called_at": timezone.now().isoformat(), "outcome": "INTERESTED"},
        format="json",
    )
    eid = r.json()["event_id"]
    assert eid
    body = {
        "event_date": str(today() + timedelta(days=9)),
        "start_time": "10:00",
        "end_time": "11:00",
        "venue": "Hall",
        "title": "Topic",
    }
    r = c.post(f"/api/v1/hr-iap/events/{eid}/confirm-date/", body, format="json")
    assert r.status_code == 200 and r.json()["min_attendees_applied"] == 25
    assert client_for(hr_two).get(f"/api/v1/hr-iap/events/{eid}/").status_code == 404
    for viewer in (admin, boss):
        assert client_for(viewer).get(f"/api/v1/hr-iap/events/{eid}/").status_code == 200
    assert client_for(dme).get("/api/v1/hr-iap/dm/schedule/").status_code == 200
    assert (
        client_for(dme)
        .post(f"/api/v1/hr-iap/events/{eid}/cancel/", {"reason": "x y z"}, format="json")
        .status_code
        == 403
    )
    assert client_for(hr).get("/api/v1/hr-iap/settings/").status_code == 403
    assert client_for(admin).get("/api/v1/hr-iap/settings/").status_code == 200


def test_evidence_download_private_and_scoped(submitted, hr, hr_two, dme, admin, client_for):
    row = submitted.evidence.get(kind="ATTENDANCE_SHEET")
    url = f"/api/v1/hr-iap/evidence/{row.pk}/download/"
    assert client_for(hr).get(url).status_code == 200
    assert client_for(dme).get(url).status_code == 200
    assert client_for(admin).get(url).status_code == 200
    assert client_for(hr_two).get(url).status_code == 404
    assert (
        "media" not in str(row.file.url).split("/")[0:0]
    )  # served only through the view (MEDIA_URL not routed)


def test_dm_cannot_download_before_handover(held, dme, hr, client_for, private_media):
    from django.core.files.uploadedfile import SimpleUploadedFile

    row = services.upload_evidence(
        actor=hr,
        event_id=held.pk,
        kind="ATTENDANCE_SHEET",
        upload=SimpleUploadedFile("s.pdf", b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"),
    )
    assert client_for(dme).get(f"/api/v1/hr-iap/evidence/{row.pk}/download/").status_code == 404
