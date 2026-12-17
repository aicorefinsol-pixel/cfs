"""Security fixes of the coordinated 18 Oct implementation: spreadsheet formula injection,
login throttling, audit-log scoping."""

import pytest

from apps.accounts import roles
from apps.audit import selectors as audit_selectors
from apps.audit.services import record
from apps.core.exports import safe_cell, safe_text
from apps.core.masking import mask_email, mask_mobile, mask_pan


@pytest.mark.parametrize(
    "value, expected",
    [
        ("=SUM(A1)", "'=SUM(A1)"),
        ("+91 98", "'+91 98"),
        ("-2+3", "'-2+3"),
        ("@cmd", "'@cmd"),
        ("\tx", "'\tx"),
        ("plain", "plain"),
        ("a\x00b", "ab"),
        ("", ""),
    ],
)
def test_safe_text(value, expected):
    assert safe_text(value) == expected


def test_safe_cell_leaves_numbers_alone():
    assert safe_cell(-5) == -5 and safe_cell(None) is None and safe_cell(1.5) == 1.5


def test_masks():
    assert mask_mobile("+91 98765 43210") == "XXXXXX3210"
    assert mask_pan("abcde1234f") == "XXXXXX234F"
    assert mask_email("asha@example.com") == "a***@example.com"


@pytest.mark.django_db
def test_login_is_throttled_per_ip(api_client, settings):
    statuses = [
        api_client.post(
            "/api/v1/auth/login/",
            {"email": f"nobody{i}@example.com", "password": "wrong"},
            format="json",
        ).status_code
        for i in range(12)
    ]
    assert 429 in statuses
    assert statuses[:10].count(429) == 0


@pytest.mark.django_db
def test_audit_search_hides_lead_and_client_rows_from_roles_without_access(make_user):
    hr = make_user(roles.HR)
    admin = make_user(roles.ADMIN, email="a2@example.com")
    record(
        action="lead.created", entity_type="lead", entity_id=1, actor=admin, use_request_user=False
    )
    record(
        action="client.converted",
        entity_type="client",
        entity_id=1,
        actor=admin,
        use_request_user=False,
    )
    record(
        action="task.created", entity_type="task", entity_id=1, actor=admin, use_request_user=False
    )
    hr_types = set(audit_selectors.search({}, user=hr).values_list("entity_type", flat=True))
    admin_types = set(audit_selectors.search({}, user=admin).values_list("entity_type", flat=True))
    assert "lead" not in hr_types and "client" not in hr_types and "task" in hr_types
    assert {"lead", "client", "task"} <= admin_types


@pytest.mark.django_db
def test_login_is_throttled_per_email_across_addresses(api_client, make_user):
    """S-02 (round 2): the per-EMAIL limit (default 20/hour) holds even when every attempt comes
    from a different address (so the per-IP limit never triggers), counts the email normalised
    (case / spaces do not reset it), answers an existing and an unknown account the same way,
    and is checked before the password - so the right password is refused too while limited."""
    from apps.accounts.api.throttles import LoginEmailThrottle

    limit = int(LoginEmailThrottle().get_rate().split("/")[0])
    make_user(roles.EMPLOYEE, email="victim@example.com", password="Jaipur-Ledger-Blue-77")

    def attempt(i, email, password="wrong-password"):
        return api_client.post(
            "/api/v1/auth/login/",
            {"email": email, "password": password},
            format="json",
            REMOTE_ADDR=f"10.9.{i // 250}.{i % 250 + 1}",
        )

    spellings = ["victim@example.com", " VICTIM@example.com ", "Victim@Example.com"]
    first = [attempt(i, spellings[i % 3]).status_code for i in range(limit)]
    assert 429 not in first  # every one from its own address, all within the email limit
    assert attempt(limit, "victim@example.com").status_code == 429
    assert attempt(limit + 1, "victim@example.com", "Jaipur-Ledger-Blue-77").status_code == 429
    # A different email from a fresh address is not affected.
    assert attempt(limit + 2, "someone-else@example.com").status_code != 429
    # An unknown account is limited in exactly the same way (no enumeration oracle).
    unknown = [attempt(1000 + i, "nobody-here@example.com").status_code for i in range(limit + 1)]
    assert unknown[-1] == 429 and 429 not in unknown[:-1]
