/** Round 2 (18-19 Oct) frontend coverage: MIS actual pickers (P-03), Review Log and
 * acknowledgement (P-21), Admin option lists (C-08 / R-06) and the DRAFT incentive figure editor
 * (I-05). Every mock answers like the real endpoint (shape, status codes, refusals). */
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ActivityKind, ClientChoice, EligibleActualComponents, IncentivePlan, ProductCategory } from "../api/types";
import { makeMe, server, signedInAs, signedInWithPerms } from "../test/server";
import { renderApp, renderWithProviders } from "../test/utils";
import { AcknowledgeMonth, ReviewLogPanel } from "./performance/ReviewLogPanel";

const COMPONENTS: EligibleActualComponents = {
  employee: 5, year: 2026, month: 12, plan: "RM_KRA v1", month_finalized: false,
  components: [{ component: 31, label: "MIS audit of client records", kpi_code: "RM_R16", kpi_name: "R16 Client data completeness",
    line: "R16 Client data completeness", unit: "PERCENT", target_value: "95.0000", target_basis: "PER_MONTH",
    current_value: "96.0000", current_evidence_ref: "Audit sheet v1", current_entered_at: "2027-01-02T09:00:00Z" }],
};

async function choose(label: RegExp, option: RegExp) {
  await userEvent.click(screen.getByRole("combobox", { name: label }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}

describe("KPI actuals pickers (MIS, P-03)", () => {
  it("picks month, employee and component, and asks for a note on a correction", async () => {
    let posted: Record<string, unknown> | null = null;
    server.use(signedInAs("MIS Executive"),
      http.get("*/api/v1/performance/actuals/", () => HttpResponse.json([])),
      http.get("*/api/v1/performance/actuals/eligible-employees/", ({ request }) => {
        const q = new URL(request.url).searchParams;
        expect([q.get("year"), q.get("month")]).toEqual(["2026", "12"]);
        return HttpResponse.json([{ id: 5, full_name: "Ravi RM", department: "RM", department_name: "Relationship", plan: "RM_KRA v1" }]);
      }),
      http.get("*/api/v1/performance/actuals/eligible-components/", () => HttpResponse.json(COMPONENTS)),
      http.post("*/api/v1/performance/actuals/", async ({ request }) => {
        posted = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 9 }, { status: 201 });
      }));
    renderApp("/performance/actuals");
    fireEvent.change(await screen.findByLabelText("Month"), { target: { value: "2026-12" } });
    await waitFor(() => expect(screen.getByRole("combobox", { name: /Employee/ })).not.toHaveAttribute("aria-disabled"));
    await choose(/Employee/, /Ravi RM/);
    await waitFor(() => expect(screen.getByRole("combobox", { name: /KPI component/ })).not.toHaveAttribute("aria-disabled"));
    await choose(/KPI component/, /MIS audit of client records/);
    expect(screen.getByLabelText("Component details")).toHaveTextContent("current actual 96.0000 (evidence: Audit sheet v1)");
    await userEvent.type(screen.getByLabelText(/Actual value/), "97");
    await userEvent.type(screen.getByLabelText(/Evidence reference/), "Audit sheet v2");
    const save = screen.getByRole("button", { name: "Save actual" });
    expect(save).toBeDisabled(); // a correction of an existing actual needs a note
    await userEvent.type(screen.getByLabelText(/Correction note/), "Recounted");
    await userEvent.click(save);
    await waitFor(() => expect(posted).toEqual({ employee: 5, year: 2026, month: 12, component: 31, actual_value: "97",
      evidence_ref: "Audit sheet v2", note: "Recounted" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Actual saved");
  });

  it("locks a finalized month and says when nobody has MIS-entered components", async () => {
    server.use(signedInAs("MIS Executive"),
      http.get("*/api/v1/performance/actuals/", () => HttpResponse.json([])),
      http.get("*/api/v1/performance/actuals/eligible-employees/", ({ request }) =>
        HttpResponse.json(new URL(request.url).searchParams.get("month") === "11" ? []
          : [{ id: 5, full_name: "Ravi RM", department: "RM", department_name: "Relationship", plan: "RM_KRA v1" }])),
      http.get("*/api/v1/performance/actuals/eligible-components/", () => HttpResponse.json({ ...COMPONENTS, month_finalized: true })));
    renderApp("/performance/actuals");
    fireEvent.change(await screen.findByLabelText("Month"), { target: { value: "2026-11" } });
    expect(await screen.findByText(/No employee has an MIS-entered KPI component/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Month"), { target: { value: "2026-12" } });
    await waitFor(() => expect(screen.getByRole("combobox", { name: /Employee/ })).not.toHaveAttribute("aria-disabled"));
    await choose(/Employee/, /Ravi RM/);
    expect(await screen.findByText(/This month is finalized/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save actual" })).toBeDisabled();
  });
});

describe("Review log and acknowledgement (P-21)", () => {
  it("lists the log and requires an owner and due date for a corrective action", async () => {
    const notes: Record<string, unknown>[] = [];
    server.use(
      http.get("*/api/v1/performance/months/7/review-notes/", () => HttpResponse.json(notes.map((n, i) => ({
        id: i + 1, created_by: "hr@example.com", created_at: "2027-01-03T10:00:00Z", corrective_action: "", action_owner: null, due_date: null, ...n })))),
      http.post("*/api/v1/performance/months/7/review-notes/", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        notes.push(body);
        return HttpResponse.json({ id: notes.length, created_by: "hr@example.com", created_at: "2027-01-03T10:00:00Z", ...body }, { status: 201 });
      }));
    renderWithProviders(<ReviewLogPanel monthId={7} employeeId={5} employeeName="Ravi RM" canWrite />);
    expect(await screen.findByText("No review discussion recorded yet.")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Discussion/), "Discussed client data gaps");
    await userEvent.type(screen.getByLabelText(/Corrective action/), "Fill missing PANs");
    const add = screen.getByRole("button", { name: "Add to review log" });
    expect(add).toBeDisabled(); // owner and due date are required with a corrective action
    await choose(/Action owner/, /Ravi RM/);
    fireEvent.change(screen.getByLabelText(/Due date/), { target: { value: "2027-01-15" } });
    await userEvent.click(add);
    await waitFor(() => expect(notes[0]).toEqual({ discussion: "Discussed client data gaps", corrective_action: "Fill missing PANs",
      action_owner: 5, due_date: "2027-01-15" }));
    expect(await screen.findByText("Discussed client data gaps")).toBeInTheDocument();
    expect(screen.getByText(/Corrective action: Fill missing PANs · due 2027-01-15 · owner Ravi RM/)).toBeInTheDocument();
  });

  it("is read-only without write access", async () => {
    server.use(http.get("*/api/v1/performance/months/7/review-notes/", () => HttpResponse.json([])));
    renderWithProviders(<ReviewLogPanel monthId={7} employeeId={5} canWrite={false} />);
    expect(await screen.findByText("No review discussion recorded yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add to review log" })).not.toBeInTheDocument();
  });

  it("lets the employee acknowledge a finalized month once", async () => {
    let calls = 0;
    server.use(http.post("*/api/v1/performance/my/kra-months/3/acknowledge/", () => {
      calls += 1;
      return HttpResponse.json({ id: 3, employee_acknowledged_at: "2027-01-05T10:00:00Z" });
    }));
    const { unmount } = renderWithProviders(<AcknowledgeMonth monthId={3} acknowledgedAt={null} />);
    await userEvent.click(screen.getByRole("button", { name: "Acknowledge this month" }));
    await waitFor(() => expect(calls).toBe(1));
    unmount();
    renderWithProviders(<AcknowledgeMonth monthId={3} acknowledgedAt="2027-01-05T10:00:00Z" />);
    expect(screen.getByRole("status")).toHaveTextContent("You acknowledged this month");
    expect(screen.queryByRole("button", { name: "Acknowledge this month" })).not.toBeInTheDocument();
  });
});

const CHOICES: ClientChoice[] = [
  { id: 1, kind: "CLIENT_TYPE", code: "HNI", label: "HNI", sort_order: 3, is_active: true },
  { id: 2, kind: "CLIENT_TYPE", code: "MINOR", label: "Minor", sort_order: 7, is_active: false },
];
const CATEGORIES: ProductCategory[] = [{ id: 4, code: "LUMPSUM_MF", name: "Lumpsum", kpi_bucket: "LUMPSUM", sort_order: 2, is_active: true }];
const KINDS: ActivityKind[] = [{ id: 6, code: "PHONE_CALL", name: "Phone call", is_meeting: false, is_call: true, sort_order: 1, is_active: true }];

describe("Option lists (Admin, C-08 / R-06)", () => {
  it("retires a client option without resending its code, and shows a 409 for a used category's bucket", async () => {
    const patches: { url: string; body: unknown }[] = [];
    server.use(signedInAs("Admin"),
      http.get("*/api/v1/clients/choices/", () => HttpResponse.json(CHOICES)),
      http.get("*/api/v1/crm/options/categories/", () => HttpResponse.json(CATEGORIES)),
      http.get("*/api/v1/crm/options/activity-kinds/", () => HttpResponse.json(KINDS)),
      http.patch("*/api/v1/clients/choices/1/", async ({ request }) => {
        const body = await request.json(); patches.push({ url: "choice", body });
        return HttpResponse.json({ ...CHOICES[0], is_active: false });
      }),
      http.patch("*/api/v1/crm/options/categories/4/", () => HttpResponse.json(
        { code: "option_in_use", message: "Transactions already use this category, so its KPI bucket is fixed. Create a new category and retire this one instead.",
          fields: { kpi_bucket: ["Fixed: transactions use this category."] } }, { status: 409 })));
    renderApp("/admin/option-lists");
    const table = await screen.findByRole("table", { name: "Client options table" });
    expect(await within(table).findByText("Retired")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: "Edit HNI" }));
    let dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByLabelText(/Code/)).toBeDisabled();
    await userEvent.click(dialog.getByRole("checkbox", { name: /Active/ }));
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(patches[0]).toEqual({ url: "choice", body: { kind: "CLIENT_TYPE", label: "HNI", sort_order: 3, is_active: false } }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await userEvent.click(screen.getByRole("tab", { name: "Product categories" }));
    await userEvent.click(await screen.findByRole("button", { name: "Edit Lumpsum" }));
    dialog = within(screen.getByRole("dialog"));
    await userEvent.click(dialog.getByRole("combobox", { name: /KPI bucket/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Not a KPI bucket" }));
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(await dialog.findByText("Fixed: transactions use this category.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument(); // not closed as if saved
  });

  it("refuses a kind that is both a meeting and a call before sending it", async () => {
    let posted = false;
    server.use(signedInAs("Admin"),
      http.get("*/api/v1/clients/choices/", () => HttpResponse.json(CHOICES)),
      http.get("*/api/v1/crm/options/categories/", () => HttpResponse.json(CATEGORIES)),
      http.get("*/api/v1/crm/options/activity-kinds/", () => HttpResponse.json(KINDS)),
      http.post("*/api/v1/crm/options/activity-kinds/", () => { posted = true; return HttpResponse.json({}, { status: 201 }); }));
    renderApp("/admin/option-lists");
    await userEvent.click(await screen.findByRole("tab", { name: "Activity kinds" }));
    await userEvent.click(await screen.findByRole("button", { name: "Add activity kind" }));
    const dialog = within(screen.getByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Code/), "SEMINAR");
    await userEvent.type(dialog.getByLabelText(/Name/), "Seminar");
    await userEvent.click(dialog.getByRole("checkbox", { name: /meeting/ }));
    await userEvent.click(dialog.getByRole("checkbox", { name: /call/ }));
    expect(dialog.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(posted).toBe(false);
  });

  it("is not offered to roles without the option permissions", async () => {
    server.use(signedInAs("Relationship Manager"));
    renderApp("/admin/option-lists");
    expect(await screen.findByText(/not allowed|permission|don.t have access/i)).toBeInTheDocument();
  });
});

const DRAFT_PLAN: IncentivePlan = { id: 2, code: "RM_INCENTIVE", version: 1, name: "RM incentive", status: "DRAFT", effective_from: "2026-12-01",
  effective_to: null, min_kra_score: null, requires_finalized_kra: true, activation_bonus: "5000.00", has_placeholder_values: true, notes: "",
  slabs: [{ id: 11, kpi_bucket: "ALL", basis: "COMMISSION", min_amount: "50000.00", max_amount: "100000.00", rate_pct: "10.0000" }],
  minimums: [{ id: 21, kpi_bucket: "LOAN", measure: "AMOUNT", threshold: "3000000.00" }], activation_problems: [] };

describe("DRAFT incentive figure editor (Admin, I-05)", () => {
  it("edits a slab and removes a minimum with a reason; an active plan only offers a new version", async () => {
    const calls: { method: string; url: string; body: unknown }[] = [];
    let plans: IncentivePlan[] = [DRAFT_PLAN, { ...DRAFT_PLAN, id: 3, version: 0, status: "ACTIVE", has_placeholder_values: false }];
    server.use(signedInAs("Admin"),
      http.get("*/api/v1/incentives/plans/", () => HttpResponse.json(plans)),
      http.get("*/api/v1/incentives/statements/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.patch("*/api/v1/incentives/slabs/11/", async ({ request }) => {
        calls.push({ method: "PATCH", url: "slab", body: await request.json() });
        return HttpResponse.json(DRAFT_PLAN);
      }),
      http.delete("*/api/v1/incentives/minimums/21/", async ({ request }) => {
        const body = (await request.json()) as { reason: string };
        calls.push({ method: "DELETE", url: "minimum", body });
        if (!body.reason.trim()) return HttpResponse.json({ code: "validation_error", message: "Invalid input.", fields: { reason: ["Say why the figure is removed."] } }, { status: 400 });
        plans = [{ ...DRAFT_PLAN, minimums: [] }, plans[1]];
        return HttpResponse.json(plans[0]);
      }));
    renderApp("/incentives");
    const draft = await screen.findByRole("table", { name: "Slabs of RM_INCENTIVE v1" });
    await userEvent.click(within(draft).getByRole("button", { name: "Edit slab from 50000.00" }));
    let dialog = within(screen.getByRole("dialog"));
    const rate = dialog.getByLabelText(/Rate/);
    await userEvent.clear(rate);
    await userEvent.type(rate, "11");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls[0]).toEqual({ method: "PATCH", url: "slab", body: { min_amount: "50000.00", max_amount: "100000.00", rate_pct: "11" } }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const minimums = screen.getByRole("table", { name: "Minimums of RM_INCENTIVE v1" });
    await userEvent.click(within(minimums).getByRole("button", { name: "Remove LOAN minimum" }));
    dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Save" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason/), "Loan minimum under review");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls[1]).toEqual({ method: "DELETE", url: "minimum", body: { reason: "Loan minimum under review" } }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    // The ACTIVE version has no edit buttons, only "New version".
    const active = screen.getByRole("table", { name: "Slabs of RM_INCENTIVE v0" });
    expect(within(active).queryByRole("button", { name: /Edit/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New version (to change figures)" })).toBeInTheDocument();
  });

  it("shows no editor to an approver who does not configure incentives", async () => {
    const withoutConfigure = makeMe("Admin").permissions.filter((p: string) => p !== "incentives.configure_incentives");
    server.use(signedInWithPerms(withoutConfigure, "Admin"),
      http.get("*/api/v1/incentives/plans/", () => HttpResponse.json([DRAFT_PLAN])),
      http.get("*/api/v1/incentives/statements/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })));
    renderApp("/incentives");
    expect(await screen.findByText(/RM incentive/)).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Slabs of RM_INCENTIVE v1" })).not.toBeInTheDocument();
  });
});
