import pytest
from django.db import IntegrityError, connection, transaction

from apps.core.errors import ConflictError, FieldValidationError
from apps.hr_performance import services
from apps.hr_performance.errors import HrPerfNotAllowed, HrPerfNotFound
from apps.hr_performance.models import Event, IapEntry, Revision, RevisionState

pytestmark = pytest.mark.django_db


def test_draft_is_idempotent_and_one_live_revision(hr, period):
    first = services.open_draft(hr, period[0], period[1])
    again = services.open_draft(hr, period[0], period[1])
    assert first.pk == again.pk
    assert Revision.objects.filter(month=first.month).count() == 1


def test_future_month_refused(hr, period):
    with pytest.raises(FieldValidationError):
        services.open_draft(hr, period[0] + 1, period[1])


def test_entry_rules(hr, period, entry_data):
    revision = services.open_draft(hr, period[0], period[1])
    services.add_entry(hr, revision.pk, entry_data)
    with pytest.raises(FieldValidationError) as dup:  # same date + title
        services.add_entry(hr, revision.pk, entry_data)
    assert "title" in dup.value.fields
    with pytest.raises(FieldValidationError) as over:  # appointments > qualified leads
        services.add_entry(hr, revision.pk, {**entry_data, "title": "Other", "appointments": 99})
    assert "appointments" in over.value.fields
    with pytest.raises(FieldValidationError):  # outside the month
        services.add_entry(hr, revision.pk, {**entry_data, "title": "Old", "held_on": "2020-01-05"})
    with pytest.raises(FieldValidationError):  # negative / non-integer
        services.add_entry(hr, revision.pk, {**entry_data, "title": "Neg", "attendees": -1})
    with pytest.raises(FieldValidationError):
        services.add_entry(hr, revision.pk, {**entry_data, "title": "Frac", "attendees": "2.5"})


def test_submit_needs_evidence_or_explained_empty_month(hr, period, entry_data, upload):
    revision = services.open_draft(hr, period[0], period[1])
    with pytest.raises(FieldValidationError) as empty:
        services.submit(hr, revision.pk)
    assert "notes" in empty.value.fields
    services.add_entry(hr, revision.pk, entry_data)
    with pytest.raises(FieldValidationError) as no_proof:
        services.submit(hr, revision.pk)
    assert "evidence" in no_proof.value.fields
    services.add_evidence(hr, revision.pk, upload())
    assert services.submit(hr, revision.pk).state == RevisionState.SUBMITTED


def test_submitted_revision_is_frozen_for_hr(hr, submitted, entry_data):
    entry = submitted.entries.first()
    with pytest.raises(ConflictError):
        services.update_entry(hr, entry.pk, {"attendees": 99})
    with pytest.raises(ConflictError):
        services.add_entry(hr, submitted.pk, {**entry_data, "title": "Late"})
    with pytest.raises(ConflictError):
        services.update_notes(hr, submitted.pk, "changed")
    with pytest.raises(ConflictError):
        services.open_draft(hr, submitted.month.year, submitted.month.month)


def test_stale_version_is_refused(hr, period):
    revision = services.open_draft(hr, period[0], period[1])
    services.update_notes(hr, revision.pk, "first", expected_version=revision.version)
    with pytest.raises(ConflictError) as err:
        services.update_notes(hr, revision.pk, "second", expected_version=revision.version)
    assert err.value.code == "version_conflict"


def test_hr_sees_only_own(hr, hr_two, submitted):
    assert services.visible_revisions(hr).filter(pk=submitted.pk).exists()
    assert not services.visible_revisions(hr_two).filter(pk=submitted.pk).exists()
    with pytest.raises(HrPerfNotFound):
        services.get_visible_revision(hr_two, submitted.pk)
    with pytest.raises(HrPerfNotFound):  # cannot touch another HR's draft either
        services.update_notes(hr_two, submitted.pk, "x")


def test_hr_cannot_approve_own(hr, submitted):
    with pytest.raises(HrPerfNotAllowed):
        services.decide(hr, submitted.pk, "APPROVE")
    submitted.refresh_from_db()
    assert submitted.state == RevisionState.SUBMITTED


def test_boss_cannot_decide(boss, submitted):
    with pytest.raises(HrPerfNotAllowed):
        services.decide(boss, submitted.pk, "APPROVE")


def test_rejection_requires_reason_and_keeps_baseline(hr, approved, verifier, entry_data, upload):
    correction = services.open_draft(hr, approved.month.year, approved.month.month)
    assert correction.corrects_id == approved.pk
    services.update_entry(hr, correction.entries.first().pk, {"attendees": 77})
    services.add_evidence(hr, correction.pk, upload("new.pdf"))
    services.submit(hr, correction.pk)
    with pytest.raises(FieldValidationError):
        services.decide(verifier, correction.pk, "REJECT", "no")
    services.decide(verifier, correction.pk, "REJECT", "The sheet does not match the lead list.")
    correction.refresh_from_db()
    approved.refresh_from_db()
    assert correction.state == RevisionState.REJECTED
    assert approved.state == RevisionState.APPROVED  # baseline survives a rejection
    baseline = services.baseline_for(
        approved.month.employee_id, approved.month.year, approved.month.month
    )
    assert baseline.pk == approved.pk
    assert services.totals(baseline)["attendees"] == 30  # not the rejected 77


def test_pending_correction_does_not_replace_baseline(hr, approved, upload):
    correction = services.open_draft(hr, approved.month.year, approved.month.month)
    services.update_entry(hr, correction.entries.first().pk, {"attendees": 55})
    services.add_evidence(hr, correction.pk, upload("c.pdf"))
    services.submit(hr, correction.pk)
    baseline = services.baseline_for(
        approved.month.employee_id, approved.month.year, approved.month.month
    )
    assert baseline.pk == approved.pk
    assert services.totals(baseline)["attendees"] == 30


def test_correction_approval_supersedes_and_keeps_history(hr, approved, verifier, upload):
    correction = services.open_draft(hr, approved.month.year, approved.month.month)
    services.update_entry(hr, correction.entries.first().pk, {"attendees": 55})
    services.add_evidence(hr, correction.pk, upload("c.pdf"))
    services.submit(hr, correction.pk)
    services.decide(verifier, correction.pk, "APPROVE", "ok")
    approved.refresh_from_db()
    correction.refresh_from_db()
    assert approved.state == RevisionState.SUPERSEDED
    assert correction.state == RevisionState.APPROVED
    assert (
        services.totals(
            services.baseline_for(
                approved.month.employee_id, approved.month.year, approved.month.month
            )
        )["attendees"]
        == 55
    )
    assert (
        approved.entries.count() == 1 and approved.entries.first().attendees == 30
    )  # history intact
    kinds = list(Event.objects.filter(revision=approved).values_list("kind", flat=True))
    assert "APPROVED" in kinds and "SUPERSEDED" in kinds


def test_decide_twice_is_refused(approved, verifier_two):
    with pytest.raises(ConflictError):
        services.decide(verifier_two, approved.pk, "APPROVE")


def test_withdraw_keeps_baseline_and_row(hr, approved):
    correction = services.open_draft(hr, approved.month.year, approved.month.month)
    services.withdraw(hr, correction.pk)
    correction.refresh_from_db()
    assert correction.state == RevisionState.WITHDRAWN
    assert Revision.objects.filter(pk=approved.pk, state=RevisionState.APPROVED).exists()
    again = services.open_draft(hr, approved.month.year, approved.month.month)
    assert again.pk != correction.pk and again.revision_no == correction.revision_no + 1


def test_soft_removal_keeps_row(hr, period, entry_data):
    revision = services.open_draft(hr, period[0], period[1])
    entry = services.add_entry(hr, revision.pk, entry_data)
    services.remove_entry(hr, entry.pk)
    assert IapEntry.objects.filter(pk=entry.pk, removed=True).exists()
    assert services.totals(revision)["iap_count"] == 0


# ---- database guards (hold even when the services are bypassed) ----


def _raw_fails(sql, params=()):
    with pytest.raises(Exception) as err:
        with transaction.atomic(), connection.cursor() as cur:
            cur.execute(sql, params)
    assert (
        "hr_performance" in str(err.value)
        or "IAP entries" in str(err.value)
        or "Evidence" in str(err.value)
        or "illegal" in str(err.value)
    )


def test_database_blocks_delete_and_frozen_edits(approved):
    entry = approved.entries.first()
    _raw_fails("DELETE FROM hr_performance_revision WHERE id = %s", [approved.pk])
    _raw_fails("DELETE FROM hr_performance_iap_entry WHERE id = %s", [entry.pk])
    _raw_fails("UPDATE hr_performance_iap_entry SET attendees = 1 WHERE id = %s", [entry.pk])
    _raw_fails("UPDATE hr_performance_revision SET notes = 'x' WHERE id = %s", [approved.pk])
    _raw_fails("UPDATE hr_performance_revision SET state = 'DRAFT' WHERE id = %s", [approved.pk])
    _raw_fails("UPDATE hr_performance_event SET reason = 'x'")
    _raw_fails("DELETE FROM hr_performance_event")
    evidence = approved.evidence.first()
    _raw_fails("UPDATE hr_performance_evidence SET sha256 = 'x' WHERE id = %s", [evidence.pk])
    _raw_fails("DELETE FROM hr_performance_evidence WHERE id = %s", [evidence.pk])


def test_database_allows_only_one_baseline_and_one_live_revision(hr, approved):
    month_id = approved.month_id
    with pytest.raises(IntegrityError), transaction.atomic():
        Revision.objects.create(month_id=month_id, revision_no=90, state="APPROVED", created_by=hr)
    Revision.objects.create(month_id=month_id, revision_no=91, state="DRAFT", created_by=hr)
    with pytest.raises(IntegrityError), transaction.atomic():
        Revision.objects.create(month_id=month_id, revision_no=92, state="DRAFT", created_by=hr)
