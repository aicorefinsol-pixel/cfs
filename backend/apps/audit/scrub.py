"""Keeps secrets out of audit values. Pure function, no Django imports."""

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "new_password",
        "current_password",
        "session_key",
        "sessionid",
        "token",
        "csrftoken",
        "csrf_token",
        "secret",
        "api_key",
    }
)
# The only value a sensitive key may carry: the marker that it changed.
CHANGED_MARKER = "changed"
REDACTED = "[redacted]"
# Safety net (Stage B 1.2): a PAN that reaches an audit value unmasked is masked here, so a
# forgotten call site cannot leak it. Already-masked values ("XXXXXX1234") pass unchanged.
PAN_KEYS = frozenset({"pan", "pan_number"})
PAN_MASK = "XXXXXX"


def _mask_pan(item):
    if not isinstance(item, str) or not item or item.startswith(PAN_MASK):
        return item
    text = item.replace(" ", "")
    return PAN_MASK + text[-4:] if len(text) > 4 else PAN_MASK


def scrub(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if str(key).lower() in SENSITIVE_KEYS:
                out[key] = CHANGED_MARKER if item == CHANGED_MARKER else REDACTED
            elif str(key).lower() in PAN_KEYS:
                out[key] = _mask_pan(item)
            else:
                out[key] = scrub(item)
        return out
    if isinstance(value, (list, tuple)):
        return [scrub(item) for item in value]
    return value
