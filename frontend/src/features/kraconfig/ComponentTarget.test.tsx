/** KRA plan editor (P6): the Insurance child components carry their own target, direction and benchmark,
 * all editable in a DRAFT plan through the existing component dialog. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KpiCfgLine, KpiCfgPlanDetail } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const RULE = { id: 8, code: "INS_BENCHMARK", version: 1, name: "Insurance benchmark", status: "DRAFT" as const };
const child = {
  id: 51, plan_line: 21, position: 1, source_type: "METRIC", responsibility: null, label: "I01 Renewals on time",
  contribution_share: "2.100000", task_scope: "", manual_match: "", verification_policy: "", metric_code: "INS_I01",
  target_value: "95.0000", direction: "", scoring_rule: RULE,
};
const LINE: KpiCfgLine = {
  id: 21, plan_version: 3, kpi: { id: 1, code: "INS_RENEWALS", name: "Renewals" }, name: "Renewals", display_name: "",
  weight: "3.00", scoring_rule: RULE, position: 1, components: [child], target_value: "100.0000",
  target_basis: "PER_MONTH", target_is_placeholder: true, target_note: "Placeholder until confirmed: I01",
};
const PLAN: KpiCfgPlanDetail = {
  id: 3, configuration: "INS_KRA", version: 2, name: "Insurance KRA (Role Guide I01-I18)", calculation_model: "KRA_POINTS",
  status: "DRAFT", effective_from: "2026-12-01", effective_to: null, band_scheme: null, credit_on_time: "1.00",
  credit_late: "0.25", credit_overdue: "0.00", deduction_stacking_method: "", created_at: "", activated_at: null,
  retired_at: null, retire_reason: "", lines: [LINE], deduction_rules: [],
};

describe("KRA plan editor: component target and benchmark", () => {
  it("shows the current target, direction and benchmark, and sends only what changed", async () => {
    const patches: unknown[] = [];
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/performance/plans/:id/readiness/", () => HttpResponse.json({
        plan_id: 3, status: "DRAFT", calculation_model: "KRA_POINTS", ready: false, checked_on: "2026-12-05",
        problems: ["Renewals: the target 100.0000 is a placeholder awaiting approval."] })),
      http.get("*/api/v1/performance/plans/:id/", () => HttpResponse.json(PLAN)),
      http.get("*/api/v1/performance/metric-catalogue/", () => HttpResponse.json([
        { code: "INS_I01", unit: "PERCENT", label: "I01 Renewals on time", description: "", period: "MONTH" }])),
      http.get("*/api/v1/performance/kpis/", () => HttpResponse.json([])),
      http.get("*/api/v1/performance/scoring-rules/", () => HttpResponse.json([{ ...RULE, effective_from: "2026-12-01", effective_to: null,
        below_min_score_pct: "0", steps: [], activated_at: null, retired_at: null, retire_reason: "" }])),
      http.get("*/api/v1/performance/band-schemes/", () => HttpResponse.json([])),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([])),
      http.patch("*/api/v1/performance/components/:id/", async ({ request }) => { patches.push(await request.json()); return HttpResponse.json({}); }),
    );
    renderApp("/performance/config/plans/3");
    await userEvent.click(await screen.findByRole("button", { name: "Edit component I01 Renewals on time" }));
    const dlg = await screen.findByRole("dialog", { name: "Edit component" });
    const target = within(dlg).getByLabelText("Component target") as HTMLInputElement;
    expect(target.value).toBe("95.0000");
    expect(within(dlg).getByRole("button", { name: "Save" })).toBeDisabled();  // nothing changed yet
    await userEvent.clear(target);
    await userEvent.type(target, "96");
    await userEvent.click(within(dlg).getByRole("combobox", { name: "Direction" }));
    await userEvent.click(await screen.findByRole("option", { name: "Lower is better" }));
    await userEvent.click(within(dlg).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches).toEqual([{ target_value: "96", direction: "LOWER" }]));
  });
});
