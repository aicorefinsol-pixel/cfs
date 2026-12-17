"""P1 (27 Oct 2026, owner instruction of 27 Oct 18:03): MIS verification is bounded by department.

The MIS Executive role held crm.verify_transaction (every KPI bucket) and clients.update_kyc
(every client), which let an MIS user filed under Insurance verify Loan business, or one filed
nowhere verify everything - bypassing the department boundaries (Operations: SIP, LUMPSUM,
OTHER + KYC; Insurance: INSURANCE; Loan: LOAN). This REMOVES exactly those two grants from the
MIS Executive group. An MIS employee filed under Operations keeps verifying the Operations
buckets and KYC through the department rule (apps/org/department_access.py); MIS keeps its KPI
actuals entry and its read access. No other role, grant or membership is touched (Admin keeps
clients.update_kyc). Earlier owner decision D-05 ("MIS verifies transactions and KYC") is kept
in that department-bounded form.
ROLE_PERMISSIONS is the frozen role-seed state after this migration; tests pin it against
apps/accounts/roles.py.
Reverse: gives exactly those two grants back to the MIS Executive group.
"""

import importlib

from django.db import migrations

_previous = importlib.import_module("apps.accounts.migrations.0015_hr_iap_verification")
_permission = _previous._permission

MIS = "MIS Executive"
REMOVED = {MIS: ["crm.verify_transaction", "clients.update_kyc"]}
ROLE_PERMISSIONS = {
    role: [c for c in codes if c not in REMOVED.get(role, [])]
    for role, codes in _previous.ROLE_PERMISSIONS.items()
}


def remove_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in REMOVED.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.remove(*[_permission(apps, code) for code in codes])


def restore_grants(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    for role, codes in REMOVED.items():
        group = Group.objects.filter(name=role).first()
        if group is not None:
            group.permissions.add(*[_permission(apps, code) for code in codes])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0015_hr_iap_verification")]

    operations = [migrations.RunPython(remove_grants, restore_grants)]
