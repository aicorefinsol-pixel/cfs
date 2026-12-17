import pytest

from apps.accounts import roles
from apps.hr_performance import services
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory
from apps.tasks.tests.conftest import private_media  # noqa: F401  (private MEDIA_ROOT per test)

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def _hr(make_user, email):
    user = make_user(roles.HR, email=email)
    EmployeeFactory(
        user=user,
        email=email,
        department=Department.objects.get_or_create(
            code="HR", defaults={"name": "Human Resources"}
        )[0],
    )
    return user


@pytest.fixture
def hr(make_user):
    return _hr(make_user, "hr-one@example.com")


@pytest.fixture
def hr_two(make_user):
    return _hr(make_user, "hr-two@example.com")


@pytest.fixture
def verifier(make_user):
    """An Admin who is not a Boss holder."""
    return make_user(roles.ADMIN, email="hrp-admin@example.com")


@pytest.fixture
def verifier_two(make_user):
    return make_user(roles.ADMIN, email="hrp-admin2@example.com")


@pytest.fixture
def boss(make_user):
    """A Boss always also holds Admin."""
    return make_user(roles.ADMIN, roles.BOSS, email="hrp-boss@example.com")


@pytest.fixture
def period():
    """(year, month, a date inside it that is not in the future): the current IST month."""
    today = services._today()
    return today.year, today.month, today


@pytest.fixture
def entry_data(period):
    return {
        "held_on": period[2].isoformat(),
        "title": "IAP at Sharma Industries",
        "attendees": 30,
        "qualified_leads": 8,
        "appointments": 3,
    }


class _Upload:
    """A minimal uploaded file."""

    def __init__(self, name, content):
        import io

        self.name = name
        self.size = len(content)
        self._buf = io.BytesIO(content)
        self.content_type = "application/pdf"

    def read(self, *a):
        return self._buf.read(*a)

    def seek(self, *a):
        return self._buf.seek(*a)

    def chunks(self, size=65536):
        self._buf.seek(0)
        while chunk := self._buf.read(size):
            yield chunk

    def open(self, *a, **k):
        self._buf.seek(0)
        return self


@pytest.fixture
def upload():
    from django.core.files.uploadedfile import SimpleUploadedFile

    return lambda name="attendance.pdf", content=PDF: SimpleUploadedFile(name, content)


@pytest.fixture
def submitted(hr, period, entry_data, upload, private_media):  # noqa: F811
    """HR's submission for the current month, SUBMITTED with one IAP and one evidence file."""
    revision = services.open_draft(hr, period[0], period[1])
    services.add_entry(hr, revision.pk, entry_data)
    services.add_evidence(hr, revision.pk, upload())
    return services.submit(hr, revision.pk)


@pytest.fixture
def approved(submitted, verifier):
    services.decide(verifier, submitted.pk, "APPROVE")
    submitted.refresh_from_db()
    return submitted
