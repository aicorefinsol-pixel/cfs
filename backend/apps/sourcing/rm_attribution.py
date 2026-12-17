"""Verified CFS Lead business, attributed to Relationship Managers (RM KPI R01-R04).

Read-only. It creates no BusinessTransaction, ledger or credit row; it only READS the records the
lead workflow already produces when Operations / Loan / Insurance verify business:

  * SIP / Lumpsum / Loan : the live (un-voided) SourcingEvidence of a COMPLETED prospect. When the
    evidence is linked to a CRM transaction, that transaction must still be VERIFIED.
  * Insurance            : the same live evidence (amount = first-year premium of the issued
    policy), or, when a policy was issued through the conversion service without evidence yet, the
    ProspectConversion itself.

Only the VERIFIED amount counts. Estimated value, quotations, proposals, interest, submitted
applications and un-verified leads never appear here. A reversal (Admin reversal or a REVERSED CRM
transaction) voids the evidence and reopens the prospect, so reversed business drops out by itself.

Attribution (one lead is counted at most ONCE per RM, whatever the number of roles that RM held):
  * the existing-client / client-owner RM: the RM of the linked CRM transaction, the RM chosen as
    client owner (SIP / Lumpsum), the existing client's RM, and, only when none of those
    exists (RM-first / Operations request leads), the RM assigned to the lead;
  * the ORIGINAL lead creator (source_employee), as the common source contribution
    (COUNT_ORIGINAL_CREATOR). A lead an Admin created without an employee record has no creator
    and gives no creator credit.
"""

from datetime import date
from decimal import Decimal

from .models import Product, SourcedProspect, SourcingEvidence, SourcingStatus

# Business decision, one switch: the original creator's source contribution also lands on the
# creator's own RM scorecard line (R01-R04) when the creator is an RM.
COUNT_ORIGINAL_CREATOR = True

_BUCKET_PRODUCT = {
    "SIP": Product.SIP,
    "LUMPSUM": Product.LUMPSUM,
    "INSURANCE": Product.INSURANCE,
    "LOAN": Product.LOAN,
}


def _owner_rm_ids(p: SourcedProspect) -> set[int]:
    ids = set()
    txn = p.transaction
    if txn is not None:
        ids.add(txn.rm_id)
    if p.client_owner_id:
        ids.add(p.client_owner_id)
    if p.existing_client_id and p.existing_client.assigned_rm_id:
        ids.add(p.existing_client.assigned_rm_id)
    if p.crm_client_id and p.crm_client.assigned_rm_id:
        ids.add(p.crm_client.assigned_rm_id)
    if not ids and p.assigned_rm_id and p.workflow in ("RM_FIRST", "OPS_REQUEST"):
        ids.add(
            p.assigned_rm_id
        )  # only when no client RM is known: never two client RMs for one business
    return ids


def _attributed(p: SourcedProspect, creator: bool = None) -> dict:
    creator = COUNT_ORIGINAL_CREATOR if creator is None else creator
    owners = _owner_rm_ids(p)
    out = {rm: "client_rm" for rm in owners}
    if creator and p.source_employee_id:
        out.setdefault(p.source_employee_id, "original_creator")
    return out


def verified_lead_business(product: str, start: date, end: date) -> list[dict]:
    """Verified business of the product, dated in [start, end], one row per prospect."""
    rows = {}
    base = SourcedProspect.objects.filter(
        product=product, status=SourcingStatus.COMPLETED
    ).select_related("transaction", "existing_client", "crm_client")
    evidence = SourcingEvidence.objects.filter(
        prospect__in=base, voided_at__isnull=True, event_date__gte=start, event_date__lte=end
    ).order_by("prospect_id", "-id")
    prospects = {p.pk: p for p in base.filter(pk__in=evidence.values("prospect_id"))}
    for ev in evidence:
        if ev.prospect_id in rows:
            continue  # at most one live evidence per prospect (DB constraint); belt and braces
        p = prospects[ev.prospect_id]
        if p.transaction_id is not None and p.transaction.status != "VERIFIED":
            continue
        rows[p.pk] = {
            "prospect_id": p.pk,
            "amount": Decimal(ev.amount),
            "date": ev.event_date,
            "transaction_id": p.transaction_id,
            "prospect": p,
        }
    if (
        product == Product.INSURANCE
    ):  # policy issued through the conversion service, no evidence row yet
        from apps.insurance.models import ProspectConversion

        has_live = set(
            SourcingEvidence.objects.filter(voided_at__isnull=True).values_list(
                "prospect_id", flat=True
            )
        )
        for p in base.filter(insurance_prospect__isnull=False).exclude(pk__in=has_live):
            conv = ProspectConversion.objects.filter(prospect_id=p.insurance_prospect_id).first()
            if (
                conv is None
                or not (start <= conv.policy_issued_on <= end)
                or conv.first_year_premium <= 0
            ):
                continue
            rows[p.pk] = {
                "prospect_id": p.pk,
                "amount": Decimal(conv.first_year_premium),
                "date": conv.policy_issued_on,
                "transaction_id": None,
                "prospect": p,
            }
    return list(rows.values())


def rm_lead_business(employee, bucket: str, start: date, end: date) -> list[dict]:
    """The verified lead business credited to RM `employee` for the KPI bucket, once per lead."""
    product = _BUCKET_PRODUCT.get(bucket)
    if product is None:
        return []
    out = []
    for row in verified_lead_business(product, start, end):
        who = _attributed(row["prospect"]).get(employee.pk)
        if who:
            out.append({**row, "attribution": who})
    return out


def lead_linked_transaction_ids() -> set[int]:
    """CRM transactions that belong to a CFS Lead. They are counted through the lead only."""
    ids = set(
        SourcedProspect.objects.filter(transaction__isnull=False).values_list(
            "transaction_id", flat=True
        )
    )
    ids |= set(
        SourcingEvidence.objects.filter(transaction__isnull=False).values_list(
            "transaction_id", flat=True
        )
    )
    return ids
