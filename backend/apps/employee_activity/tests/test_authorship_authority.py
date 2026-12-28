"""Who gets the credit: the author of a work report, and a verifier only where the rules let them
verify."""
# ruff: noqa: F811  (fixtures are imported from the other apps' tests, then requested by name)

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.accounts import roles
from apps.clients.models import Client
from apps.crm.models import BusinessTransaction, ProductCategory
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.sourcing.tests.conftest import member  # noqa: F401
from apps.sourcing.tests.test_workflow import people  # noqa: F401
from apps.tasks import services as tasks
from apps.tasks.models import Task, TaskAttachment, TaskCategory, TaskComment, TaskWorkReport
from apps.verification import services as verification
from apps.verification.models import VerificationRule

from .support import cells, detail, kpi, table, today, workbook

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)


# --- work reports -------------------------------------------------------------------------------


@pytest.fixture
def admin(make_user):
    return make_user(roles.ADMIN, email="tasks-admin@example.com")


@pytest.fixture
def pair(make_user):
    out = []
    for name in ("Disha", "Dev"):
        user = make_user(roles.DIGITAL_MARKETING_EXECUTIVE, email=f"{name.lower()}@example.com")
        out.append(
            EmployeeFactory(user=user, full_name=name, department=Department.objects.get(code="DM"))
        )
    return out


@pytest.fixture
def new_task(admin, pair):
    def _make(title="Edit reel", **extra):
        return tasks.create_task(
            actor=admin,
            title=title,
            assigned_to=pair[0],
            department=pair[0].department,
            category=TaskCategory.objects.filter(is_active=True).first(),
            **extra,
        )

    return _make


def finish(employee, task, done):
    task.refresh_from_db()
    if task.status == "PENDING":
        task = tasks.start_task(actor=employee.user, task=task, version=task.version)
    return tasks.complete_task(
        actor=employee.user,
        task=task,
        version=task.version,
        work_completed=done,
        outcome="Approved",
        remarks="None",
    )


def move(admin, task, employee):
    task.refresh_from_db()
    tasks.reassign_task(actor=admin, task=task, version=task.version, assigned_to=employee)


def reports(api, employee):
    """What each place says this employee reported; all of them must agree."""
    written = [r["work"] for r in cells(api, employee, "duties", "reports")]
    content = [r["work"] for r in cells(api, employee, "content", "content")]
    exported = [r["Work completed"] for r in table(workbook(api, employee)["Work reports"])]
    assert written == content == exported
    assert kpi(detail(api, employee), "content") == len(written)
    return written


def test_a_task_moved_before_the_report_belongs_to_the_one_who_reported(
    admin, pair, new_task, admin_api
):
    disha, dev = pair
    task = new_task()
    move(admin, task, dev)
    finish(dev, task, "Cut to 30 seconds")
    assert reports(admin_api, dev) == ["Cut to 30 seconds"]
    assert reports(admin_api, disha) == []


def test_a_task_moved_after_the_report_keeps_the_report_with_its_author(
    admin, pair, new_task, admin_api
):
    disha, dev = pair
    task = finish(disha, new_task(verification_required=True), "First cut")
    tasks.reject_verification(
        actor=admin, task=task, version=task.version, reason="Too long", remarks="Shorten it"
    )
    move(admin, task, dev)
    assert (reports(admin_api, disha), reports(admin_api, dev)) == (["First cut"], [])
    # Dev holds the task: the report shown on it still names Disha
    (held,) = cells(admin_api, dev, "duties", "assigned")
    assert held["reported_by"] == "Disha (work report)" and held["completed_at"] is None
    (line,) = cells(admin_api, disha, "duties", "reports")
    assert (line["holder"], line["source"]) == ("Dev", "Work report")

    finish(dev, task, "Final cut")
    assert (reports(admin_api, disha), reports(admin_api, dev)) == (["First cut"], ["Final cut"])
    assert TaskWorkReport.objects.count() == 2  # each counted once, for one person


def test_an_older_response_kept_as_a_comment_is_shown_as_a_comment(
    admin, pair, new_task, admin_api
):
    disha, dev = pair
    task, now = new_task("Old carousel"), timezone.now()
    Task.objects.filter(pk=task.pk).update(
        status="COMPLETED", completed_at=now, completed_by=disha.user
    )
    TaskComment.objects.create(
        task=task, author=disha.user, kind="WORK_RESPONSE", body="Six slides shared"
    )
    # ordinary remarks, by either person, are not work reports
    TaskComment.objects.create(task=task, author=disha.user, kind="COMMENT", body="Any update?")
    TaskComment.objects.create(task=task, author=dev.user, kind="COMMENT", body="Looks good")
    assert reports(admin_api, disha) == ["Six slides shared"] and reports(admin_api, dev) == []
    (line,) = cells(admin_api, disha, "duties", "reports")
    assert (line["source"], line["outcome"], line["remarks"]) == ("Comment", None, None)
    (held,) = cells(admin_api, disha, "duties", "assigned")
    assert held["reported_by"] == "Disha (comment)"


def test_an_unnamed_completion_is_not_credited_past_another_author(
    admin, pair, new_task, admin_api
):
    disha, dev = pair
    task, now = new_task(), timezone.now()
    Task.objects.filter(pk=task.pk).update(
        status="COMPLETED", completed_at=now, completed_by=None, assigned_to=dev
    )
    assert kpi(detail(admin_api, dev), "content") == 1  # nobody else is known: the assignee
    TaskComment.objects.create(task=task, author=disha.user, kind="WORK_RESPONSE", body="Mine")
    assert kpi(detail(admin_api, dev), "content") == 0
    assert kpi(detail(admin_api, disha), "content") == 1


def test_a_file_names_its_uploader_and_not_the_assignee(admin, pair, new_task, admin_api):
    disha, dev = pair
    task = new_task()
    tasks.add_attachment(
        actor=disha.user,
        task=task,
        upload=SimpleUploadedFile("reel.pdf", b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"),
    )
    move(admin, task, dev)
    (line,) = cells(admin_api, dev, "duties", "assigned")
    assert [(f["name"], f["by"]) for f in line["files"]] == [("reel.pdf", "Disha")]
    (exported,) = table(workbook(admin_api, dev)["Assigned tasks"])
    assert exported["Files"] == "reel.pdf (uploaded by Disha)"
    assert TaskAttachment.objects.count() == 1


def test_a_file_without_an_uploader_says_not_recorded():
    from apps.employee_activity.core import file_link

    assert file_link("old.pdf", "x/", None)["by"] == file_link("old.pdf", "x/", "")["by"]
    assert file_link("old.pdf", "x/", None)["by"] == "Not recorded"


# --- transaction decisions ----------------------------------------------------------------------


@pytest.fixture
def decide(people):
    """A decision written straight to the table: what matters is what the reader makes of it."""
    ravi = people["rm"].employee
    client = Client.objects.create(
        client_code="CFS-90001",
        name="Synthetic Client",
        mobile_raw="9800000001",
        mobile_normalized="+919800000001",
        assigned_rm=ravi,
        onboarded_at=timezone.now(),
        created_by=people["rm"],
    )
    counter = iter(range(1, 100))

    def _decide(user, bucket="SIP", at=None, **facts):
        return BusinessTransaction.objects.create(
            **{
                "client": client,
                "evidence_ref": "RTA statement",
                "rm": ravi,
                "submitted_by": people["rm"],
                "product_category": ProductCategory.objects.filter(kpi_bucket=bucket).first(),
                "transaction_date": today(),
                "amount": Decimal("25000"),
                "annualized_amount": Decimal("25000"),
                "external_ref": f"FOLIO-{next(counter)}",
                "status": "VERIFIED",
                "verified_by": user,
                "verified_at": at or timezone.now(),
                **facts,
            }
        )

    return _decide


def counted(api, user):
    rows = cells(api, user.employee, "transactions", "transactions")
    exported = table(workbook(api, user.employee)["Transactions checked"])
    assert kpi(detail(api, user.employee), "transactions") == len(rows) == len(exported)
    return {r["reference"] for r in rows}


@pytest.mark.parametrize(
    ("bucket", "theirs"),
    [("SIP", True), ("LUMPSUM", True), ("NONE", True), ("INSURANCE", False), ("LOAN", False)],
)
def test_only_the_products_of_the_department_count(bucket, theirs, people, decide, admin_api):
    txn = decide(people["ops"], bucket)
    assert counted(admin_api, people["ops"]) == ({txn.external_ref} if theirs else set())


def test_ones_own_submission_or_a_separated_role_never_counts(people, decide, admin_api):
    ops, other = people["ops"], people["ops2"]
    decide(ops, submitted_by=ops)
    assert counted(admin_api, ops) == set()
    from django.contrib.auth.models import Permission

    decide(other)
    other.user_permissions.add(Permission.objects.get(codename="assign_lead"))
    assert counted(admin_api, other) == set()


def test_a_reversal_needs_the_same_authority(people, decide, admin_api):
    facts = {
        "status": "REVERSED",
        "reversed_by": people["ops2"],
        "reversed_at": timezone.now(),
        "reversal_reason": "Entered twice",
    }
    mine = decide(people["ops"], "SIP", **facts)
    decide(people["ops"], "LOAN", **facts)
    assert counted(admin_api, people["ops2"]) == {mine.external_ref}


def test_assigned_verifiers_count_only_while_assigned(people, decide, admin, admin_api):
    ops, other, now = people["ops"], people["ops2"], timezone.now()
    before = decide(other, at=now - timedelta(seconds=1))  # still the whole department's
    assignment = verification.add_assignment(
        actor=admin, category="SIP", employee_id=ops.employee.pk, reason="Named verifier"
    )
    verification.set_mode(
        actor=admin,
        category="SIP",
        mode="ASSIGNED",
        version=VerificationRule.objects.get(category="SIP").version,
        reason="Named people only",
    )
    named, unnamed = decide(ops), decide(other)
    assert counted(admin_api, ops) == {named.external_ref}
    assert counted(admin_api, other) == {before.external_ref} and unnamed.pk
    # the assignment ends: what was decided under it stays, what comes later does not count
    verification.add_assignment(
        actor=admin, category="SIP", employee_id=other.employee.pk, reason="Takes over"
    )
    verification.remove_assignment(actor=admin, assignment_id=assignment.pk, reason="Moved on")
    decide(ops)
    after = decide(other)
    assert counted(admin_api, ops) == {named.external_ref}
    assert counted(admin_api, other) == {before.external_ref, after.external_ref}


def _switch(admin, mode):
    verification.set_mode(
        actor=admin,
        category="SIP",
        mode=mode,
        version=VerificationRule.objects.get(category="SIP").version,
        reason="Synthetic change of the rule",
    )


def _name(admin, user):
    return verification.add_assignment(
        actor=admin,
        category="SIP",
        employee_id=user.employee.pk,
        reason="Synthetic named verifier",
    )


def test_a_rule_switched_to_named_verifiers_and_back(people, decide, admin, admin_api):
    named, other = people["ops"], people["ops2"]
    _name(admin, named)
    before = decide(other)  # the whole department verifies
    _switch(admin, "ASSIGNED")
    by_named, not_theirs = decide(named), decide(other)
    another_product = decide(other, "LUMPSUM")  # its own rule is untouched
    assert counted(admin_api, other) == {before.external_ref, another_product.external_ref}
    _switch(admin, "DEPARTMENT")
    after = decide(other)
    credited = counted(admin_api, other)
    assert credited == {before.external_ref, another_product.external_ref, after.external_ref}
    assert not_theirs.external_ref not in credited
    assert counted(admin_api, named) == {by_named.external_ref}


def test_a_verifier_removed_and_added_again(people, decide, admin, admin_api):
    named, other = people["ops"], people["ops2"]
    _name(admin, named)  # the rule never runs out of verifiers
    first = _name(admin, other)
    _switch(admin, "ASSIGNED")
    before = decide(other)
    verification.remove_assignment(
        actor=admin, assignment_id=first.pk, reason="Synthetic gap in the assignment"
    )
    in_the_gap = decide(other)
    another_product = decide(other, "LUMPSUM")
    assert counted(admin_api, other) == {before.external_ref, another_product.external_ref}
    _name(admin, other)
    after = decide(other)
    credited = counted(admin_api, other)
    assert credited == {before.external_ref, another_product.external_ref, after.external_ref}
    assert in_the_gap.external_ref not in credited
