"""Round 3 (WS-C, C6): a call can never be dated before the CURRENT assignment of the lead to
the calling RM (security fix L-4; R09 / R10 timing depends on it), even when the lead itself is
older. Test-only."""

from datetime import timedelta

import pytest
import time_machine
from django.utils import timezone

from apps.leads.models import LeadCall

pytestmark = pytest.mark.django_db


def test_a_call_before_the_assignment_is_refused(client_for, rm_emp, rm2_emp, make_lead, dm):
    start = timezone.now()
    with time_machine.travel(start - timedelta(hours=6), tick=False):
        lead = make_lead()
    c = client_for(dm)

    def assign(emp):
        version = c.get(f"/api/v1/leads/{lead['id']}/").json()["version"]
        r = c.post(
            f"/api/v1/leads/{lead['id']}/assign/",
            {"rm": emp.pk, "version": version, "reason": "Workload balancing"},
            format="json",
        )
        assert r.status_code == 200, r.content

    with time_machine.travel(start - timedelta(hours=4), tick=False):
        assign(rm_emp)
    with time_machine.travel(start - timedelta(hours=2), tick=False):
        assign(rm2_emp)  # reassigned: rm2's assignment starts 2 hours ago
    rm2 = client_for(rm2_emp.user)
    url = f"/api/v1/my-leads/{lead['id']}/calls/"

    def call(hours_ago):
        when = (timezone.now() - timedelta(hours=hours_ago)).isoformat()
        return rm2.post(url, {"outcome": "NO_ANSWER", "called_at": when}, format="json")

    refused = call(3)  # after the lead was created and during rm's assignment
    assert refused.status_code == 400
    assert refused.json()["fields"]["called_at"] == [
        "The call time cannot be before the lead was assigned to you."
    ]
    assert not LeadCall.objects.exists()
    assert call(1).status_code == 201  # inside rm2's own assignment
    # the previous RM can no longer log calls on the lead at all
    old = client_for(rm_emp.user).post(url, {"outcome": "NO_ANSWER"}, format="json")
    assert old.status_code in (403, 404)
    assert LeadCall.objects.count() == 1
