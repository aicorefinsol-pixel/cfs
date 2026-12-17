"""Verification and servicing ownership stay separate (owner rule).

A user who personally decided a CRM identity relationship of an Insurance record must not make
THEMSELVES its servicing owner by any route (record, policy or renewal case). The test is the
decision history (who verified or applied a link, revoked ones included), never today's roles.
Another authorised Insurance Manager may make them the owner; a user who already is the record's
servicing owner keeps their normal rights on it.
"""

from .errors import InsuranceAccessDenied
from .models import InsuranceClient, InsuranceCrmLink

MESSAGE = (
    "You verified this record's CRM identity, so you cannot make yourself responsible for it. "
    "Another Insurance Manager must assign it."
)


def refuse_verifier_self_ownership(actor, employee, client_id) -> None:
    """Call before `actor` makes `employee` responsible for the record, one of its policies or
    one of its renewal cases."""
    if actor is None or employee is None or employee.user_id != actor.pk:
        return
    if InsuranceClient.objects.filter(pk=client_id, responsible_employee_id=employee.pk).exists():
        return
    if InsuranceCrmLink.objects.filter(insurance_client_id=client_id, verified_by=actor).exists():
        raise InsuranceAccessDenied(MESSAGE)
