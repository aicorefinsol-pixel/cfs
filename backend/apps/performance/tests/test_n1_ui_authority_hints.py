"""N1 (27 Oct 2026): read-only display hints so the screens stop offering actions the server
refuses (D-02 HR plans, D-03 HR employees' months). The services remain the only authority:
these tests also pin that the refusals are unchanged."""

import pytest

from apps.accounts import roles
from apps.org.models import Department, Employee
from apps.performance.models import KPIWeightVersion

from .hr_authority_support import reread, strip_hr_authority
from .test_kra_review import _fresh, hr, month  # noqa: F401

pytestmark = pytest.mark.django_db
BASE = "/api/v1/performance"


def test_an_ordinary_month_needs_no_boss_authority(month, hr, client_for):  # noqa: F811
    _, _, record = month
    body = client_for(hr).get(f"{BASE}/months/{record.pk}/").json()
    assert body["requires_boss_authority"] is False


def test_an_hr_employees_month_is_flagged_and_still_refused_for_hr(
    month,  # noqa: F811 (shared fixture)
    hr,  # noqa: F811 (shared fixture)
    client_for,
    make_user,
):
    _, _, record = month
    Employee.objects.filter(pk=record.employee_id).update(
        department=Department.objects.get(code="HR")
    )
    strip_hr_authority()  # accounts 0030 gave HR the authority; pin the refusal without it
    hr_client = client_for(reread(hr))
    body = hr_client.get(f"{BASE}/months/{record.pk}/").json()
    assert body["requires_boss_authority"] is True
    # The hint changes nothing on the server: HR without the HR grants is still refused (403).
    refused = hr_client.post(
        f"{BASE}/months/{record.pk}/submit/", {"version": _fresh(record).version}, format="json"
    )
    assert refused.status_code == 403 and refused.json()["code"] == "hr_month_boss_only"
    boss = make_user(roles.ADMIN, roles.BOSS, email="boss-n1@example.com")
    assert (
        client_for(boss).get(f"{BASE}/months/{record.pk}/").json()["requires_boss_authority"]
        is True
    )


def test_plan_detail_flags_only_the_hr_plan_family(make_user, client_for):
    reader = client_for(make_user(roles.HR, email="hr-n1@example.com"))
    hr_plan = KPIWeightVersion.objects.get(configuration="HR_KRA", version=1)
    dm_plan = KPIWeightVersion.objects.get(configuration="DM_KRA", version=1)
    assert reader.get(f"{BASE}/plans/{hr_plan.pk}/").json()["is_hr_restricted"] is True
    assert reader.get(f"{BASE}/plans/{dm_plan.pk}/").json()["is_hr_restricted"] is False
