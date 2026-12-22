"""Configure the Insurance dropdowns (insurance types, sourced-by categories).

Read-only unless --apply is given. Every applied change is audited as a system action (hidden
from audit-log readers who do not meet the Insurance access conditions).

    manage.py manage_insurance_options --list
    manage.py manage_insurance_options --verify        (read-only: Health, General, Life, Other
                                                         active exactly once; Work not selectable)
    manage.py manage_insurance_options --kind type --add "Term Life" [--code TERM_LIFE]
        [--requires-details] [--sort-order 10] [--apply]
    manage.py manage_insurance_options --kind source --deactivate CODE [--apply]
    manage.py manage_insurance_options --kind source --reactivate CODE [--apply]

Options are never deleted (prospects keep their value); the last active option of a kind cannot
be deactivated.
"""

import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.audit.services import record

from ...models import InsuranceOption, OptionKind

KINDS = {"type": OptionKind.INSURANCE_TYPE, "source": OptionKind.SOURCE_CATEGORY}
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,31}$")


def code_from_label(label: str) -> str:
    code = re.sub(r"[^A-Z0-9]+", "_", label.upper()).strip("_")[:32]
    if not code or not code[0].isalpha():
        raise CommandError("Give --code: the label does not start with a letter.")
    return code


class Command(BaseCommand):
    help = "List, add, deactivate or reactivate Insurance types and sourced-by categories."

    def add_arguments(self, parser):
        parser.add_argument("--list", action="store_true")
        parser.add_argument(
            "--verify",
            action="store_true",
            help="Read-only check of the four selectable insurance types and the Work option.",
        )
        parser.add_argument("--kind", choices=sorted(KINDS))
        action = parser.add_mutually_exclusive_group()
        action.add_argument("--add", metavar="LABEL")
        action.add_argument("--deactivate", metavar="CODE")
        action.add_argument("--reactivate", metavar="CODE")
        parser.add_argument("--code")
        parser.add_argument("--requires-details", action="store_true")
        parser.add_argument("--sort-order", type=int, default=100)
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the change (default: show what would change).",
        )

    def handle(self, *args, **opts):
        if opts["list"]:
            self._list()
            return
        if opts["verify"]:
            self._verify()
            return
        if not opts["kind"]:
            raise CommandError("Give --kind type or --kind source (or --list).")
        kind = KINDS[opts["kind"]]
        if opts["add"]:
            self._add(kind, opts)
        elif opts["deactivate"]:
            self._set_active(kind, opts["deactivate"], False, opts["apply"])
        elif opts["reactivate"]:
            self._set_active(kind, opts["reactivate"], True, opts["apply"])
        else:
            raise CommandError("Give --add, --deactivate or --reactivate.")

    def _verify(self):
        """Never writes. Prints what is wrong and the exact command that would fix it; a missing
        option is added, an inactive one is NEVER reactivated here (an Admin may have turned it
        off on purpose), and Work is only reported."""
        rows = list(InsuranceOption.objects.filter(kind=OptionKind.INSURANCE_TYPE).order_by("id"))

        def matches(row, code, prefix):
            return row.code.upper() == code or row.label.strip().lower().startswith(prefix)

        problems = 0
        for code, prefix, label, sort in (
            ("HEALTH", "health", "Health", 5),
            ("GENERAL", "general", "General", 7),
            ("LIFE", "life", "Life", 10),
            ("OTHER", "other", "Other", 90),
        ):
            found = [r for r in rows if matches(r, code, prefix)]
            active = [r for r in found if r.is_active]
            if not found:
                problems += 1
                self.stdout.write(
                    f"MISSING  {label}. Add it with: manage.py manage_insurance_options "
                    f'--kind type --add "{label}" --code {code} --sort-order {sort} --apply'
                )
            elif not active:
                problems += 1
                self.stdout.write(
                    f"INACTIVE {label} ({found[0].code}); left as is. If that is not intended: "
                    f"manage.py manage_insurance_options --kind type --reactivate "
                    f"{found[0].code} --apply"
                )
            elif len(active) > 1:
                problems += 1
                codes = ", ".join(r.code for r in active)
                self.stdout.write(f"DUPLICATE {label}: {codes}. Deactivate the extra one by hand.")
            else:
                self.stdout.write(f"OK       {label} ({active[0].code}) is active once.")
        work = [r for r in rows if r.code.upper() == "WORK" or r.label.strip().lower() == "work"]
        if any(r.is_active for r in work):
            problems += 1
            self.stdout.write(
                "WORK     is still selectable. Run: manage.py migrate insurance, or "
                "manage_insurance_options --kind type --deactivate WORK --apply"
            )
        else:
            note = "inactive (existing records keep it)" if work else "not present"
            self.stdout.write(f"OK       Work is {note}.")
        self.stdout.write(
            "All four types are configured." if not problems else f"{problems} item(s) need action."
        )

    def _list(self):
        for option in InsuranceOption.objects.order_by("kind", "sort_order", "label", "id"):
            state = "active" if option.is_active else "inactive"
            details = ", needs details" if option.requires_details else ""
            line = f"{option.kind:16} {option.code:32} {option.label} ({state}{details})"
            self.stdout.write(line)

    def _add(self, kind, opts):
        label = (opts["add"] or "").strip()
        if not label or len(label) > 100:
            raise CommandError("The label must be 1-100 characters.")
        code = (opts["code"] or code_from_label(label)).strip().upper()
        if not _CODE.match(code):
            raise CommandError("Use 1-32 capital letters, digits or _, starting with a letter.")
        if InsuranceOption.objects.filter(kind=kind, code=code).exists():
            raise CommandError(f"{kind} {code} already exists.")
        if opts["sort_order"] < 0:
            raise CommandError("--sort-order must be 0 or more.")
        values = {
            "kind": kind,
            "code": code,
            "label": label,
            "requires_details": opts["requires_details"],
            "sort_order": opts["sort_order"],
        }
        if not opts["apply"]:
            self.stdout.write(f"Would add {values}. Re-run with --apply to write it.")
            return
        with transaction.atomic():
            option = InsuranceOption.objects.create(**values)
            record(
                action="insurance.option_added",
                entity_type="insurance_option",
                entity_id=option.pk,
                actor=None,
                use_request_user=False,
                new=values,
            )
        self.stdout.write(self.style.SUCCESS(f"Added {kind} {code}."))

    def _set_active(self, kind, raw_code, active: bool, apply: bool):
        code = raw_code.strip().upper()
        option = InsuranceOption.objects.filter(kind=kind, code=code).first()
        if option is None:
            raise CommandError(f"{kind} {code} does not exist.")
        if option.is_active == active:
            self.stdout.write(f"{kind} {code} is already {'active' if active else 'inactive'}.")
            return
        others = InsuranceOption.objects.filter(kind=kind, is_active=True).exclude(pk=option.pk)
        if not active and not others.exists():
            raise CommandError(f"{code} is the last active {kind}; add another one first.")
        verb = "reactivate" if active else "deactivate"
        if not apply:
            self.stdout.write(f"Would {verb} {kind} {code}. Re-run with --apply to write it.")
            return
        with transaction.atomic():
            option = InsuranceOption.objects.select_for_update().get(pk=option.pk)
            option.is_active = active
            option.save(update_fields=["is_active", "updated_at"])
            record(
                action=f"insurance.option_{verb}d",
                entity_type="insurance_option",
                entity_id=option.pk,
                actor=None,
                use_request_user=False,
                old={"is_active": not active},
                new={"is_active": active},
            )
        self.stdout.write(self.style.SUCCESS(f"{verb.capitalize()}d {kind} {code}."))
