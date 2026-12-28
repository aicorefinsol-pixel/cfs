"""Relationship Managers. Their page, figures and tabs stay in `apps.crm.employee_activity`,
unchanged. This only adds what every employee now has: duties, pending items and the KRA."""

from functools import cached_property

from apps.crm import employee_activity as rm_activity

from .core import OPEN, OVERDUE, StaffActivity


class RmStaffActivity(StaffActivity):
    role, role_label = "RM", "Relationship Manager"

    @cached_property
    def rm(self) -> rm_activity.EmployeeActivity:
        return rm_activity.EmployeeActivity(self.employee, self.first, self.last, self.now)

    @cached_property
    def headline(self) -> list[dict]:
        rows = self.rm
        return [
            {
                "label": "Calls",
                "value": rm_activity.EmployeeActivity._call_counts(rows.calls)["total"],
                "target": rows.target(rm_activity.CALLS_METRIC)["value"],
                "tone": "neutral",
            },
            {
                "label": "Meetings",
                "value": sum(m["counted"] for m in rows.meetings),
                "target": rows.target(rm_activity.MEETINGS_METRIC)["value"],
                "tone": "neutral",
            },
        ]

    def pending_records(self):
        out = []
        for f in self.rm.follow_ups(scope=rm_activity.OPEN_NOW):
            item = self._pending_row(
                f"followup-{f['source']}-{f['id']}",
                "Follow-up",
                f["party_name"],
                f["party_ref"],
                f["set_at"],
                f["due_at"],
                f["notes"] or None,
            )
            # the RM screen's own word for it, so both tabs always say the same
            late = f["status"] == rm_activity.OVERDUE
            item["state"] = OVERDUE if late else OPEN
            item["cells"]["status"] = f["status"].replace("_", " ").capitalize()
            out.append(item)
        return out
