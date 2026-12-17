"""Department-wise client creation / linking after automatic verification.

  Insurance  -> InsuranceClient (created by the existing conversion service; referenced here)
  Loan       -> LoanClient   (person-level, unique mobile; a repeat customer is linked, not copied)
  SIP/Lumpsum-> CRM clients.Client owned by the RM selected on the prospect (matched by mobile)

Existing relationships are never overwritten: a mobile that already belongs to a client of a
DIFFERENT RM is refused with a clear message instead of being silently reassigned.
"""

import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import record

from .errors import SourcingConflict
from .models import (
    EventKind,
    LoanClient,
    LoanClientEvent,
    LoanClientStatus,
    Product,
    SourcedProspect,
)
from .workflow_services import _audit, _event


def insurance_client_ref(conversion) -> dict:
    c = conversion.client
    return {"type": "insurance", "id": c.pk, "code": f"INS-{c.pk}", "name": c.name}


def client_of(p: SourcedProspect) -> dict | None:
    """The client record the prospect created / is linked to (None until completion)."""
    if p.product == Product.INSURANCE and p.insurance_prospect_id:
        from apps.insurance.models import ProspectConversion

        conv = (
            ProspectConversion.objects.select_related("client")
            .filter(prospect_id=p.insurance_prospect_id)
            .first()
        )
        return insurance_client_ref(conv) if conv else None
    if p.loan_client_id:
        c = p.loan_client
        return {"type": "loan", "id": c.pk, "code": c.client_code, "name": c.name}
    if p.crm_client_id:
        c = p.crm_client
        return {"type": "crm", "id": c.pk, "code": c.client_code, "name": c.name}
    return None


def create_or_link_client(actor, p: SourcedProspect, evidence, txn) -> dict:
    if p.product == Product.LOAN:
        client = _loan_client(actor, p, evidence)
    else:
        client = _crm_client(actor, p, evidence, txn)
    _event(
        p,
        EventKind.CLIENT,
        actor,
        note=(
            f"{client['type']} client {client['code']} "
            f"{'linked' if client['linked'] else 'created'}"
        ),
        meta=client,
    )
    _audit(
        "sourcing.client_linked" if client["linked"] else "sourcing.client_created",
        p,
        actor,
        new=client,
    )
    return client


# --- Loan -------------------------------------------------------------------------------------


def _loan_event(client, action, actor, note="", **changes):
    LoanClientEvent.objects.create(
        client=client, action=action, note=note[:2000], changes=changes, actor=actor
    )


def _loan_client(actor, p, evidence) -> dict:
    owner = p.processing_employee
    existing_for_mobile = LoanClient.objects.filter(mobile=p.mobile).exists()
    if owner is None and not existing_for_mobile:
        # Dec 2026 (Part G): a new Loan client is owned by the processing employee. Without one,
        # stop BEFORE any write rather than create an ownerless record (or fail half-way).
        raise SourcingConflict(
            "This loan has no processing employee, so the Loan client cannot be created. "
            "Assign the Loan employee first."
        )
    existing = LoanClient.objects.select_for_update().filter(mobile=p.mobile).first()
    linked = existing is not None
    if existing is None:
        try:
            with transaction.atomic():
                existing = LoanClient.objects.create(
                    client_code=f"TMP-{uuid.uuid4().hex[:18]}",
                    name=p.name,
                    name_key=p.name_key,
                    mobile=p.mobile,
                    owner=owner,
                    source_employee=p.source_employee,
                    prospect=p,
                    created_by=actor,
                )
        except IntegrityError:  # a concurrent submission created the same person first
            existing = LoanClient.objects.select_for_update().get(mobile=p.mobile)
            linked = True
        else:
            existing.client_code = f"LN-{existing.pk:05d}"
            existing.save(update_fields=["client_code"])
            _loan_event(
                existing,
                "created",
                actor,
                "Created from verified disbursement evidence",
                prospect_id=p.pk,
                reference=evidence.reference,
                amount=str(evidence.amount),
                owner_id=owner.pk,
                source_employee_id=p.source_employee_id,
            )
    if linked:
        if existing.status != LoanClientStatus.ACTIVE:
            existing.status = LoanClientStatus.ACTIVE
            existing.version += 1
            existing.save()
            _loan_event(existing, "reactivated", actor, "New disbursed loan", prospect_id=p.pk)
        _loan_event(
            existing,
            "loan_linked",
            actor,
            f"Loan {evidence.reference} linked",
            prospect_id=p.pk,
            reference=evidence.reference,
            amount=str(evidence.amount),
        )
    p.loan_client = existing
    p.save(update_fields=["loan_client"])
    return {
        "type": "loan",
        "id": existing.pk,
        "code": existing.client_code,
        "name": existing.name,
        "owner_id": existing.owner_id,
        "linked": linked,
    }


# --- SIP / Lumpsum: the RM's existing client list ---------------------------------------------


def _crm_client(actor, p, evidence, txn) -> dict:
    from apps.clients import field_history
    from apps.clients.conversion import _lock, _next_client_code, normalize_mobile
    from apps.clients.models import Client, ClientAssignment, ClientEvent

    rm = p.client_owner
    key = normalize_mobile(p.mobile)
    _lock([f"m:{key}"])
    existing = (
        Client.objects.select_for_update()
        .select_related("assigned_rm")
        .filter(mobile_normalized=key)
        .first()
    )
    if existing is not None:
        if not existing.is_active:
            raise SourcingConflict(
                f"Client {existing.client_code} with this mobile is inactive. "
                "Ask Admin to reactivate it first."
            )
        if existing.assigned_rm_id != rm.pk:
            raise SourcingConflict(
                f"This mobile already belongs to client {existing.client_code}, owned by "
                f"{existing.assigned_rm.full_name}. Select that Relationship Manager, or ask Admin "
                "to reassign the client first. Existing relationships are never changed silently."
            )
        ClientEvent.objects.create(
            client=existing,
            action="client.business_linked",
            actor=actor,
            reason=f"{p.product} business via company sourcing",
            changes={
                "prospect_id": p.pk,
                "product": p.product,
                "reference": evidence.reference,
                "amount": str(evidence.amount),
            },
        )
        p.crm_client = existing
        p.save(update_fields=["crm_client"])
        return {
            "type": "crm",
            "id": existing.pk,
            "code": existing.client_code,
            "name": existing.name,
            "owner_id": rm.pk,
            "linked": True,
        }
    now = timezone.now()
    client = Client.objects.create(
        client_code=_next_client_code(),
        name=p.name[:150],
        mobile_raw=p.mobile,
        mobile_normalized=key,
        assigned_rm=rm,
        onboarded_at=now,
        created_by=actor,
    )
    ClientAssignment.objects.create(
        client=client,
        rm=rm,
        assigned_by=actor,
        reason="Created from verified company-sourced business",
    )
    field_history.record_initial(client, actor=actor)
    ClientEvent.objects.create(
        client=client,
        action="client.created_from_sourcing",
        actor=actor,
        reason=f"{p.product} business via company sourcing",
        changes={
            "prospect_id": p.pk,
            "product": p.product,
            "reference": evidence.reference,
            "source_employee_id": p.source_employee_id,
            "processing_employee_id": p.processing_employee_id,
        },
    )
    record(
        action="client.created_from_sourcing",
        entity_type="client",
        entity_id=client.pk,
        actor=actor,
        new={"client": client.client_code, "prospect_id": p.pk, "rm_id": rm.pk},
    )
    p.crm_client = client
    p.save(update_fields=["crm_client"])
    return {
        "type": "crm",
        "id": client.pk,
        "code": client.client_code,
        "name": client.name,
        "owner_id": rm.pk,
        "linked": False,
    }
