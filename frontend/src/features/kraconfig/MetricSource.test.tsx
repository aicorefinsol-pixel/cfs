/** KRA plan editor: system-metric components (24 Oct 2026). The seeded RM plan's components are
 * METRIC components with an explicit metric code; the editor must show and keep them, offer the
 * implemented metrics from the backend catalogue only, and keep the task / manual sources. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KpiCfgLine, KpiCfgMetric, KpiCfgPlanDetail } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const CATALOGUE: KpiCfgMetric[] = [
  { code: "RM_R01", unit: "INR", label: "R01 SIP booked (new monthly SIP instalments, verified)", description: "Sum of the RM's VERIFIED SIP transactions (monthly instalment) dated in the period.", period: "MONTH", day_measurable: true, day_note: "" },
  { code: "RM_R02", unit: "INR", label: "R02 Lumpsum booked (MF / PMS / AIF credited, verified)", description: "Sum of the RM's VERIFIED lumpsum transactions.", period: "MONTH", day_measurable: true, day_note: "" },
  { code: "RM_R10", unit: "PERCENT", label: "R10 Lead response within 2 working hours of assignment", description: "Assignments made to this RM in the month.", period: "MONTH", day_measurable: false, day_note: "Response windows can cross days; cases stay pending until judged." },
];
const metricComponent = (metric_code: string) => ({
  id: 51, plan_line: 21, position: 1, source_type: "METRIC", responsibility: null, label: "System metric RM_R01",
  contribution_share: "1.000000", task_scope: "", manual_match: "", verification_policy: "", metric_code,
});
const LINE = (component = metricComponent("RM_R01")): KpiCfgLine => ({
  id: 21, plan_version: 3, kpi: { id: 1, code: "RM_R01", name: "SIP booked" }, name: "SIP booked", display_name: "",
  weight: "1.00", scoring_rule: { id: 4, code: "RM_BENCHMARK", version: 1, name: "RM benchmark", status: "DRAFT" }, position: 1,
  components: [component], target_value: "200000.0000", target_basis: "PER_MONTH", target_is_placeholder: false, target_note: "",
});
const PLAN = (line: KpiCfgLine = LINE()): KpiCfgPlanDetail => ({
  id: 3, configuration: "RM_KRA", version: 1, name: "Relationship Manager KRA", calculation_model: "KRA_POINTS",
  status: "DRAFT", effective_from: "2026-12-01", effective_to: null, band_scheme: null,
  credit_on_time: "1.00", credit_late: "0.25", credit_overdue: "0.00", deduction_stacking_method: "",
  created_at: "2026-10-18T10:00:00+05:30", activated_at: null, retired_at: null, retire_reason: "",
  lines: [line], deduction_rules: [],
});

interface Seen { method: string; path: string; body: unknown }

function serve(plan: KpiCfgPlanDetail) {
  const seen: Seen[] = [];
  const record = async (request: Request) => {
    const text = await request.text();
    seen.push({ method: request.method, path: new URL(request.url).pathname, body: text ? JSON.parse(text) : null });
  };
  server.use(
    signedInAs("HR"),
    http.get("*/api/v1/performance/plans/:id/readiness/", () => HttpResponse.json({
      plan_id: 3, status: "DRAFT", calculation_model: "KRA_POINTS", ready: false, checked_on: "2026-10-24",
      problems: ["R08 Outbound calls made (per working day): the target 20.0000 is a placeholder awaiting approval (policy figure marked for confirmation). Confirm or replace it first."],
    })),
    http.get("*/api/v1/performance/plans/:id/", () => HttpResponse.json(plan)),
    http.get("*/api/v1/performance/metric-catalogue/", () => HttpResponse.json(CATALOGUE)),
    http.get("*/api/v1/performance/kpis/", () => HttpResponse.json([])),
    http.get("*/api/v1/performance/scoring-rules/", () => HttpResponse.json([])),
    http.get("*/api/v1/performance/band-schemes/", () => HttpResponse.json([])),
    http.get("*/api/v1/responsibilities/", () => HttpResponse.json([
      { id: 7, code: "FEED_UPLOAD", name: "Feed Upload", is_active: true, department: { id: 1, code: "OPS", name: "Operations" } },
    ])),
    http.post("*/api/v1/performance/*", async ({ request }) => { await record(request); return HttpResponse.json({ id: 99 }, { status: 201 }); }),
    http.patch("*/api/v1/performance/*", async ({ request }) => { await record(request); return HttpResponse.json({}); }),
  );
  return seen;
}

async function openEdit(name = "System metric RM_R01") {
  await userEvent.click(await screen.findByRole("button", { name: `Edit component ${name}` }));
  return screen.findByRole("dialog", { name: "Edit component" });
}

describe("KRA plan editor: system-metric components", () => {
  it("lists a metric component with its source and metric code", async () => {
    serve(PLAN());
    renderApp("/performance/config/plans/3");
    const table = await screen.findByRole("table", { name: "Components of SIP booked" });
    expect(within(table).getByText("System metric (measured from records)")).toBeInTheDocument();
    expect(within(table).getByText("Metric RM_R01")).toBeInTheDocument();
  });

  it("opens an existing metric component with its source and metric selected, and no task fields", async () => {
    serve(PLAN());
    renderApp("/performance/config/plans/3");
    const dialog = await openEdit();
    expect(within(dialog).getByRole("combobox", { name: "Source" })).toHaveTextContent("System metric (measured from records)");
    expect(await within(dialog).findByRole("combobox", { name: "System metric" })).toHaveTextContent("RM_R01 — R01 SIP booked");
    const about = within(dialog).getByRole("note", { name: "About this metric" });
    expect(about).toHaveTextContent("Unit: ₹ amount · Measured per month · also shown per day");
    expect(about).toHaveTextContent("VERIFIED SIP transactions");
    for (const name of ["Responsibility", "Task scope", "Verification policy"]) {
      expect(within(dialog).queryByRole("combobox", { name })).toBeNull();
    }
    expect(within(dialog).queryByText("Required before activation.")).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled(); // nothing changed
  });

  it("sends only what changed and keeps the metric", async () => {
    const seen = serve(PLAN());
    renderApp("/performance/config/plans/3");
    const dialog = await openEdit();
    const share = within(dialog).getByLabelText("Contribution share");
    await userEvent.clear(share);
    await userEvent.type(share, "2");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(seen).toEqual([{ method: "PATCH", path: "/api/v1/performance/components/51/", body: { contribution_share: "2" } }]));
  });

  it("changes the metric to another implemented one", async () => {
    const seen = serve(PLAN());
    renderApp("/performance/config/plans/3");
    const dialog = await openEdit();
    await userEvent.click(await within(dialog).findByRole("combobox", { name: "System metric" }));
    const listbox = await screen.findByRole("listbox");
    expect(within(listbox).getAllByRole("option").map((o) => o.textContent)).toEqual(CATALOGUE.map((m) => `${m.code} — ${m.label}`));
    await userEvent.click(within(listbox).getByRole("option", { name: /RM_R10/ }));
    expect(within(dialog).getByRole("note", { name: "About this metric" })).toHaveTextContent("month to date only");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(seen).toEqual([{ method: "PATCH", path: "/api/v1/performance/components/51/", body: { metric_code: "RM_R10" } }]));
  });

  it("flags a stored metric that is not implemented and will not save it", async () => {
    serve(PLAN(LINE(metricComponent("RM_R99"))));
    renderApp("/performance/config/plans/3");
    const dialog = await openEdit();
    expect(await within(dialog).findByText("RM_R99 is not an implemented system metric. Choose one from the list.")).toBeInTheDocument();
    const share = within(dialog).getByLabelText("Contribution share");
    await userEvent.clear(share);
    await userEvent.type(share, "2");
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("adds a metric component only after a metric is chosen", async () => {
    const seen = serve(PLAN());
    renderApp("/performance/config/plans/3");
    await userEvent.click(await screen.findByRole("button", { name: "Add component to SIP booked" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("combobox", { name: "Source" }));
    await userEvent.click(await screen.findByRole("option", { name: "System metric (measured from records)" }));
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    await userEvent.click(await within(dialog).findByRole("combobox", { name: "System metric" }));
    await userEvent.click(await screen.findByRole("option", { name: /RM_R02/ }));
    await userEvent.click(save);
    await waitFor(() => expect(seen).toEqual([{
      method: "POST", path: "/api/v1/performance/plan-lines/21/components/",
      body: { source_type: "METRIC", responsibility: null, label: "", contribution_share: "1", task_scope: "", manual_match: "", verification_policy: "", metric_code: "RM_R02" },
    }]));
  });

  it("switching a metric component to a manual entry clears its metric", async () => {
    const seen = serve(PLAN());
    renderApp("/performance/config/plans/3");
    const dialog = await openEdit();
    await userEvent.click(within(dialog).getByRole("combobox", { name: "Source" }));
    await userEvent.click(await screen.findByRole("option", { name: "Manual entry (scored by HR)" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(seen).toEqual([{
      method: "PATCH", path: "/api/v1/performance/components/51/", body: { source_type: "MANUAL_ENTRY", metric_code: "" },
    }]));
  });

  it("an MIS actual needs its name; task components keep their fields", async () => {
    serve(PLAN());
    renderApp("/performance/config/plans/3");
    await userEvent.click(await screen.findByRole("button", { name: "Add component to SIP booked" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("combobox", { name: "Source" }));
    await userEvent.click(await screen.findByRole("option", { name: "Actual entered by MIS (with evidence)" }));
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
    expect(within(dialog).getByLabelText("Name of the actual MIS enters")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("combobox", { name: "Source" }));
    await userEvent.click(await screen.findByRole("option", { name: "Tasks of a responsibility" }));
    expect(within(dialog).getByRole("combobox", { name: "Responsibility" })).toBeInTheDocument();
    expect(within(dialog).getByRole("combobox", { name: "Task scope" })).toBeInTheDocument();
    expect(within(dialog).queryByRole("combobox", { name: "System metric" })).toBeNull();
  });
});
