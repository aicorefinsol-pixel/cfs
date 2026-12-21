"""Deleting one attachment: only by the user who uploaded it, nothing else changes."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.accounts import roles
from apps.audit.models import AuditLog
from apps.crm.tests.intake_support import restrict
from apps.tasks.models import CompletionReviewRequest, Task, TaskAttachment, TaskComment

TASKS = "/api/v1/tasks/"
pytestmark = pytest.mark.django_db
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
PDF = b"%PDF-1.4\n%%EOF\n"


def _upload(client, task, name="proof.png", content=PNG):
    response = client.post(
        f"{TASKS}{task.pk}/attachments/",
        {"file": SimpleUploadedFile(name, content)},
        format="multipart",
    )
    assert response.status_code == 201
    return response.json()["id"]


def _url(task, attachment_id):
    return f"{TASKS}{task.pk}/attachments/{attachment_id}/"


@pytest.fixture
def task(ops, new_task):
    return new_task(ops["manager"], ops["rahul_emp"])


def test_the_uploader_deletes_only_that_attachment(
    client_for, ops, task, django_capture_on_commit_callbacks
):
    keep = _upload(client_for(ops["manager"]), task, "keep.pdf", PDF)
    mine = _upload(client_for(ops["rahul"]), task)
    client_for(ops["rahul"]).post(f"{TASKS}{task.pk}/comments/", {"body": "note"})
    stored = TaskAttachment.objects.get(pk=mine)
    storage, name = stored.file.storage, stored.file.name
    assert storage.exists(name)
    before = Task.objects.get(pk=task.pk)

    with django_capture_on_commit_callbacks(execute=True):
        response = client_for(ops["rahul"]).delete(_url(task, mine))

    assert response.status_code == 204
    assert not TaskAttachment.objects.filter(pk=mine).exists()
    assert not storage.exists(name)  # the file left storage
    assert TaskAttachment.objects.filter(pk=keep).exists()  # the other file stays
    assert TaskComment.objects.filter(task=task).count() == 1  # comments stay
    after = Task.objects.get(pk=task.pk)
    assert (after.title, after.description, after.status, after.version) == (
        before.title,
        before.description,
        before.status,
        before.version,
    )
    assert [
        a["id"] for a in client_for(ops["rahul"]).get(f"{TASKS}{task.pk}/attachments/").json()
    ] == [keep]


def test_the_deletion_is_audited_with_the_file_and_the_uploader(client_for, ops, task):
    mine = _upload(client_for(ops["rahul"]), task)
    client_for(ops["rahul"]).delete(_url(task, mine))
    row = AuditLog.objects.get(action="task.attachment_deleted")
    assert (row.entity_type, row.entity_id) == ("task", str(task.pk))
    assert row.actor_user_id == ops["rahul"].pk
    assert row.old_value["attachment_id"] == mine
    assert row.old_value["original_filename"] == "proof.png"
    assert row.old_value["uploaded_by_id"] == ops["rahul"].pk
    assert row.old_value["uploaded_by_email"] == ops["rahul"].email
    assert row.old_value["sha256"]


def test_another_employee_cannot_delete_it_even_the_assignee_or_the_manager(client_for, ops, task):
    by_rahul = _upload(client_for(ops["rahul"]), task)
    assert client_for(ops["manager"]).delete(_url(task, by_rahul)).status_code == 403
    mine = _upload(client_for(ops["manager"]), task, "m.pdf", PDF)
    assert client_for(ops["rahul"]).delete(_url(task, mine)).status_code == 403
    assert TaskAttachment.objects.filter(pk__in=[by_rahul, mine]).count() == 2
    assert not AuditLog.objects.filter(action="task.attachment_deleted").exists()


def test_a_user_who_cannot_see_the_task_gets_404(client_for, ops, task):
    mine = _upload(client_for(ops["rahul"]), task)
    assert client_for(ops["amit"]).delete(_url(task, mine)).status_code == 404
    assert TaskAttachment.objects.filter(pk=mine).exists()


def test_hr_is_view_only_and_cannot_delete(client_for, staff, ops, task):
    hr, _ = staff(roles.HR, department="HR")
    mine = _upload(client_for(ops["rahul"]), task)
    assert client_for(hr).delete(_url(task, mine)).status_code == 403
    assert TaskAttachment.objects.filter(pk=mine).exists()


def test_an_id_from_another_task_cannot_be_reached_through_this_task(
    client_for, ops, task, new_task
):
    other = new_task(ops["manager"], ops["rahul_emp"])
    foreign = _upload(client_for(ops["rahul"]), other)
    assert client_for(ops["rahul"]).delete(_url(task, foreign)).status_code == 404
    assert client_for(ops["rahul"]).delete(_url(task, 999999)).status_code == 404
    assert TaskAttachment.objects.filter(pk=foreign).exists()


def test_the_evidence_of_a_completion_request_cannot_be_deleted(client_for, ops, task):
    mine = _upload(client_for(ops["rahul"]), task)
    CompletionReviewRequest.objects.create(
        task=task,
        requested_by=ops["rahul"],
        claimed_completed_at=timezone.now(),
        reason="r",
        work_completed="w",
        outcome="o",
        remarks="m",
        evidence=TaskAttachment.objects.get(pk=mine),
    )
    response = client_for(ops["rahul"]).delete(_url(task, mine))
    assert response.status_code == 409
    assert response.json()["code"] == "attachment_in_use"
    assert TaskAttachment.objects.filter(pk=mine).exists()


def test_a_dm_uploader_can_delete_their_own_file(client_for, staff, ops, new_task):
    dm, dm_emp = staff(roles.EMPLOYEE, department="OPS")
    restrict(dm, "role")
    dm = type(dm).objects.get(pk=dm.pk)
    task = new_task(ops["manager"], dm_emp)
    mine = _upload(client_for(dm), task)
    assert client_for(dm).delete(_url(task, mine)).status_code == 204
    other = _upload(client_for(ops["manager"]), task, "m.pdf", PDF)
    assert client_for(dm).delete(_url(task, other)).status_code == 403


def test_the_anonymous_caller_is_refused(api_client, ops, task, client_for):
    mine = _upload(client_for(ops["rahul"]), task)
    assert api_client.delete(_url(task, mine)).status_code in (401, 403)
    assert TaskAttachment.objects.filter(pk=mine).exists()


def test_the_list_tells_each_reader_which_files_they_may_delete(client_for, ops, task):
    mine = _upload(client_for(ops["rahul"]), task)
    theirs = _upload(client_for(ops["manager"]), task, "m.pdf", PDF)
    as_rahul = _flags(client_for(ops["rahul"]), task)
    as_manager = _flags(client_for(ops["manager"]), task)
    assert as_rahul == {mine: True, theirs: False}
    assert as_manager == {mine: False, theirs: True}


def _flags(client, task):
    rows = client.get(f"{TASKS}{task.pk}/attachments/").json()
    return {a["id"]: a["can_delete"] for a in rows}


# --- ownership survives reassignment; access is still required -----------------------------


def _reassign(actor, task, assignee):
    from apps.tasks import services

    task.refresh_from_db()
    services.reassign_task(actor=actor, task=task, version=task.version, assigned_to=assignee)


def test_a_creator_who_uploaded_can_delete_after_the_task_is_reassigned(
    client_for, staff, ops, new_task, grant_assign, django_capture_on_commit_callbacks
):
    creator, _ = staff(roles.EMPLOYEE, department="OPS")
    creator = grant_assign(creator)
    task = new_task(creator, ops["rahul_emp"])
    mine = _upload(client_for(creator), task)
    _reassign(ops["manager"], task, ops["amit_emp"])  # a new assignee takes over
    with django_capture_on_commit_callbacks(execute=True):
        assert client_for(creator).delete(_url(task, mine)).status_code == 204
    assert not TaskAttachment.objects.filter(pk=mine).exists()
    assert AuditLog.objects.filter(action="task.attachment_deleted").count() == 1


def test_a_former_assignee_who_keeps_view_access_can_delete_their_own_file(
    client_for, staff, ops, new_task, django_capture_on_commit_callbacks
):
    from django.contrib.auth.models import Permission

    task = new_task(ops["manager"], ops["rahul_emp"])
    mine = _upload(client_for(ops["rahul"]), task)
    client_for(ops["rahul"]).post(f"{TASKS}{task.pk}/comments/", {"body": "kept"})
    _reassign(ops["manager"], task, ops["amit_emp"])
    # without any access to the reassigned task the former assignee cannot reach the file
    assert client_for(ops["rahul"]).delete(_url(task, mine)).status_code == 404
    assert TaskAttachment.objects.filter(pk=mine).exists()
    # team-view access (no right to comment or manage) is enough to keep ownership usable
    ops["rahul"].user_permissions.add(
        Permission.objects.get(codename="view_team_tasks", content_type__app_label="tasks")
    )
    rahul = type(ops["rahul"]).objects.get(pk=ops["rahul"].pk)
    assert client_for(rahul).post(f"{TASKS}{task.pk}/comments/", {"body": "x"}).status_code == 403
    with django_capture_on_commit_callbacks(execute=True):
        assert client_for(rahul).delete(_url(task, mine)).status_code == 204
    assert not TaskAttachment.objects.filter(pk=mine).exists()
    assert TaskComment.objects.filter(task=task, body="kept").exists()
    row = AuditLog.objects.get(action="task.attachment_deleted")
    assert row.old_value["uploaded_by_id"] == rahul.pk
    assert row.actor_user_id == rahul.pk


def test_nobody_gets_a_blanket_right_over_someone_elses_file_after_reassignment(
    client_for, staff, ops, task
):
    admin, _ = staff(roles.ADMIN, department="OPS")
    hr, _ = staff(roles.HR, department="HR")
    mine = _upload(client_for(ops["rahul"]), task)
    _reassign(ops["manager"], task, ops["amit_emp"])
    new_assignee = client_for(ops["amit"])
    for caller in (ops["manager"], admin, hr, ops["amit"]):
        assert client_for(caller).delete(_url(task, mine)).status_code == 403, caller.email
    assert new_assignee.get(f"{TASKS}{task.pk}/attachments/").status_code == 200
    assert TaskAttachment.objects.filter(pk=mine).exists()
    assert not AuditLog.objects.filter(action="task.attachment_deleted").exists()


def test_reassignment_keeps_the_uploader_on_the_attachment(client_for, ops, task):
    mine = _upload(client_for(ops["rahul"]), task)
    _reassign(ops["manager"], task, ops["amit_emp"])
    assert TaskAttachment.objects.get(pk=mine).uploaded_by_id == ops["rahul"].pk
    flags = _flags(client_for(ops["manager"]), task)
    assert flags == {mine: False}


# --- completion evidence: no delete offer, 409 on the API, nothing lost -------------------


def _use_as_evidence(user, task, attachment_id):
    return CompletionReviewRequest.objects.create(
        task=task,
        requested_by=user,
        claimed_completed_at=timezone.now(),
        reason="r",
        work_completed="w",
        outcome="o",
        remarks="m",
        evidence=TaskAttachment.objects.get(pk=attachment_id),
    )


def test_an_ordinary_file_offers_delete_but_the_evidence_file_does_not(client_for, ops, task):
    ordinary = _upload(client_for(ops["rahul"]), task, "plain.png")
    evidence = _upload(client_for(ops["rahul"]), task, "evidence.png")
    _use_as_evidence(ops["rahul"], task, evidence)
    # the uploader of both sees a delete offer only for the ordinary one
    assert _flags(client_for(ops["rahul"]), task) == {ordinary: True, evidence: False}
    # nobody else is offered either
    assert _flags(client_for(ops["manager"]), task) == {ordinary: False, evidence: False}


def test_deleting_evidence_through_the_api_is_a_conflict_and_loses_nothing(
    client_for, ops, task, django_capture_on_commit_callbacks
):
    evidence = _upload(client_for(ops["rahul"]), task, "evidence.png")
    review = _use_as_evidence(ops["rahul"], task, evidence)
    stored = TaskAttachment.objects.get(pk=evidence)
    storage, name = stored.file.storage, stored.file.name
    with django_capture_on_commit_callbacks(execute=True):
        response = client_for(ops["rahul"]).delete(_url(task, evidence))
    assert response.status_code == 409
    assert response.json()["code"] == "attachment_in_use"
    assert TaskAttachment.objects.filter(pk=evidence).exists()
    assert CompletionReviewRequest.objects.get(pk=review.pk).evidence_id == evidence
    assert storage.exists(name)  # the file is still stored
    assert not AuditLog.objects.filter(action="task.attachment_deleted").exists()
    # an unauthorised caller is refused before the evidence rule is even reached
    assert client_for(ops["manager"]).delete(_url(task, evidence)).status_code == 403


def test_the_attachment_list_checks_evidence_with_one_query_for_any_number_of_files(
    client_for, ops, task, django_assert_max_num_queries
):
    client = client_for(ops["rahul"])
    first = _upload(client, task, "one.png")
    _use_as_evidence(ops["rahul"], task, first)
    for n in range(8):
        _upload(client, task, f"f{n}.png")

    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as many:
        assert len(client.get(f"{TASKS}{task.pk}/attachments/").json()) == 9
    evidence_queries = [
        q for q in many.captured_queries if "tasks_completionreviewrequest" in q["sql"]
    ]
    assert len(evidence_queries) <= 1  # an EXISTS inside the list query, never one per file


def test_evidence_stays_undeletable_for_its_uploader_after_reassignment(
    client_for, staff, ops, new_task, grant_assign
):
    creator, _ = staff(roles.EMPLOYEE, department="OPS")
    creator = grant_assign(creator)
    task = new_task(creator, ops["rahul_emp"])
    evidence = _upload(client_for(creator), task, "e.png")
    ordinary = _upload(client_for(creator), task, "o.png")
    _use_as_evidence(creator, task, evidence)
    _reassign(ops["manager"], task, ops["amit_emp"])
    flags = _flags(client_for(creator), task)
    assert flags == {evidence: False, ordinary: True}
    assert client_for(creator).delete(_url(task, evidence)).status_code == 409
