"""`python manage.py report_rm_kra_overrides [--json]`

Dec 2026: READ-ONLY report of RM_KRA plan assignments that sit on an employee who is NOT an active
Relationship Management employee (cross-department or inactive). It never writes. Output holds
employee ids, department codes, dates and counts only - no names or contact data. Run it against
the database you want checked; it changes nothing."""

import json

from django.core.management.base import BaseCommand

from apps.performance.models import EmployeeKPIAssignment, KPIPlanFamily


class Command(BaseCommand):
    help = "Read-only: RM_KRA overrides on employees outside the active RM department."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true")

    def handle(self, *args, **options):
        rows = []
        qs = EmployeeKPIAssignment.objects.filter(
            weight_version__configuration="RM_KRA"
        ).select_related("employee", "employee__department")
        for a in qs.order_by("employee_id", "effective_from"):
            dept = a.employee.department.code if a.employee.department_id else None
            if dept != "RM" or not a.employee.is_active:
                rows.append(
                    {
                        "assignment": a.pk,
                        "employee_id": a.employee_id,
                        "department": dept,
                        "employee_active": a.employee.is_active,
                        "effective_from": str(a.effective_from),
                        "effective_to": str(a.effective_to) if a.effective_to else None,
                        "has_reason": bool((a.reason or "").strip()),
                    }
                )
        defaults = []
        from apps.performance.models import KPIPlanDefault  # noqa: PLC0415

        for d in KPIPlanDefault.objects.filter(configuration="RM_KRA").select_related("department"):
            if d.department.code != "RM":
                defaults.append({"default": d.pk, "department": d.department.code})
        out = {
            "cross_department_or_inactive_overrides": rows,
            "non_rm_department_defaults": defaults,
            "total_rm_kra_overrides": qs.count(),
            "family_registered": KPIPlanFamily.objects.filter(code="RM_KRA").exists(),
        }
        if options["json"]:
            self.stdout.write(json.dumps(out, indent=2))
        else:
            self.stdout.write(f"RM_KRA overrides in total: {out['total_rm_kra_overrides']}")
            self.stdout.write(f"Cross-department or inactive overrides: {len(rows)}")
            for r in rows:
                self.stdout.write(
                    f"  assignment {r['assignment']}: "
                    f"employee {r['employee_id']} dept={r['department']} "
                    f"active={r['employee_active']} from "
                    f"{r['effective_from']} to {r['effective_to']}"
                )
            self.stdout.write(f"Non-RM department defaults for RM_KRA: {len(defaults)}")
