"""Prospect -> Insurance Client conversion (Dec 2026).

Business rule: a prospect becomes a client ONLY after the purchase is confirmed and the policy is
ISSUED. This service therefore takes the issued policy's details (policy number, insurer, issue
date, premium, dates) and creates, in ONE transaction:

  prospect (locked) -> status CONVERTED + history -> InsuranceClient (source_prospect link)
  -> InsurancePolicy + first term -> ProspectConversion (OneToOne = no duplicate) -> I15 credit.

It reuses the existing client and policy services (their validation, duplicate review, policy
number reservation and audit), so the conversion creates exactly what manual creation creates.
Concurrency: the prospect row is locked FOR UPDATE and ProspectConversion.prospect is unique, so
two simultaneous conversions can never both succeed. The source employee (original sourcer) is
preserved on the conversion row and is the one credited; the processing employee is recorded
separately.
"""

from datetime import date

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.errors import FieldValidationError

from . import client_policy_services as cps
from . import scope, services
from .errors import InsuranceStateConflict, ProspectNotFound, VersionConflict
from .models import (
    EventKind,
    InsuranceClient,
    InsurancePolicy,
    Prospect,
    ProspectConversion,
    ProspectEvent,
    ProspectStatus,
)

AUDIT_CONVERTED = "insurance.prospect_converted"


def _issued_on(raw) -> date:
    if not isinstance(raw, date):
        raise FieldValidationError(fields={"policy.policy_issued_on": ["Enter the issue date."]})
    if raw > timezone.localdate():
        raise FieldValidationError(
            fields={
                "policy.policy_issued_on": ["The policy cannot have been issued in the future."]
            }
        )
    return raw


def _hook_credit(conversion: ProspectConversion, actor) -> None:
    """I15: credit the ORIGINAL source employee for the issued policy (idempotent)."""
    from apps.sourcing import credit_services

    credit_services.credit_insurance_issued(conversion=conversion, actor=actor)


@transaction.atomic
def convert_prospect(*, actor, prospect_id: int, version: int, data: dict) -> ProspectConversion:
    services._require_access(actor)
    prospect = (
        Prospect.objects.select_for_update(of=("self",))
        .select_related("insurance_type", "responsible_employee", "source_employee")
        .filter(pk=prospect_id, pk__in=scope.prospects(actor).values("pk"))
        .first()
    )
    if prospect is None:
        raise ProspectNotFound()
    if prospect.version != version:
        raise VersionConflict()
    if ProspectConversion.objects.filter(prospect_id=prospect.pk).exists():
        raise InsuranceStateConflict("This prospect has already been converted to a client.")
    if not data.get("confirm_policy_issued"):
        raise FieldValidationError(
            fields={
                "confirm_policy_issued": [
                    "Convert only after the purchase is confirmed and the policy is issued. "
                    "A proposal, quotation or verbal confirmation is not a conversion."
                ]
            }
        )
    client_data, policy_data = dict(data["client"]), dict(data["policy"])
    processing = prospect.responsible_employee or scope.acting_employee(actor)
    issued_on = _issued_on(policy_data.pop("policy_issued_on", None))
    evidence_ref = (policy_data.pop("evidence_ref", "") or "").strip()

    before_status = prospect.status
    if prospect.status != ProspectStatus.CONVERTED:
        prospect.status = ProspectStatus.CONVERTED
        ProspectEvent.objects.create(
            prospect=prospect,
            kind=EventKind.STATUS_CHANGED,
            old_status=before_status,
            new_status=ProspectStatus.CONVERTED,
            changes={"via": "convert_to_client"},
            actor=actor,
        )
        record(
            action=services.AUDIT_STATUS_CHANGED,
            entity_type=services.ENTITY,
            entity_id=prospect.pk,
            actor=actor,
            old={"status": before_status},
            new={"status": ProspectStatus.CONVERTED},
            extra={"via": "convert_to_client"},
        )
    prospect.version += 1
    prospect.updated_by = actor
    prospect.save()

    client = cps.create_client(
        actor=actor,
        data={
            "name": (client_data.get("name") or "").strip() or prospect.name,
            "mobile": client_data.get("mobile"),
            "email": client_data.get("email", ""),
            "address": client_data.get("address", ""),
            "remarks": client_data.get("remarks", ""),
            "responsible_employee": processing.pk if processing else None,
            "source_prospect": prospect.pk,
            "confirm_duplicate": client_data.get("confirm_duplicate", False),
        },
    )
    policy = cps.create_policy(
        actor=actor,
        data={
            **policy_data,
            "client": client.pk,
            "insurance_type": prospect.insurance_type_id,
            "insurance_type_details": policy_data.get("insurance_type_details")
            or prospect.insurance_type_details,
            "responsible_employee": processing.pk if processing else None,
        },
    )
    term = policy.current_term
    try:
        with transaction.atomic():
            conversion = ProspectConversion.objects.create(
                prospect=prospect,
                client=InsuranceClient.objects.get(pk=client.pk),
                policy=InsurancePolicy.objects.get(pk=policy.pk),
                term=term,
                source_employee=prospect.source_employee,
                processing_employee=processing,
                converted_by=actor,
                policy_issued_on=issued_on,
                first_year_premium=term.premium_amount,
                evidence_ref=evidence_ref,
            )
    except IntegrityError:  # the unique prospect / client / policy backstop
        raise InsuranceStateConflict(
            "This prospect has already been converted to a client."
        ) from None
    record(
        action=AUDIT_CONVERTED,
        entity_type=services.ENTITY,
        entity_id=prospect.pk,
        actor=actor,
        new={"client_id": client.pk, "policy_id": policy.pk},
        extra={
            "source_employee_id": prospect.source_employee_id,
            "processing_employee_id": processing.pk if processing else None,
            "policy_issued_on": issued_on.isoformat(),
        },
    )
    _hook_credit(conversion, actor)
    return conversion
