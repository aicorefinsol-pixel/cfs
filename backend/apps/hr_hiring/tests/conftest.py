from datetime import datetime

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.accounts import roles
from apps.core.timeutils import IST
from apps.hr_hiring import services
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.tasks.tests.conftest import private_media  # noqa: F401  (private MEDIA_ROOT per test)

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
MONDAY = datetime(2026, 12, 14, 10, 0, tzinfo=IST)  # a Monday; working window 09:30-18:30


def _dept(code, name):
    dept, _ = Department.objects.get_or_create(code=code, defaults={"name": name})
    return dept


def pdf(name="proof.pdf", extra=b""):
    return SimpleUploadedFile(name, PDF + extra, content_type="application/pdf")


@pytest.fixture
def freeze(monkeypatch):
    """freeze(datetime) pins django's timezone.now(); returns the setter so a test can move time."""
    from django.utils import timezone

    state = {"now": MONDAY}
    monkeypatch.setattr(timezone, "now", lambda: state["now"])

    def set_now(value):
        state["now"] = value

    return set_now


@pytest.fixture
def ops():
    return _dept("OPS", "Operations")


@pytest.fixture
def hr(make_user):
    user = make_user(roles.HR, email="hh-hr@example.com")
    EmployeeFactory(
        user=user, email=user.email, department=_dept("HR", "Human Resources"), full_name="Hema HR"
    )
    return user


@pytest.fixture
def hr_two(make_user):
    user = make_user(roles.HR, email="hh-hr2@example.com")
    EmployeeFactory(
        user=user, email=user.email, department=_dept("HR", "Human Resources"), full_name="Hari HR"
    )
    return user


@pytest.fixture
def admin(make_user):
    return make_user(roles.ADMIN, email="hh-admin@example.com")


@pytest.fixture
def admin_two(make_user):
    return make_user(roles.ADMIN, email="hh-admin2@example.com")


@pytest.fixture
def boss(make_user):
    return make_user(roles.ADMIN, roles.BOSS, email="hh-boss@example.com")


@pytest.fixture
def req(freeze, admin, hr, ops):
    return services.create_requirement(
        actor=admin,
        title="Senior RM",
        department_id=ops.pk,
        vacancies=2,
        jd_details="Wealth RM",
        hr_owner_id=hr.employee.pk,
    )


def do_stage(actor, requirement, stage, name="a.pdf", extra=b""):
    services.upload_evidence(actor=actor, req_id=requirement.pk, upload=pdf(name, extra))
    return services.complete_stage(actor=actor, req_id=requirement.pk, stage=stage)


def finish(actor, requirement):
    do_stage(actor, requirement, "JD", "jd.pdf", b"1")
    do_stage(actor, requirement, "INTERVIEW", "iv.pdf", b"2")
    services.upload_evidence(actor=actor, req_id=requirement.pk, upload=pdf("close.pdf", b"3"))
    services.close_positions(actor=actor, req_id=requirement.pk, count=requirement.vacancies)
    requirement.refresh_from_db()
    return requirement


def ist(y, m, d, h=10, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=IST)
