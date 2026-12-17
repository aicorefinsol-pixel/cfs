"""Django system checks for the performance app (item C, 23 Oct 2026).

A malformed CLIENT_REQUIRED_FIELDS setting is reported by `manage.py check` (and at server start)
as performance.E001, so it is caught before any month is measured. At run time R16 also refuses
it (N/A CONFIG_INVALID, which blocks finalization) rather than scoring a silent 0%."""

from django.core.checks import Error, register


@register()
def check_client_required_fields(app_configs, **kwargs):
    from .metrics.rm import ClientFieldsConfigError, client_required_fields

    try:
        client_required_fields()
    except ClientFieldsConfigError as exc:
        return [
            Error(
                str(exc),
                hint="Fix CLIENT_REQUIRED_FIELDS in the Django settings.",
                id="performance.E001",
            )
        ]
    return []
