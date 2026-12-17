import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";

import { PlanLineDialog } from "./PlanLineDialog";
import { renderWithProviders } from "../../test/utils";
import type { KpiCfgLine, KpiCfgPlanDetail } from "../../api/types";

const PLAN = { id: 4, status: "DRAFT", lines: [] } as unknown as KpiCfgPlanDetail;
const LINE = {
  id: 11, plan_version: 4, kpi: { id: 1, code: "HR_H05", name: "IAPs led by HR" }, name: "IAPs led by HR", display_name: "", weight: "2.250",
  scoring_rule: null, position: 0, components: [], target_value: "4", target_basis: "PER_MONTH",
  iap_params: { min_attendees: 25, monthly_target: 4, definition_version: 1 },
} as unknown as KpiCfgLine;

describe("KRA Config: H05 line parameters", () => {
  it("shows Minimum attendees per IAP on the H05 line only", async () => {
    renderWithProviders(<PlanLineDialog open plan={PLAN} line={LINE} onClose={() => {}} />);
    expect(await screen.findByLabelText("Minimum attendees per IAP")).toHaveValue("25");
    expect(screen.getByLabelText("IAPs per month (H05 count)")).toHaveValue("4");
  });

  it("does not show them on another KPI line", async () => {
    const other = { ...LINE, kpi: { id: 2, code: "HR_H06", name: "x" }, iap_params: null } as unknown as KpiCfgLine;
    renderWithProviders(<PlanLineDialog open plan={PLAN} line={other} onClose={() => {}} />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument());
    expect(screen.queryByLabelText("Minimum attendees per IAP")).not.toBeInTheDocument();
    await userEvent.tab();
  });
});

describe("KRA Config: saving the H05 minimum", () => {
  it("sends only the changed minimum to the draft line", async () => {
    let sent: Record<string, unknown> | null = null;
    server.use(
      http.patch("*/api/v1/performance/plan-lines/11/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...LINE });
      }),
    );
    renderWithProviders(<PlanLineDialog open plan={PLAN} line={LINE} onClose={() => {}} />);
    const field = await screen.findByLabelText("Minimum attendees per IAP");
    await userEvent.clear(field);
    await userEvent.type(field, "30");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent).not.toBeNull());
    expect(sent).toMatchObject({ iap_min_attendees: 30 });
    expect(sent).not.toHaveProperty("iap_monthly_target");
  });
});
