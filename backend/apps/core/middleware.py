import uuid

from django.conf import settings

from .request_context import RequestContext, reset_request_context, set_request_context


def _client_ip(request) -> str | None:
    """The client address for the audit log and login throttling (security fix J-3).

    X-Forwarded-For is trusted only for the number of reverse proxies the deployment declares
    (settings.TRUSTED_PROXY_COUNT, default 0 = ignore the header). With N trusted proxies the
    client is the N-th address from the RIGHT, because a client can prepend any value it likes
    to the left of the list; the leftmost value is therefore never used."""
    trusted = int(getattr(settings, "TRUSTED_PROXY_COUNT", 0) or 0)
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if trusted > 0 and forwarded:
        hops = [part.strip() for part in forwarded.split(",") if part.strip()]
        if len(hops) >= trusted:
            return hops[-trusted] or None
    return request.META.get("REMOTE_ADDR") or None


class RequestContextMiddleware:
    """Gives every request an id and exposes IP, user agent and user to the audit recorder."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = uuid.uuid4()
        request.request_id = request_id
        ctx = RequestContext(
            request_id=request_id,
            ip=_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:256],
            request=request,  # request.user is read lazily: it changes during login/logout
        )
        token = set_request_context(ctx)
        try:
            response = self.get_response(request)
        finally:
            reset_request_context(token)
        response["X-Request-ID"] = str(request_id)
        if request.path_info.startswith("/api/"):
            # Answers depend on who is signed in and on their access at that moment: neither the
            # browser nor any proxy on the way may keep or re-serve one (JSON and downloads).
            response["Cache-Control"] = "no-store, private"
        return response
