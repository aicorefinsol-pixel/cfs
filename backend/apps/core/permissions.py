from rest_framework.permissions import BasePermission


def require_perm(perm: str) -> type[BasePermission]:
    """A DRF permission class that allows logged-in users holding `perm` (via a role)."""

    class _RequirePerm(BasePermission):
        required_perm = perm

        def has_permission(self, request, view):
            user = request.user
            return bool(user and user.is_authenticated and user.has_perm(perm))

    _RequirePerm.__name__ = f"RequirePerm[{perm}]"
    return _RequirePerm


def require_any_perm(*perms: str) -> type[BasePermission]:
    """Logged-in users holding at least one of `perms`. Object scope is re-checked in services."""

    class _RequireAnyPerm(BasePermission):
        required_perms = perms

        def has_permission(self, request, view):
            user = request.user
            return bool(user and user.is_authenticated and any(user.has_perm(p) for p in perms))

    _RequireAnyPerm.__name__ = f"RequireAnyPerm[{','.join(perms)}]"
    return _RequireAnyPerm
