from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.core.errors import FieldValidationError
from apps.core.timeutils import IST
from apps.hr_iap import services
from apps.hr_iap.errors import HrIapConflict
from apps.hr_iap.models import HrIapEvent, IapEvidence, Participant

from .conftest import PDF

pytestmark = pytest.mark.django_db


def upload(hr, ev, kind, name, content):
    return services.upload_evidence(
        actor=hr, event_id=ev.pk, kind=kind, upload=SimpleUploadedFile(name, content)
    )


def test_both_files_mandatory_before_submit(hr, held, private_media):
    with pytest.raises(FieldValidationError):
        services.submit_to_dm(actor=hr, event_id=held.pk)
    upload(hr, held, "ATTENDANCE_SHEET", "sheet.pdf", PDF)
    with pytest.raises(FieldValidationError):
        services.submit_to_dm(actor=hr, event_id=held.pk)
    held.refresh_from_db()
    assert held.status == "HELD" and held.handed_over_at is None


def test_upload_validation(hr, held, private_media):
    with pytest.raises(FieldValidationError):
        upload(hr, held, "ATTENDANCE_SHEET", "sheet.csv", b"a,b")
    with pytest.raises(FieldValidationError):
        upload(hr, held, "ATTENDANCE_SHEET", "sheet.pdf", b"not a pdf")
    with pytest.raises(FieldValidationError):
        upload(hr, held, "LEAD_LIST", "leads.csv", b"Name,Phone\nA,1\n")  # no ICP / consent columns
    with pytest.raises(FieldValidationError):
        upload(hr, held, "LEAD_LIST", "leads.pdf", PDF)


def test_submit_stores_private_evidence_register_and_server_timestamp(submitted):
    ev = submitted
    assert ev.status == "HANDED_OVER" and ev.handed_over_at is not None and ev.handed_over_by_id
    rows = {e.kind: e for e in IapEvidence.objects.filter(event=ev)}
    assert set(rows) == {"ATTENDANCE_SHEET", "LEAD_LIST"}
    for r in rows.values():
        assert (
            len(r.sha256) == 64
            and r.size_bytes
            and r.original_filename
            and r.file.name.startswith("hr-iap-evidence/")
        )
        assert r.uploaded_at <= ev.handed_over_at  # files were stored before the handover
    assert Participant.objects.filter(event=ev).count() == 5
    assert Participant.objects.filter(event=ev, consent=False).count() == 1
    assert ev.h05_credit is not None


def test_submit_is_idempotent_and_no_duplicate_evidence(hr, submitted):
    again = services.submit_to_dm(actor=hr, event_id=submitted.pk)
    assert again.handed_over_at == submitted.handed_over_at and Participant.objects.count() == 5
    assert IapEvidence.objects.filter(event=submitted).count() == 2


def test_evidence_frozen_after_handover(hr, submitted, private_media):
    with pytest.raises(HrIapConflict):
        upload(hr, submitted, "ATTENDANCE_SHEET", "sheet2.pdf", PDF + b"x")


def test_replacement_before_handover_keeps_one_row_and_history(hr, held, private_media):
    upload(hr, held, "ATTENDANCE_SHEET", "a.pdf", PDF)
    upload(hr, held, "ATTENDANCE_SHEET", "a.pdf", PDF)  # same file: nothing duplicated
    upload(hr, held, "ATTENDANCE_SHEET", "b.pdf", PDF + b"\n%%EOF")
    assert IapEvidence.objects.filter(event=held, kind="ATTENDANCE_SHEET").count() == 1
    assert held.transitions.filter(action="evidence_replaced").count() == 1


# ---- H05 facts --------------------------------------------------------------------------------
def make_event(
    hr,
    *,
    attendees=30,
    minimum=25,
    end=time(16, 30),
    handed_delta=timedelta(hours=1),
    day=None,
    handed=True,
):
    day = day or date(2026, 12, 8)  # a Tuesday
    ev = HrIapEvent.objects.create(
        prospect=__import__(
            "apps.hr_iap.models", fromlist=["PreIapProspect"]
        ).PreIapProspect.objects.create(
            org_name="O", contact_person="c", mobile="9829011111", owner=hr.employee, created_by=hr
        ),
        org_name="O",
        hr_owner=hr.employee,
        created_by=hr,
        status="HANDED_OVER",
        actual_date=day,
        actual_start=time(10, 0),
        actual_end=end,
        actual_attendees=attendees,
        min_attendees_snapshot=minimum,
        handed_over_at=(datetime.combine(day, end, tzinfo=IST) + handed_delta) if handed else None,
    )
    return ev


def test_h05_on_time_same_day(hr):
    ev = make_event(hr, handed_delta=timedelta(hours=2))
    assert services.h05_facts(ev)[:2] == (True, Decimal("1.00"))


def test_h05_after_6pm_deadline_is_10am_next_working_day(hr):
    ev = make_event(hr, end=time(19, 0), handed_delta=timedelta(hours=14))  # Wed 09:00
    assert services.h05_deadline(ev) == datetime(2026, 12, 9, 10, 0, tzinfo=IST)
    assert services.h05_facts(ev)[:2] == (True, Decimal("1.00"))
    late = make_event(hr, end=time(19, 0), handed_delta=timedelta(hours=16))  # Wed 11:00
    assert services.h05_facts(late)[:2] == (True, Decimal("0.50"))


def test_h05_deadline_skips_holiday_and_weekend_using_company_calendar(hr):
    from apps.calendars import services as cal

    friday = date(2026, 12, 11)
    ev = make_event(hr, end=time(19, 0), day=friday)
    nxt = cal.next_working_day(friday)
    assert services.h05_deadline(ev).date() == nxt and nxt > friday + timedelta(days=0)
    assert nxt.weekday() != 6  # never a Sunday


def test_h05_late_within_48h_half_credit_beyond_zero(hr):
    ev = make_event(hr, handed_delta=timedelta(hours=40))
    assert services.h05_facts(ev)[:2] == (True, Decimal("0.50"))
    ev2 = make_event(hr, handed_delta=timedelta(hours=49))
    assert services.h05_facts(ev2)[:2] == (True, Decimal("0"))


def test_h05_ineligible_below_snapshot_or_missing_evidence(hr):
    assert services.h05_facts(make_event(hr, attendees=24))[:2] == (False, Decimal("0"))
    assert services.h05_facts(make_event(hr, attendees=25))[:2] == (
        True,
        Decimal("1.00"),
    )  # equal passes
    assert services.h05_facts(make_event(hr, handed=False))[:2] == (False, Decimal("0"))


def test_h05_uses_snapshot_not_current_kra(hr, plan_with_h05):
    ev = make_event(hr, attendees=30, minimum=25)
    plan_with_h05(min_attendees=50)  # later, stricter KRA must not change this event
    assert services.h05_facts(ev)[0] is True


def test_month_ordering_flags_last_two_of_four(hr):
    base = date(2026, 12, 1)
    evs = [make_event(hr, day=base + timedelta(days=i)) for i in (1, 2, 3, 4, 7)]
    services.recompute_month(hr.employee, 2026, 12)
    for e in evs:
        e.refresh_from_db()
    assert [e.month_order for e in evs] == [1, 2, 3, 4, 5]
    assert [e.revenue_share_reference for e in evs] == [False, False, True, True, False]
