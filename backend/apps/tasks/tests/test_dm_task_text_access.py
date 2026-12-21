"""What a Digital Marketing (DM) user gets from a task they work on.

Typed text stays hidden from a DM reader (apps/clients/restricted_text.py) EXCEPT on a task they
are the assignee or creator of: there the title, description, comments and file names are
readable, and PNG/JPG/JPEG files can be previewed. Downloads stay refused for DM. Anywhere else
(a task they only see through a team permission) the placeholder remains."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIRequestFactory

from apps.accounts import roles
from apps.clients.restricted_text import HIDDEN_TEXT
from apps.crm.tests.intake_support import restrict
from apps.tasks import monitoring
from apps.tasks.api.serializers import DailyActivitySerializer
from apps.tasks.models import TaskComment

TASKS = "/api/v1/tasks/"
pytestmark = pytest.mark.django_db
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
PDF = b"%PDF-1.4\n%%EOF\n"
DESCRIPTION = "Call the client about the SIP"


def _restricted(user):
    restrict(user, "role")
    return type(user).objects.get(pk=user.pk)


def _upload(client, task, name="proof.png", content=PNG):
    return client.post(
        f"{TASKS}{task.pk}/attachments/",
        {"file": SimpleUploadedFile(name, content)},
        format="multipart",
    )


@pytest.fixture
def dm_task(staff, ops, new_task):
    dm, dm_emp = staff(roles.EMPLOYEE, department="OPS")
    dm = _restricted(dm)
    return dm, new_task(ops["manager"], dm_emp, description=DESCRIPTION)


def test_a_dm_assignee_can_post_and_read_comments_on_their_own_task(client_for, dm_task, ops):
    dm, task = dm_task
    response = client_for(dm).post(f"{TASKS}{task.pk}/comments/", {"body": "Done, see sheet"})
    assert response.status_code == 201
    assert response.json()["body"] == "Done, see sheet"
    assert TaskComment.objects.get(task=task).body == "Done, see sheet"
    client_for(ops["manager"]).post(f"{TASKS}{task.pk}/comments/", {"body": "Thanks"})
    listed = client_for(dm).get(f"{TASKS}{task.pk}/comments/").json()
    assert [c["body"] for c in listed] == ["Done, see sheet", "Thanks"]


def test_a_dm_assignee_reads_the_title_and_description_of_their_own_task(client_for, dm_task):
    dm, task = dm_task
    detail = client_for(dm).get(f"{TASKS}{task.pk}/").json()
    assert detail["title"] == task.title
    assert detail["description"] == DESCRIPTION

    listed = client_for(dm).get(TASKS, {"view": "received"}).json()["results"]
    own_row = next(row for row in listed if row["id"] == task.pk)
    assert own_row["title"] == task.title


def test_a_dm_creator_reads_the_text_of_the_task_they_created(
    client_for, staff, ops, new_task, grant_assign
):
    dm, _ = staff(roles.EMPLOYEE, department="OPS")
    dm = _restricted(dm)
    grant_assign(dm)
    task = new_task(dm, ops["rahul_emp"], description=DESCRIPTION)
    detail = client_for(dm).get(f"{TASKS}{task.pk}/").json()
    assert detail["title"] == task.title
    assert detail["description"] == DESCRIPTION


def test_a_dm_with_only_team_visibility_still_gets_the_placeholder(
    client_for, staff, ops, new_task
):
    manager, _ = staff(roles.OPERATIONS_MANAGER)
    manager = _restricted(manager)
    task = new_task(ops["manager"], ops["rahul_emp"], description=DESCRIPTION)
    client_for(ops["rahul"]).post(f"{TASKS}{task.pk}/comments/", {"body": "Internal note"})
    _upload(client_for(ops["rahul"]), task)
    dm = client_for(manager)
    assert dm.get(f"{TASKS}{task.pk}/").status_code == 200  # visible through the team permission
    team_visible = dm.get(f"{TASKS}{task.pk}/").json()
    assert team_visible["title"] == HIDDEN_TEXT
    assert team_visible["description"] == HIDDEN_TEXT
    assert [c["body"] for c in dm.get(f"{TASKS}{task.pk}/comments/").json()] == [HIDDEN_TEXT]
    attachment = dm.get(f"{TASKS}{task.pk}/attachments/").json()[0]
    assert attachment["original_filename"] == HIDDEN_TEXT
    assert dm.get(f"{TASKS}{task.pk}/attachments/{attachment['id']}/preview/").status_code == 403


def test_a_dm_cannot_open_a_task_that_is_not_theirs(client_for, dm_task, ops, new_task):
    dm, _ = dm_task
    other = new_task(ops["manager"], ops["amit_emp"], description=DESCRIPTION)
    assert client_for(dm).get(f"{TASKS}{other.pk}/").status_code == 404
    assert client_for(dm).get(f"{TASKS}{other.pk}/comments/").status_code == 404
    assert client_for(dm).get(f"{TASKS}{other.pk}/attachments/").status_code == 404


def test_everyone_else_still_reads_the_real_text(client_for, dm_task, ops):
    dm, task = dm_task
    client_for(dm).post(f"{TASKS}{task.pk}/comments/", {"body": "Done"})
    manager = client_for(ops["manager"])
    assert manager.get(f"{TASKS}{task.pk}/").json()["description"] == DESCRIPTION
    assert manager.get(f"{TASKS}{task.pk}/comments/").json()[0]["body"] == "Done"


def test_a_dm_sees_the_title_in_their_daily_activity_row(dm_task):
    dm, task = dm_task
    request = APIRequestFactory().get("/")
    request.user = dm
    row = monitoring.activity_row(task, timezone.now())

    serialized = DailyActivitySerializer(row, context={"request": request}).data

    assert serialized["title"] == task.title


def test_a_dm_sees_the_file_name_and_previews_an_image_but_cannot_download(
    client_for, dm_task, ops
):
    dm, task = dm_task
    assert _upload(client_for(ops["manager"]), task).status_code == 201
    listed = client_for(dm).get(f"{TASKS}{task.pk}/attachments/").json()
    assert listed[0]["original_filename"] == "proof.png"
    base = f"{TASKS}{task.pk}/attachments/{listed[0]['id']}"
    assert client_for(dm).get(f"{base}/download/").status_code == 403  # downloads stay refused
    preview = client_for(dm).get(f"{base}/preview/")
    assert preview.status_code == 200
    assert preview["Content-Type"] == "image/png"
    assert preview["X-Content-Type-Options"] == "nosniff"
    assert "attachment" not in preview["Content-Disposition"]
    assert b"".join(preview.streaming_content) == PNG


def test_only_images_can_be_previewed(client_for, dm_task, ops):
    dm, task = dm_task
    pdf = _upload(client_for(ops["manager"]), task, "folio.pdf", PDF).json()
    url = f"{TASKS}{task.pk}/attachments/{pdf['id']}/preview/"
    assert client_for(dm).get(url).status_code == 404
    assert client_for(ops["manager"]).get(url).status_code == 404


def test_a_stored_file_that_is_not_the_image_it_claims_is_not_previewed(client_for, dm_task, ops):
    dm, task = dm_task
    uploaded = _upload(client_for(ops["manager"]), task).json()
    from apps.tasks.models import TaskAttachment

    attachment = TaskAttachment.objects.get(pk=uploaded["id"])
    with attachment.file.storage.open(attachment.file.name, "wb") as handle:
        handle.write(b"<html><script>alert(1)</script></html>")
    url = f"{TASKS}{task.pk}/attachments/{uploaded['id']}/preview/"
    assert client_for(dm).get(url).status_code == 404


def test_preview_is_refused_for_a_task_the_caller_cannot_see(client_for, dm_task, ops):
    _, task = dm_task
    uploaded = _upload(client_for(ops["manager"]), task).json()
    url = f"{TASKS}{task.pk}/attachments/{uploaded['id']}/preview/"
    assert client_for(ops["amit"]).get(url).status_code == 404
    assert client_for(ops["manager"]).get(url).status_code == 200


def test_a_missing_stored_file_is_a_clean_404_on_preview(client_for, dm_task, ops):
    dm, task = dm_task
    uploaded = _upload(client_for(ops["manager"]), task).json()
    from apps.tasks.models import TaskAttachment

    attachment = TaskAttachment.objects.get(pk=uploaded["id"])
    attachment.file.storage.delete(attachment.file.name)
    url = f"{TASKS}{task.pk}/attachments/{uploaded['id']}/preview/"
    assert client_for(dm).get(url).status_code == 404
    assert client_for(ops["manager"]).get(url).status_code == 404


def test_the_delete_flag_is_false_without_a_signed_in_reader(client_for, dm_task, ops):
    from django.contrib.auth.models import AnonymousUser
    from rest_framework.test import APIRequestFactory

    from apps.tasks.api.serializers import TaskAttachmentSerializer
    from apps.tasks.models import TaskAttachment

    _, task = dm_task
    uploaded = _upload(client_for(ops["manager"]), task).json()
    request = APIRequestFactory().get("/")
    request.user = AnonymousUser()
    row = TaskAttachment.objects.get(pk=uploaded["id"])
    assert TaskAttachmentSerializer(row, context={"request": request}).data["can_delete"] is False


# --- The exception is read-only: what a DM editor was shown may be sent back unchanged -----------


def _patch(client, task, **changes):
    task.refresh_from_db()
    return client.patch(f"{TASKS}{task.pk}/", {"version": task.version, **changes}, format="json")


@pytest.fixture
def dm_created_task(client_for, staff, ops, new_task, grant_assign):
    dm, _ = staff(roles.EMPLOYEE, department="OPS")
    dm = _restricted(dm)
    dm = grant_assign(dm)
    return dm, new_task(dm, ops["rahul_emp"], description=DESCRIPTION)


def test_a_dm_creator_sending_back_the_real_text_they_were_shown_changes_only_the_other_fields(
    client_for, dm_created_task
):
    dm, task = dm_created_task
    shown = client_for(dm).get(f"{TASKS}{task.pk}/").json()
    assert (shown["title"], shown["description"]) == (task.title, DESCRIPTION)
    response = _patch(
        client_for(dm),
        task,
        title=shown["title"],
        description=shown["description"],
        priority="HIGH",
    )
    assert response.status_code == 200, response.json()
    task.refresh_from_db()
    assert (task.title, task.description, task.priority) == (shown["title"], DESCRIPTION, "HIGH")


def test_a_dm_creator_still_cannot_rewrite_the_title_or_description(client_for, dm_created_task):
    dm, task = dm_created_task
    title = task.title
    for field, value in (("title", "A new title"), ("description", "Different text")):
        response = _patch(client_for(dm), task, **{field: value})
        assert response.status_code == 403
        assert response.json()["code"] == "operation_unavailable"
    task.refresh_from_db()
    assert (task.title, task.description) == (title, DESCRIPTION)


def test_the_placeholder_sent_back_still_means_unchanged(client_for, dm_created_task):
    dm, task = dm_created_task
    title = task.title
    response = _patch(client_for(dm), task, title=HIDDEN_TEXT, description=HIDDEN_TEXT)
    assert response.status_code == 200, response.json()
    task.refresh_from_db()
    assert (task.title, task.description) == (title, DESCRIPTION)


def test_an_unrestricted_creator_edits_the_text_as_before(client_for, ops, new_task):
    task = new_task(ops["manager"], ops["rahul_emp"], description=DESCRIPTION)
    response = _patch(client_for(ops["manager"]), task, title="Renamed", description="New text")
    assert response.status_code == 200, response.json()
    task.refresh_from_db()
    assert (task.title, task.description) == ("Renamed", "New text")
