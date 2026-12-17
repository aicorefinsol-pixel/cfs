"""Package 0, READ-ONLY: completeness and integrity of the versioned metric parameters.

For every KRA plan version it reports
- DRAFT: what is still missing before the parameters could be activated (the activation checks,
  unchanged), and any digest that should not exist yet;
- ACTIVE / RETIRED: whether every parametrised line still has a registered schema and well-formed
  parameters, and whether the stored line digests, manifest and plan digest still equal a fresh
  computation from the stored parameters, target and metric. A mismatch means the configuration
  changed after activation by a path that bypassed the model guard (QuerySet.update, raw SQL).

It writes nothing: no save, no update, no audit row, no lock. A plan activated before Package 0
(no parameters, empty digests) is consistent by definition.
"""

from . import metric_params
from .models import CalculationModel, KPIWeightVersion, WeightVersionStatus


def _version_report(version) -> dict:
    lines = list(
        version.weights.select_related("kpi")
        .prefetch_related("components")
        .order_by("position", "id")
    )
    problems = []
    if version.status == WeightVersionStatus.DRAFT:
        if version.params_digest or version.params_manifest:
            problems.append("A draft version carries a plan digest.")
        for line in lines:
            if line.params_digest:
                problems.append(f"{line.kpi.code}: a draft line carries a line digest.")
            problems.extend(
                f"{line.kpi.code}: {p}"
                for p in metric_params.line_activation_problems(line, line.components.all())
            )
        return {
            "version_id": version.pk,
            "configuration": version.configuration,
            "version": version.version,
            "status": version.status,
            "kind": "completeness",
            "ok": not problems,
            "problems": problems,
        }

    manifest = {}
    for line in lines:
        code = line.kpi.code
        # Schema existence and parameter shape (no completeness demand after activation).
        problems.extend(
            f"{code}: {p}"
            for p in metric_params.line_integrity_problems(line, line.components.all())
        )
        try:
            per_line, line_manifest, _ = metric_params.compute_digests([line])
        except ValueError as exc:
            problems.append(f"{code}: the digest cannot be recomputed ({exc})")
            continue
        manifest.update(line_manifest)
        if line.params_digest != per_line.get(line.pk, ""):
            problems.append(
                f"{code}: stored line digest does not match the "
                "parameters, target and metric now stored."
            )
    digest = metric_params.plan_digest(manifest)
    if (version.params_manifest or {}) != manifest:
        problems.append("The stored manifest does not match the lines.")
    if version.params_digest != digest:
        problems.append("The stored plan digest does not match the lines.")
    return {
        "version_id": version.pk,
        "configuration": version.configuration,
        "version": version.version,
        "status": version.status,
        "kind": "integrity",
        "ok": not problems,
        "problems": problems,
    }


def report(configuration: str | None = None) -> list[dict]:
    versions = KPIWeightVersion.objects.filter(calculation_model=CalculationModel.KRA_POINTS)
    if configuration:
        versions = versions.filter(configuration=configuration)
    return [_version_report(v) for v in versions.order_by("configuration", "version")]
