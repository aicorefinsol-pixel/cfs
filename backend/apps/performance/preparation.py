"""Who prepared a KPI configuration, read from the append-only audit log. Nothing here writes.

HR-restricted configuration is prepared by HR and approved by a DIFFERENT person holding
performance.approve_kpi_config (config_services.require_hr_approval). Every preparation action is
audited by config_services with the actor, the plan version it belongs to and whether the actor
held HR configuration authority at that moment, so a later role change cannot rewrite history.

Rows written before this rule carry no plan version id on some edits; they are still attributed
through the line, component or deduction rule they name. A clone carries its source's history.
"""

from dataclasses import dataclass

from django.db.models import Q

from apps.audit.models import AuditLog

from .models import (
    BandScheme,
    DeductionRule,
    KPIComponent,
    KPIWeight,
    KPIWeightVersion,
    ScoringRule,
)

PREFIX = "performance.config."
HR_PREPARER_KEY = "hr_preparer"

PLAN_ACTIONS = ("plan_created", "plan_updated", "plan_cloned")
LINE_ACTIONS = ("line_created", "line_updated", "line_placeholder_cleared", "line_deleted")
COMPONENT_ACTIONS = ("component_created", "component_updated", "component_deleted")
DEDUCTION_ACTIONS = (
    "deduction_rule_created",
    "deduction_rule_updated",
    "deduction_rule_deleted",
)
KPI_ACTIONS = ("kpi_created", "kpi_updated", "kpi_reprepared")
KPI_ACTIVATION_ACTION = "performance.kpi_activation_changed"
RULE_ACTIONS = ("scoring_rule_created", "scoring_rule_updated", "scoring_rule_cloned")
SCHEME_ACTIONS = ("band_scheme_created", "band_scheme_updated", "band_scheme_cloned")


@dataclass(frozen=True)
class Preparation:
    """users: everyone who created or edited it, its ancestors or what it is built from.
    hr_prepared: THIS object has a recorded edit or clone made by an account holding HR
    configuration authority at that moment (an ancestor's history does not count).
    unprepared: codes of KPI definitions it uses whose latest recorded change was not made with
    HR authority, or that have no recorded change at all."""

    users: frozenset
    hr_prepared: bool
    unprepared: tuple = ()


def _rows(entity_type: str, actions):
    return AuditLog.objects.filter(
        entity_type=entity_type, action__in=[PREFIX + action for action in actions]
    )


def _lineage(entity_type: str, clone_action: str, source_key: str, start: int) -> list[int]:
    found, frontier = [start], [start]
    while frontier:
        contexts = (
            _rows(entity_type, (clone_action,))
            .filter(entity_id__in=[str(i) for i in frontier])
            .values_list("context", flat=True)
        )
        frontier = [
            int(c[source_key])
            for c in contexts
            if c and c.get(source_key) is not None and int(c[source_key]) not in found
        ]
        found.extend(frontier)
    return found


def _users(querysets, creators) -> set[int]:
    users = {user_id for user_id in creators if user_id}
    for queryset in querysets:
        users.update(u for u in queryset.values_list("actor_user_id", flat=True) if u)
    return users


def _by_hr(queryset) -> bool:
    """At least one of these rows was written by a person holding HR authority at the time."""
    return any(
        actor_id and (context or {}).get(HR_PREPARER_KEY) is True
        for actor_id, context in queryset.values_list("actor_user_id", "context")
    )


def kpi_history(kpi_id):
    """Every recorded change of one KPI definition, oldest first."""
    return AuditLog.objects.filter(
        Q(action__in=[PREFIX + a for a in KPI_ACTIONS]) | Q(action=KPI_ACTIVATION_ACTION),
        entity_type="kpi",
        entity_id=str(kpi_id),
    ).order_by("id")


def kpi_prepared_by_hr(kpi_id) -> bool:
    """The LATEST recorded change of the definition was made with HR authority. A definition
    with no recorded change was never prepared."""
    latest = kpi_history(kpi_id).last()
    return bool(
        latest is not None
        and latest.actor_user_id
        and (latest.context or {}).get(HR_PREPARER_KEY) is True
    )


def _named(entity_type, actions, key: str, ids) -> set[int]:
    """Entity ids of audit rows that name one of `ids` under `key`."""
    return {
        int(value)
        for value in _rows(entity_type, actions)
        .filter(
            Q(**{f"new_value__{key}__in": ids})
            | Q(**{f"old_value__{key}__in": ids})
            | Q(**{f"context__{key}__in": ids})
        )
        .values_list("entity_id", flat=True)
    }


def scoring_rule_lineage(rule) -> list[int]:
    """This rule and the rules it was cloned from."""
    return _lineage("kpi_scoring_rule", "scoring_rule_cloned", "source_rule_id", rule.pk)


def band_scheme_lineage(scheme) -> list[int]:
    return _lineage("kpi_band_scheme", "band_scheme_cloned", "source_scheme_id", scheme.pk)


def for_scoring_rule(rule) -> Preparation:
    ids = scoring_rule_lineage(rule)
    history = _rows("kpi_scoring_rule", RULE_ACTIONS)
    users = _users(
        [history.filter(entity_id__in=[str(i) for i in ids])],
        ScoringRule.objects.filter(pk__in=ids).values_list("created_by_id", flat=True),
    )
    return Preparation(frozenset(users), _by_hr(history.filter(entity_id=str(rule.pk))))


def for_band_scheme(scheme) -> Preparation:
    ids = band_scheme_lineage(scheme)
    history = _rows("kpi_band_scheme", SCHEME_ACTIONS)
    users = _users(
        [history.filter(entity_id__in=[str(i) for i in ids])],
        BandScheme.objects.filter(pk__in=ids).values_list("created_by_id", flat=True),
    )
    return Preparation(frozenset(users), _by_hr(history.filter(entity_id=str(scheme.pk))))


def for_plan(version) -> Preparation:
    """The plan version, its lines, components and deduction rules, and the versions it was cloned
    from. Authors of the KPI definitions, scoring rules and band schemes it uses also count as
    preparers (they may not approve the plan), but their edits alone are not preparation of the
    plan. Every KPI definition on the plan must itself have been prepared by HR."""
    versions = _lineage("kpi_plan_version", "plan_cloned", "source_version_id", version.pk)
    lines = set(
        KPIWeight.objects.filter(weight_version_id__in=versions).values_list("pk", flat=True)
    ) | _named("kpi_plan_line", LINE_ACTIONS, "plan_version_id", versions)
    components = set(
        KPIComponent.objects.filter(plan_line_id__in=lines).values_list("pk", flat=True)
    ) | _named("kpi_component", COMPONENT_ACTIONS, "plan_line_id", list(lines))
    components |= _named("kpi_component", COMPONENT_ACTIONS, "plan_version_id", versions)
    deductions = set(
        DeductionRule.objects.filter(plan_version_id__in=versions).values_list("pk", flat=True)
    ) | _named("kpi_deduction_rule", DEDUCTION_ACTIONS, "plan_version_id", versions)
    histories = [
        _rows("kpi_plan_version", PLAN_ACTIONS).filter(entity_id__in=[str(i) for i in versions]),
        _rows("kpi_plan_line", LINE_ACTIONS).filter(entity_id__in=[str(i) for i in lines]),
        _rows("kpi_component", COMPONENT_ACTIONS).filter(
            entity_id__in=[str(i) for i in components]
        ),
        _rows("kpi_deduction_rule", DEDUCTION_ACTIONS).filter(
            entity_id__in=[str(i) for i in deductions]
        ),
    ]
    used = _users(
        histories,
        KPIWeightVersion.objects.filter(pk__in=versions).values_list("created_by_id", flat=True),
    )
    # preparation of THIS version (its own rows carry its id), not of an ancestor
    prepared = any(_by_hr(h.filter(context__plan_version_id=version.pk)) for h in histories)
    unprepared = []
    for kpi_id, code in (
        KPIWeight.objects.filter(weight_version_id=version.pk)
        .order_by("kpi__code")
        .values_list("kpi_id", "kpi__code")
    ):
        used |= _users([kpi_history(kpi_id)], ())
        if not kpi_prepared_by_hr(kpi_id):
            unprepared.append(code)
    for rule in ScoringRule.objects.filter(
        pk__in=KPIWeight.objects.filter(weight_version_id=version.pk).values("scoring_rule_id")
    ):
        used |= for_scoring_rule(rule).users
    current = KPIWeightVersion.objects.get(pk=version.pk)
    for scheme in BandScheme.objects.filter(
        pk__in=[i for i in (current.band_scheme_id, current.annual_band_scheme_id) if i]
    ):
        used |= for_band_scheme(scheme).users
    return Preparation(frozenset(used), prepared, tuple(unprepared))
