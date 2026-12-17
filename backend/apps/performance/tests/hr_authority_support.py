"""Test helper (owner decision, accounts 0030): HR now holds performance.configure_hr_kpis and
performance.review_hr_performance. The older tests that pin the HR-restricted refusal of D-02 / D-03
(\"an HR plan or an HR employee's month needs the HR authority\") keep their meaning by using an HR
reviewer WITHOUT those two grants: they are removed from the HR group inside the test (rolled back
with it), and the user is read again so no cached permission survives."""

from django.contrib.auth.models import Group, Permission

from apps.accounts.models import User

HR_AUTHORITY = ("configure_hr_kpis", "review_hr_performance")


def strip_hr_authority():
    """Remove the two HR-authority grants from the HR group (within the current test only)."""
    group = Group.objects.get(name="HR")
    group.permissions.remove(
        *Permission.objects.filter(content_type__app_label="performance", codename__in=HR_AUTHORITY)
    )


def reread(user):
    """The same account, read again (the permission cache lives on the instance)."""
    return User.objects.get(pk=user.pk)
