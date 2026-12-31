"""Package 0: versioned metric parameters, their schemas and the configuration digests.

A plan line may carry `metric_params` (JSON) next to its target, weight and scoring rule. The
parameters belong to the plan version, so they are editable only while it is DRAFT (the model
guard) and are fingerprinted when the version is activated:

- line digest  = SHA-256 of the canonical form of {metric_code, definition_version, params,
  target_value, target_basis};
- plan digest  = SHA-256 of the canonical form of the [kpi_code, line_digest] pairs sorted by
  KPI code (codes, not row ids, so a cloned version with identical content compares equal).

Canonical form: UTF-8 JSON, no whitespace, a LEADING `"schema"` tag, every other key sorted at
every level, no floats, decimals as normalised text.

Only lines WITH parameters contribute; a plan without any behaves exactly as before. This module
does not read a month, change a metric or know a policy number: values are configuration, and a
schema only says which parameters exist and what shape they have. The only database use is the
call-outcome vocabulary lookup (an import) and reading rows the caller already loaded.
"""

import copy
import hashlib
import json
from datetime import datetime
from decimal import Decimal

SCHEMA_TAG = "cfs.metric-params.v1"
PLAN_TAG = "cfs.plan-params.v1"
VERSION_KEY = "definition_version"


# --- canonical serialization ------------------------------------------------------------------


def _sorted(value, path="params"):
    """Validate and rebuild `value` with every object's keys sorted. Rejects anything whose
    canonical text would be ambiguous: floats, Decimals (give them as strings), non-text keys
    and non-JSON types."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        raise ValueError(f"{path}: floats are not allowed; use a whole number or text.")
    if isinstance(value, Decimal):
        raise ValueError(f"{path}: give decimals as text.")
    if isinstance(value, (list, tuple)):
        return [_sorted(item, f"{path}[{i}]") for i, item in enumerate(value)]
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError(f"{path}: keys must be text.")
        return {key: _sorted(value[key], f"{path}.{key}") for key in sorted(value)}
    raise ValueError(f"{path}: unsupported value type {type(value).__name__}.")


def canonical_json(tag: str, body: dict) -> str:
    """The canonical text of `body` with `tag` as the first key (the reviewed 'leading schema
    tag'). `body` must not use the key "schema"."""
    if "schema" in body:
        raise ValueError("The key 'schema' is reserved.")
    return json.dumps({"schema": tag, **_sorted(body)}, separators=(",", ":"), ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def decimal_text(value) -> str | None:
    """Plain decimal text independent of the column scale: 20, 20.0 and 20.0000 are all "20";
    0.50 is "0.5"; no exponent, and zero is always "0"."""
    if value is None:
        return None
    if isinstance(value, float):
        raise ValueError("A decimal must not be a float.")
    number = Decimal(value)
    if number == 0:
        return "0"
    return format(number.normalize(), "f")


def line_digest(*, metric_code, metric_params, target_value, target_basis) -> str:
    _, version, params = _structure(metric_params)
    return _sha256(
        canonical_json(
            SCHEMA_TAG,
            {
                "metric_code": metric_code,
                VERSION_KEY: version,
                "params": params,
                "target_value": decimal_text(target_value),
                "target_basis": target_basis,
            },
        )
    )


def plan_digest(manifest: dict) -> str:
    """`manifest` maps KPI code -> line digest. Empty manifest -> no digest (empty string)."""
    if not manifest:
        return ""
    return _sha256(
        canonical_json(
            PLAN_TAG,
            {
                "lines": [[code, manifest[code]] for code in sorted(manifest)],
            },
        )
    )


# --- structure of the raw value -----------------------------------------------------------------


def _structure(metric_params) -> tuple[list[str], int | None, dict]:
    """(problems, definition_version or None, parameters without the reserved version key).
    Never raises: a malformed value comes back as problems."""
    if metric_params in (None, {}):
        return [], None, {}
    if not isinstance(metric_params, dict):
        return ["metric_params must be an object."], None, {}
    problems = []
    version = metric_params.get(VERSION_KEY)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        problems.append(
            f"metric_params needs {VERSION_KEY} as a positive whole number "
            f"(found {str(version)[:40]!r})."
        )
        version = None
    params = {k: v for k, v in metric_params.items() if k != VERSION_KEY}
    try:
        _sorted(metric_params)
    except ValueError as exc:
        problems.append(str(exc))
    return problems, version, params


def clean_metric_params(value) -> dict:
    """Save-time check of the raw value (structure only: object, whole-number definition_version,
    no floats). The schema is applied with the line's metric component by
    `line_activation_problems` / `line_integrity_problems`. Raises ValueError."""
    if value in (None, ""):
        return {}
    problems, _, _ = _structure(value)
    if problems:
        raise ValueError(" ".join(problems))
    return dict(value)


# --- schemas ----------------------------------------------------------------------------------


class Schema:
    """What one (metric code, definition_version) accepts. `shape_problems` says whether the
    parameters are well formed (an incomplete draft is fine, a malformed one is not) and never
    raises; `activation_problems` runs only on well-formed parameters and may demand
    completeness."""

    metric_code = ""
    definition_version = 1

    def shape_problems(self, params: dict) -> list[str]:
        return []

    def activation_problems(self, params: dict, *, target_value) -> list[str]:
        return []


# R08 call-outcome rules. A rule is the recorded position for one outcome code; nothing here
# decides one and no mapping is pre-filled. An outcome stays PENDING_CONFIRMATION (or UNDECIDED)
# until a final status is recorded WITH a decision-register reference; the server then stamps who
# recorded it and when (authenticated actor, never typed text). That stamp is evidence of who
# recorded which reference, not proof that the business approved it: the register itself is not
# in the system, so a person still has to check the reference.
OUTCOME_STATUSES = ("COUNTS", "NOT_COUNTED", "PENDING_CONFIRMATION", "UNDECIDED")
OUTCOME_FINAL = ("COUNTS", "NOT_COUNTED")
PENDING = "PENDING_CONFIRMATION"
RECORDED_KEYS = ("recorded_by_user_id", "recorded_by", "recorded_at")
OUTCOME_ENTRY_KEYS = {"status", "decision_ref", "previous_status", *RECORDED_KEYS}
DECISION_REF_MAX = 200


def _outcome_codes() -> list[str]:
    from apps.leads.models import CallOutcome

    return [choice.value for choice in CallOutcome]


def _is_iso_datetime(text) -> bool:
    if not isinstance(text, str):
        return False
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return False
    return True


def _has_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


class RmR08Schema(Schema):
    metric_code = "RM_R08"
    definition_version = 1

    def shape_problems(self, params):
        problems = []
        extra = set(params) - {"outcome_rules"}
        if extra:
            problems.append(f"Unknown parameter(s): {sorted(extra)}.")
        rules = params.get("outcome_rules", {})
        if not isinstance(rules, dict):
            return problems + ["outcome_rules must be an object keyed by call-outcome code."]
        known = set(_outcome_codes())
        for code, entry in rules.items():
            where = f"outcome_rules.{code}"
            if code not in known:
                problems.append(f"outcome_rules: {code} is not a call-outcome code.")
                continue
            if not isinstance(entry, dict):
                problems.append(f"{where}: must be an object.")
                continue
            if set(entry) - OUTCOME_ENTRY_KEYS:
                problems.append(f"{where}: use only {sorted(OUTCOME_ENTRY_KEYS)}.")
            if entry.get("status") not in OUTCOME_STATUSES:
                problems.append(f"{where}: status must be one of {OUTCOME_STATUSES}.")
            ref = entry.get("decision_ref")
            if "decision_ref" in entry and not (
                _has_text(ref) and len(ref.strip()) <= DECISION_REF_MAX
            ):
                problems.append(
                    f"{where}: decision_ref must be text of at most {DECISION_REF_MAX} characters."
                )
            if "previous_status" in entry and entry["previous_status"] not in OUTCOME_FINAL:
                problems.append(f"{where}: previous_status must be one of {OUTCOME_FINAL}.")
            user_id = entry.get("recorded_by_user_id")
            if "recorded_by_user_id" in entry and (
                isinstance(user_id, bool) or not isinstance(user_id, int) or user_id < 1
            ):
                problems.append(f"{where}: recorded_by_user_id must be a positive whole number.")
            if "recorded_by" in entry and not _has_text(entry["recorded_by"]):
                problems.append(f"{where}: recorded_by must be text.")
            if "recorded_at" in entry and not _is_iso_datetime(entry["recorded_at"]):
                problems.append(f"{where}: recorded_at must be an ISO date and time.")
        return problems

    def activation_problems(self, params, *, target_value):
        problems = []
        if target_value is None or Decimal(target_value) <= 0:
            problems.append("The daily maximum (the line's target) must be set and above 0.")
        rules = params.get("outcome_rules", {})
        for code in _outcome_codes():  # a new or unlisted outcome code fails closed
            entry = rules.get(code)
            where = f"outcome_rules.{code}"
            if entry is None:
                problems.append(f"outcome_rules: no rule recorded for {code}.")
            elif entry["status"] not in OUTCOME_FINAL:
                problems.append(
                    f"{where}: still {entry['status']}; it stays blocked until the "
                    "business decision is recorded with its register reference."
                )
            elif not _has_text(entry.get("decision_ref")):
                problems.append(f"{where}: record the decision-register reference.")
            elif not all(key in entry for key in RECORDED_KEYS):
                problems.append(
                    f"{where}: the recording was not stamped by the system; save "
                    "the line again as the person recording the decision."
                )
        return problems


def _whole(value, low, high) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and low <= value <= high


class HrH05Schema(Schema):
    """HR_H05 (IAPs led by HR): the monthly IAP count and the minimum actual attendees an event
    needs to be eligible. The minimum is snapshotted on each event when its date is confirmed, so
    a later change affects only events confirmed afterwards."""

    metric_code = "HR_H05"
    definition_version = 1
    KEYS = ("monthly_target", "min_attendees")

    def shape_problems(self, params):
        problems = []
        extra = set(params) - set(self.KEYS)
        if extra:
            problems.append(f"Unknown parameter(s): {sorted(extra)}.")
        if "monthly_target" in params and not _whole(params["monthly_target"], 1, 31):
            problems.append("monthly_target must be a whole number from 1 to 31.")
        if "min_attendees" in params and not _whole(params["min_attendees"], 1, 10000):
            problems.append("min_attendees must be a whole number from 1 to 10000.")
        return problems

    def activation_problems(self, params, *, target_value):
        return [
            f"{key} is required for an H05 line that carries parameters."
            for key in self.KEYS
            if key not in params
        ]


SCHEMAS: dict[tuple[str, int], Schema] = {
    (schema.metric_code, schema.definition_version): schema
    for schema in (RmR08Schema(), HrH05Schema())
}


def schema_for(metric_code, definition_version):
    if isinstance(definition_version, bool) or not isinstance(definition_version, int):
        return None
    return SCHEMAS.get((metric_code, definition_version))


# --- recorded evidence (server side) -----------------------------------------------------------


def _keeps_stamp(old, entry) -> bool:
    """True when the stored entry already carries a stamp for exactly this status + reference."""
    return (
        isinstance(old, dict)
        and old.get("status") == entry["status"]
        and old.get("decision_ref") == entry["decision_ref"]
        and all(key in old for key in RECORDED_KEYS)
    )


def recording_needed(old_params, new_params) -> bool:
    """True when saving `new_params` over `old_params` would CREATE or REFRESH a recording stamp
    (a final status with a decision_ref that is new or changed). The same condition as
    `stamp_recorded_evidence`; callers use it to demand the recording authority first.
    Anything in the caller's recorded_* keys is ignored, as there."""
    if not isinstance(new_params, dict) or not isinstance(new_params.get("outcome_rules"), dict):
        return False
    old_rules = old_params.get("outcome_rules") if isinstance(old_params, dict) else None
    old_rules = old_rules if isinstance(old_rules, dict) else {}
    for code, entry in new_params["outcome_rules"].items():
        if (
            isinstance(entry, dict)
            and entry.get("status") in OUTCOME_FINAL
            and _has_text(entry.get("decision_ref"))
            and not _keeps_stamp(old_rules.get(code), entry)
        ):
            return True
    return False


def stamp_recorded_evidence(old_params, new_params, *, actor, now) -> dict:
    """Return `new_params` with the recording evidence of each outcome rule set by the SERVER.
    Anything a caller sent in the recorded_* keys is discarded. An entry whose status and
    decision_ref are unchanged keeps the stamp it already had; a final status with a
    decision_ref that is new or changed is stamped with the authenticated `actor` and `now`.
    Pending / undecided entries carry no stamp. Does not decide, approve or validate a mapping."""
    result = copy.deepcopy(new_params) if isinstance(new_params, dict) else new_params
    if not isinstance(result, dict) or not isinstance(result.get("outcome_rules"), dict):
        return result
    old_rules = old_params.get("outcome_rules") if isinstance(old_params, dict) else None
    old_rules = old_rules if isinstance(old_rules, dict) else {}
    name = (getattr(actor, "get_full_name", lambda: "")() or str(actor)).strip()
    for code, entry in result["outcome_rules"].items():
        if not isinstance(entry, dict):
            continue
        for key in RECORDED_KEYS:
            entry.pop(key, None)
        if entry.get("status") not in OUTCOME_FINAL or not _has_text(entry.get("decision_ref")):
            continue
        old = old_rules.get(code)
        if _keeps_stamp(old, entry):
            entry.update({key: old[key] for key in RECORDED_KEYS})
        else:
            entry.update(
                {
                    "recorded_by_user_id": actor.pk,
                    "recorded_by": name,
                    "recorded_at": now.isoformat(),
                }
            )
    return result


def recorder_ids(params_list) -> set[int]:
    """The user ids stamped as recorders in any outcome rule of the given metric_params values
    (one per plan line). Malformed values and entries are skipped, never raised on."""
    ids = set()
    for params in params_list:
        rules = params.get("outcome_rules") if isinstance(params, dict) else None
        if not isinstance(rules, dict):
            continue
        for entry in rules.values():
            user_id = entry.get("recorded_by_user_id") if isinstance(entry, dict) else None
            if isinstance(user_id, int) and not isinstance(user_id, bool):
                ids.add(user_id)
    return ids


def carry_for_clone(params) -> dict:
    """The parameters of a CLONED draft version: values are kept, but no recording evidence is
    inherited. Every final outcome rule goes back to PENDING_CONFIRMATION (its previous status
    remembered in previous_status, its decision_ref kept for reference), so the new version
    needs a fresh, stamped recording before it can be activated."""
    result = copy.deepcopy(params) if isinstance(params, dict) else params
    if not isinstance(result, dict) or not isinstance(result.get("outcome_rules"), dict):
        return result
    for entry in result["outcome_rules"].values():
        if not isinstance(entry, dict):
            continue
        for key in RECORDED_KEYS:
            entry.pop(key, None)
        if entry.get("status") in OUTCOME_FINAL:
            entry["previous_status"] = entry["status"]
            entry["status"] = PENDING
    return result


# --- validation of a loaded line ---------------------------------------------------------------


def metric_component(components, metric_params=None):
    """Resolve the METRIC component that owns these parameters, or None if ambiguous.

    Most parameterised lines still have exactly one METRIC component. A combined HR KPI line may
    have several; its H05 parameters belong specifically to its unique HR_H05 component. R08
    outcome rules similarly identify their RM_R08 component. We never guess when the matching
    metric is absent or duplicated.
    """
    from .models import ComponentSource

    metrics = [c for c in components if c.source_type == ComponentSource.METRIC]
    if len(metrics) == 1:
        return metrics[0]
    if not isinstance(metric_params, dict):
        return None

    params = set(metric_params) - {VERSION_KEY}
    if "outcome_rules" in params:
        metric_code = "RM_R08"
    elif any(c.metric_code == "HR_H05" for c in metrics):
        # H05 settings may be incomplete while the line is being edited (including a draft that
        # currently contains only definition_version). Resolve them to H05 so the schema can
        # report the missing required fields instead of rejecting the other metrics on the line.
        metric_code = "HR_H05"
    else:
        metric_code = None

    matches = [c for c in metrics if c.metric_code == metric_code]
    return matches[0] if len(matches) == 1 else None


def _line_problems(line, components, *, complete: bool) -> list[str]:
    if not line.metric_params:
        return []
    problems, version, params = _structure(line.metric_params)
    if problems:
        return problems
    component = metric_component(components, line.metric_params)
    if component is None:
        return ["Parameters need exactly one system-metric component on the line."]
    schema = schema_for(component.metric_code, version)
    if schema is None:
        return [f"No parameter schema for {component.metric_code} {VERSION_KEY} {version}."]
    problems = schema.shape_problems(params)
    if problems or not complete:
        return problems  # shape first: completeness is only judged on well-formed parameters
    return schema.activation_problems(params, target_value=line.target_value)


def line_activation_problems(line, components) -> list[str]:
    """Activation check of one line that carries parameters (empty parameters: nothing)."""
    return _line_problems(line, components, complete=True)


def line_integrity_problems(line, components) -> list[str]:
    """Schema existence and parameter shape of a stored line (no completeness demand)."""
    return _line_problems(line, components, complete=False)


# --- digests of a loaded version ---------------------------------------------------------------


def compute_digests(lines) -> tuple[dict, dict, str]:
    """For loaded lines (with kpi and components prefetched or queryable):
    ({line.pk: line_digest}, manifest {kpi_code: line_digest}, plan_digest).
    Lines without parameters are skipped. Raises ValueError for a line that cannot be digested
    (callers check line_activation_problems first)."""
    per_line, manifest = {}, {}
    for line in lines:
        if not line.metric_params:
            continue
        component = metric_component(line.components.all(), line.metric_params)
        if component is None:
            raise ValueError(f"{line.kpi.code}: parameters need one system-metric component.")
        digest = line_digest(
            metric_code=component.metric_code,
            metric_params=line.metric_params,
            target_value=line.target_value,
            target_basis=line.target_basis,
        )
        per_line[line.pk] = digest
        manifest[line.kpi.code] = digest
    return per_line, manifest, plan_digest(manifest)
