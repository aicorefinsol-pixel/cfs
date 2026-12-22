/** KRA Configuration -> KPI -> Add component -> Task as Responsibility (Dec 2026): the Responsibility list
 * is narrowed by the plan's department and by owner, never lists another department's responsibilities,
 * never asks for deleted ones, and an existing saved component keeps its responsibility. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KpiCfgLine, KpiCfgPlanDetail } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const OPS = { id: 1, code: "OPS", name: "Operations" };
const HR = { id: 2, code: "HR", name: "Human Resources" };
const owner = (id: number, full_name: string) => ({ employee: { id, full_name }, from: "2026-01-01" });
// What the "server" holds. Deleted rows are never returned by default (unless include_deleted is sent).
const DATA = [
  { id: 7, code: "FEED_UPLOAD", name: "Feed Upload", is_active: true, deleted: false, department: OPS, current_owner: owner(10, "Asha Ops") },
  { id: 8, code: "RECONCILE", name: "Reconcile Payments", is_active: true, deleted: false, department: OPS, current_owner: owner(11, "Bhavin Ops") },
  { id: 9, code: "OLD_REPORT", name: "Old Report", is_active: false, deleted: true, department: OPS, current_owner: owner(10, "Asha Ops") },
  { id: 20, code: "PAYROLL_CHECK", name: "Payroll Check", is_active: true, deleted: false, department: HR, current_owner: owner(30, "Hema HR") },
];
const LINE: KpiCfgLine = {
  id: 11, plan_version: 5, kpi: { id: 1, code: "ACCURACY", name: "Accuracy" }, name: "Accuracy", display_name: "", weight: "3.00",
  scoring_rule: { id: 2, code: "KRA_BENCHMARK", version: 1, name: "KRA benchmark", status: "ACTIVE" }, position: 1,
  components: [{ id: 31, plan_line: 11, position: 1, source_type: "RESPONSIBILITY_TASKS",
    responsibility: { id: 9, code: "OLD_REPORT", name: "Old Report" }, label: "", contribution_share: "1.000000",
    task_scope: "SCHEDULED", manual_match: "", verification_policy: "NOT_REQUIRED" }],
};
const PLAN = (departments: { id: number; code: string; name: string }[]): KpiCfgPlanDetail => ({
  id: 5, configuration: "OPERATIONS_KRA", version: 1, name: "Operations KRA", calculation_model: "KRA_POINTS", status: "DRAFT",
  effective_from: "2026-11-01", effective_to: null, band_scheme: null, credit_on_time: "1.00", credit_late: "0.25", credit_overdue: "0.00",
  deduction_stacking_method: "", created_at: "", activated_at: null, retired_at: null, retire_reason: "", lines: [LINE], deduction_rules: [],
  plan_context: { departments, roles: ["Employee"], employees: [] },
} as KpiCfgPlanDetail);

function serve(departments: { id: number; code: string; name: string }[]) {
  const requests: URLSearchParams[] = [];
  server.use(signedInAs("HR"),
    http.get("*/api/v1/performance/plans/:id/readiness/", () => HttpResponse.json({ plan_id: 5, status: "DRAFT", calculation_model: "KRA_POINTS", ready: false, checked_on: "2026-12-01", problems: [] })),
    http.get("*/api/v1/performance/plans/:id/", () => HttpResponse.json(PLAN(departments))),
    http.get("*/api/v1/performance/kpis/", () => HttpResponse.json([])),
    http.get("*/api/v1/performance/scoring-rules/", () => HttpResponse.json([])),
    http.get("*/api/v1/performance/band-schemes/", () => HttpResponse.json([])),
    http.get("*/api/v1/departments/", () => HttpResponse.json([OPS, HR])),
    http.get("*/api/v1/responsibilities/", ({ request }) => {
      const q = new URL(request.url).searchParams; requests.push(q);
      const rows = DATA.filter((r) => (q.get("include_deleted") === "true" || !r.deleted)
        && (!q.get("department") || String(r.department.id) === q.get("department"))
        && (!q.get("owner") || String(r.current_owner.employee.id) === q.get("owner"))
        && (q.get("is_active") !== "true" || r.is_active));
      return HttpResponse.json(rows);
    }));
  return requests;
}
async function openAdd() {
  await userEvent.click(await screen.findByRole("button", { name: "Add component to Accuracy" }));
  return within(await screen.findByRole("dialog"));
}
const optionNames = () => screen.getAllByRole("option").map((o) => o.textContent ?? "");

describe("KRA component: Task as Responsibility dropdown", () => {
  it("filters by the plan's department and excludes other departments' responsibilities", async () => {
    const requests = serve([OPS]);
    renderApp("/performance/config/plans/5");
    const dialog = await openAdd();
    await waitFor(() => expect(dialog.getByRole("combobox", { name: "Department" })).toHaveTextContent("Operations"));
    await userEvent.click(dialog.getByRole("combobox", { name: "Responsibility" }));
    const names = optionNames();
    expect(names.some((n) => n.includes("Feed Upload"))).toBe(true);
    expect(names.some((n) => n.includes("Reconcile Payments"))).toBe(true);
    expect(names.some((n) => n.includes("Payroll Check"))).toBe(false); // another department
    expect(requests.every((q) => q.get("department") === "1")).toBe(true);
  });

  it("never lists company-wide responsibilities: with no department chosen nothing is requested", async () => {
    const requests = serve([]); // a plan that does not name one department
    renderApp("/performance/config/plans/5");
    const dialog = await openAdd();
    expect(dialog.getByText("Choose a department first.")).toBeInTheDocument();
    expect(requests).toHaveLength(0);
    await userEvent.click(dialog.getByRole("combobox", { name: "Department" }));
    await userEvent.click(await screen.findByRole("option", { name: "Human Resources" }));
    await userEvent.click(dialog.getByRole("combobox", { name: "Responsibility" }));
    expect(optionNames().some((n) => n.includes("Payroll Check"))).toBe(true);
    expect(optionNames().some((n) => n.includes("Feed Upload"))).toBe(false);
  });

  it("narrows by owner and sends the owner to the server", async () => {
    const requests = serve([OPS]);
    renderApp("/performance/config/plans/5");
    const dialog = await openAdd();
    await waitFor(() => expect(requests.length).toBeGreaterThan(0));
    await userEvent.click(dialog.getByRole("combobox", { name: "Owner" }));
    await userEvent.click(await screen.findByRole("option", { name: "Bhavin Ops" }));
    await waitFor(() => expect(requests.some((q) => q.get("owner") === "11")).toBe(true));
    await userEvent.click(dialog.getByRole("combobox", { name: "Responsibility" }));
    const names = optionNames();
    expect(names.some((n) => n.includes("Reconcile Payments"))).toBe(true);
    expect(names.some((n) => n.includes("Feed Upload"))).toBe(false);
  });

  it("cannot select a deleted responsibility: the list is requested without deleted ones", async () => {
    const requests = serve([OPS]);
    renderApp("/performance/config/plans/5");
    const dialog = await openAdd();
    await waitFor(() => expect(requests.length).toBeGreaterThan(0));
    await userEvent.click(dialog.getByRole("combobox", { name: "Responsibility" }));
    expect(optionNames().some((n) => n.includes("Old Report"))).toBe(false);
    expect(requests.some((q) => q.has("include_deleted"))).toBe(false);
    expect(requests.every((q) => q.get("is_active") === "true")).toBe(true);
  });

  it("keeps the saved responsibility of an existing component, even one that was later deleted", async () => {
    serve([OPS]);
    renderApp("/performance/config/plans/5");
    await userEvent.click(await screen.findByRole("button", { name: /Edit component/ }));
    const dialog = within(await screen.findByRole("dialog", { name: "Edit component" }));
    expect(await dialog.findByRole("combobox", { name: "Responsibility" })).toHaveTextContent("Old Report");
  });
});
