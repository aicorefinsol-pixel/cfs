"""Which CRM <-> Insurance relationships are real (owner rule, Dec 2026). Read-only queries;
the one place that WRITES a relationship is apps.insurance.work.

A relationship is VERIFIED only by an ACTIVE InsuranceCrmLink. No name, mobile, e-mail, PAN or
earlier link proves that two records are the same person.

A receipt (InsuranceBusinessReceipt) is
- VERIFIED: it has an ACTIVE link;
- UNVERIFIED: it points at a CRM record and has no link (created automatically before the rule;
  it waits in a legacy review work item), or its link was REVOKED or rejected;
- manual: no CRM record and no link.
A revoked or rejected receipt is kept, but downstream Insurance views read VALID receipts only.
A replacement relationship uses a new receipt WITHOUT source_transaction (that column stays on
the first receipt, under its unchanged unique rule), so the CRM record of a receipt is read
through source_of()."""

from django.db.models import Q

from .models import InsuranceBusinessReceipt, InsuranceLinkStatus

ACTIVE = InsuranceLinkStatus.ACTIVE
REVOKED = InsuranceLinkStatus.REVOKED


def verified_receipts():
    return InsuranceBusinessReceipt.objects.filter(crm_link__status=ACTIVE)


def unverified_receipts():
    return InsuranceBusinessReceipt.objects.filter(
        Q(source_transaction__isnull=False, crm_link__isnull=True) | Q(crm_link__status=REVOKED)
    )


def without_revoked(queryset):
    """`queryset` of receipts without those whose relationship was revoked or rejected."""
    return queryset.exclude(crm_link__status=REVOKED)


def valid_receipts():
    return without_revoked(InsuranceBusinessReceipt.objects.all())


def clients_of_other_crm_clients(cfs_client_id):
    """Insurance record ids that already hold business of ANOTHER CRM client, verified or still
    waiting for legacy review. Such a record is never reused."""
    return (
        valid_receipts()
        .filter(
            (
                Q(source_transaction__isnull=False, crm_link__isnull=True)
                & ~Q(source_transaction__client_id=cfs_client_id)
            )
            | (Q(crm_link__status=ACTIVE) & ~Q(crm_link__cfs_client_id=cfs_client_id))
        )
        .values("client_id")
    )


def source_of(receipt):
    """The CRM business record behind a receipt, or None for a manual one."""
    if receipt.source_transaction_id is not None:
        return receipt.source_transaction
    link = getattr(receipt, "crm_link", None)
    return None if link is None else link.business_transaction


def identity_verified(receipt):
    """True / False for CRM business; None for a manual receipt."""
    link = getattr(receipt, "crm_link", None)
    if link is not None:
        return link.status == ACTIVE
    return None if receipt.source_transaction_id is None else False
