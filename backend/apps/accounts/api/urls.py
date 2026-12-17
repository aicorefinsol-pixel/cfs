from django.urls import path
from rest_framework.routers import SimpleRouter

from .role_grant_views import RoleGrantRequestViewSet
from .views import (
    CsrfView,
    LoginView,
    LogoutView,
    MeView,
    PasswordChangeView,
    RoleListView,
    UserViewSet,
)

router = SimpleRouter()
router.register("users", UserViewSet, basename="user")
# Listed BEFORE the users router: "users/role-grant-requests/" would otherwise read as a user id.
role_grant_router = SimpleRouter()
role_grant_router.register(
    "users/role-grant-requests", RoleGrantRequestViewSet, basename="role-grant-request"
)

urlpatterns = [
    path("auth/csrf/", CsrfView.as_view(), name="auth-csrf"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("auth/me/", MeView.as_view(), name="auth-me"),
    path("auth/password-change/", PasswordChangeView.as_view(), name="auth-password-change"),
    path("roles/", RoleListView.as_view(), name="roles"),
    *role_grant_router.urls,
    *router.urls,
]
