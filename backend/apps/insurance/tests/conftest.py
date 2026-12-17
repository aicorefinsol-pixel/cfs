import pytest

from apps.accounts import roles
from apps.insurance.models import InsuranceOption, OptionKind
from apps.org.models import Department
from apps.org.tests.factories import EmployeeFactory

PROSPECTS = "/api/v1/insurance/prospects/"


@pytest.fixture
def ins_department(db):
    return Department.objects.get(code="INS")


@pytest.fixture
def ops_department(db):
    return Department.objects.get(code="OPS")


@pytest.fixture
def make_member(make_user, ins_department):
    """A login + linked employee. Defaults meet all four Insurance access conditions."""

    def _make(
        email="ins.one@example.com",
        *,
        held=(roles.EMPLOYEE, roles.INSURANCE),
        department=None,
        user_active=True,
        employee_active=True,
        full_name=None,
        with_employee=True,
    ):
        user = make_user(*held, email=email, is_active=user_active)
        if with_employee:
            EmployeeFactory(
                user=user,
                email=email,
                department=department or ins_department,
                is_active=employee_active,
                full_name=full_name or email.split("@")[0],
            )
        return user

    return _make


@pytest.fixture
def ins_user(make_member):
    return make_member()


@pytest.fixture
def ins_client(client_for, ins_user):
    return client_for(ins_user)


@pytest.fixture
def ins_employee(ins_user):
    """The acting Insurance user's own employee: records assigned to it are in that user's scope."""
    return ins_user.employee


@pytest.fixture
def ins_user_two(make_member):
    """A second, ordinary Insurance user (assigned-only: sees nothing of ins_user's records)."""
    return make_member(email="ins.two@example.com")


@pytest.fixture
def ins_client_two(client_for, ins_user_two):
    return client_for(ins_user_two)


@pytest.fixture
def ins_manager(make_member):
    """Insurance role + Insurance Manager role + active INS employee (own scope only)."""
    return make_member(
        email="ins.manager@example.com",
        held=(roles.EMPLOYEE, roles.INSURANCE, roles.INSURANCE_MANAGER),
    )


@pytest.fixture
def manager_client(client_for, ins_manager):
    return client_for(ins_manager)


@pytest.fixture
def options(db):
    other_type = InsuranceOption.objects.get(kind=OptionKind.INSURANCE_TYPE, code="OTHER")
    other_source = InsuranceOption.objects.get(kind=OptionKind.SOURCE_CATEGORY, code="OTHER")
    term = InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE, code="TERM_LIFE", label="Term Life", sort_order=10
    )
    health = InsuranceOption.objects.create(
        kind=OptionKind.INSURANCE_TYPE, code="HEALTH", label="Health", sort_order=20
    )
    referral = InsuranceOption.objects.create(
        kind=OptionKind.SOURCE_CATEGORY, code="REFERRAL", label="Client referral", sort_order=10
    )
    return {
        "other_type": other_type,
        "other_source": other_source,
        "term": term,
        "health": health,
        "referral": referral,
    }


@pytest.fixture
def payload(options):
    def _p(**overrides):
        body = {
            "name": "Kavita Sharma",
            "insurance_type": options["term"].pk,
            "source_category": options["referral"].pk,
            "source_details": "Referred by Mr. Jain",
            "estimated_premium": "25,000",
            "initial_remarks": "Wants cover before March.",
        }
        body.update(overrides)
        return body

    return _p


@pytest.fixture
def make_prospect(ins_client, payload):
    def _make(**overrides):
        response = ins_client.post(PROSPECTS, payload(**overrides), format="json")
        assert response.status_code == 201, response.content
        return response.json()

    return _make
