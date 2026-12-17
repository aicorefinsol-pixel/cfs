"""For tests about something else that need CRM business already linked to an Insurance record.
It uses the only real path (the work item, the system's choice of reviewer, the reviewer's
decision); nothing writes a receipt or a link directly. At least one eligible independent
Insurance verifier must exist."""

from django.db import transaction

from apps.accounts.models import User
from apps.insurance import work
from apps.insurance.models import InsuranceCrmLink, InsuranceWorkItem


def link_through_work(txn):
    """Link a VERIFIED CRM record and return its receipt. The assigned reviewer creates a new
    record (no servicing owner), unless an earlier decision for the same CRM client applies."""
    work.on_transaction_verified(txn)
    item = InsuranceWorkItem.objects.get(business_transaction=txn)
    if item.status != "VERIFIED":
        assert item.assignee is not None, f"no eligible reviewer: {item.attention}"
        with transaction.atomic():
            work.create_record(
                actor=User.objects.get(pk=item.assignee.user_id),
                item_id=item.pk,
                version=item.version,
                note="Test setup: not one of the suggested records",
            )
    link = InsuranceCrmLink.objects.select_related("receipt__client").get(
        business_transaction=txn, status="ACTIVE"
    )
    return link.receipt
