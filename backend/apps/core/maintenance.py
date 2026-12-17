from django.conf import settings
from django.http import JsonResponse


SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class MigrationReadOnlyMiddleware:
    """Temporarily block HTTP write requests during database migration."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not getattr(settings, "MIGRATION_READ_ONLY", False):
            return self.get_response(request)

        if request.method.upper() in SAFE_METHODS:
            return self.get_response(request)

        response = JsonResponse(
            {
                "code": "migration_read_only",
                "detail": (
                    "The service is temporarily read-only for a database "
                    "migration. Please retry shortly."
                ),
            },
            status=503,
        )
        response["Retry-After"] = "300"
        response["Cache-Control"] = "no-store, private"
        return response
