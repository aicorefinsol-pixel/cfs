"""Round 3 (WS-C, C6): a task created from a task type (template) keeps the type's
acknowledgement / verification settings on EDIT as well as on create (security fix D-2). The
create path was already tested; the edit path was not. Test-only."""

import pytest

from apps.tasks.models import Task

from .test_clocks import TASKS, _classified

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("field", ["verification_required", "acknowledgment_required"])
def test_an_edit_can_never_switch_a_template_setting(client_for, ops, template, field):
    manager = client_for(ops["manager"])
    created = manager.post(
        TASKS,
        _classified(
            title="Broker mapping",
            assigned_to=ops["rahul_emp"].pk,
            template=template("BROKER_MAPPING").pk,
        ),
    )
    assert created.status_code == 201, created.content
    task = Task.objects.get(pk=created.json()["id"])
    before = (task.version, task.acknowledgment_required, task.verification_required)
    flipped = not getattr(task, field)  # sending the type's own value is not a change
    r = manager.patch(f"{TASKS}{task.pk}/", {"version": task.version, field: flipped})
    assert r.status_code == 400, r.content
    assert r.json()["fields"] == {field: ["Set by the selected task type."]}
    task.refresh_from_db()
    assert (task.version, task.acknowledgment_required, task.verification_required) == before
    # other fields of the same task are still editable
    ok = manager.patch(f"{TASKS}{task.pk}/", {"version": task.version, "title": "Renamed"})
    assert ok.status_code == 200 and ok.json()["title"] == "Renamed"
