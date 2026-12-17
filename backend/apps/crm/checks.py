"""Django system checks for the CRM app.

P6 (owner decision, 27 Oct 2026): the R12 IAP counting mode is never switched automatically.
EXCLUDE_REJECTED is the interim mode; moving to VERIFIED_ONLY (or any other mode) needs Admin/Boss
approval and a documented impact review. The active mode must therefore match a recorded
approval in IAP_R12_MODE_APPROVAL, or `manage.py check` (and every management command, including
migrate) stops with crm.E012 - an unapproved settings change cannot reach a running system."""

from django.conf import settings
from django.core.checks import Error, register

APPROVAL_FIELDS = ("mode", "approved_by", "approved_on", "impact_review")


@register()
def check_r12_mode_approval(app_configs, **kwargs):
    from .services import iap_r12_mode

    mode = getattr(settings, "IAP_R12_COUNTING", "FILED")
    record = getattr(settings, "IAP_R12_MODE_APPROVAL", None)
    record = record if isinstance(record, dict) else {}
    missing = [f for f in APPROVAL_FIELDS if not str(record.get(f) or "").strip()]
    problems = []
    try:
        iap_r12_mode()
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        problems.append(str(exc))
    if missing:
        problems.append(f"IAP_R12_MODE_APPROVAL is missing {', '.join(missing)}.")
    elif record.get("mode") != mode:
        problems.append(
            f"IAP_R12_COUNTING is {mode!r} but the recorded approval is for {record.get('mode')!r}."
        )
    if not problems:
        return []
    return [
        Error(
            "The R12 IAP counting mode has no matching recorded approval. " + " ".join(problems),
            hint=(
                "A mode change needs Admin/Boss approval and a documented impact review. Record "
                "both in IAP_R12_MODE_APPROVAL (mode, approved_by, approved_on, impact_review) in "
                "the same change. Finalized KRA months are never recalculated."
            ),
            id="crm.E012",
        )
    ]
