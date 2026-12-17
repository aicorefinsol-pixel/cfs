import pytest

from apps.leads.phone import PhoneError, normalize_phone


@pytest.mark.parametrize(
    "raw",
    [
        "+91 98765 43210",
        "09876543210",
        "9876543210",
        "98765-43210",
        "(98765) 43210",
        "919876543210",
        "0091 98765 43210",
    ],
)
def test_indian_variants_collapse(raw):
    assert normalize_phone(raw) == "9876543210"


def test_international_kept():
    assert normalize_phone("+1 650 555 0100") == "16505550100"


@pytest.mark.parametrize(
    "raw", ["", "  ", "abc", "12345", "+1234567890123456", "98765x43210", "98;DROP"]
)
def test_rejected(raw):
    with pytest.raises(PhoneError):
        normalize_phone(raw)
