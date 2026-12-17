"""Login rate limits (security fix A-2).

Two independent limits, both checked before the password is: per client address and per
submitted email (normalised, so case and spaces do not reset the count). The same 429 answer
is given whether or not the account exists, so the limit is not an account-enumeration oracle.
Rates come from REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] ("login_ip", "login_email").

The counters live in Django's cache. Without a shared cache (CACHES not configured) each
server process keeps its own counters; production should point CACHES at Redis so the limit is
global (see the deployment guide).
"""

from rest_framework.throttling import SimpleRateThrottle

from apps.core.middleware import _client_ip

from ..managers import normalize_email


class LoginIpThrottle(SimpleRateThrottle):
    scope = "login_ip"

    def get_cache_key(self, request, view):
        ip = _client_ip(request) or self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ip}


class LoginEmailThrottle(SimpleRateThrottle):
    scope = "login_email"

    def get_cache_key(self, request, view):
        email = normalize_email(
            str(request.data.get("email", "") if hasattr(request, "data") else "")
        )
        if not email:
            return None  # nothing to count; the serializer refuses the request anyway
        return self.cache_format % {"scope": self.scope, "ident": email}
