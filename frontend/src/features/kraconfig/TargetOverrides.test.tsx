/** Item G (23 Oct 2026): per-employee KPI targets on the plan-selection tab. HR adds one with a
 * mandatory reason and ends it on a last day; readers without configure_kpis only see them. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { ApiError } from "../../api/apiClient";
import type { KpiCfgEndRequestStatus, KpiCfgKpi, KpiCfgTargetOverride, KpiCfgTargetOverrideEndRequest } from "../../api/types";
import { makeMe, server, signedInAs, signedInAsKraApproverOnly } from "../../test/server";
import { renderApp } from "../../test/utils";
import { cfgApi, END_RETIRED_MESSAGE } from "./api";

const ROW: KpiCfgTargetOverride = {
  id: 61, employee: { id: 42, full_name: "Rahul Verma" }, kpi: { id: 8, code: "RM_R08", name: "Outbound calls" },
  target_value: "15.0000", effective_from: "2026-12-01", effective_to: null, reason: "Ramp-up month",
  created_by: 2, created_at: "2026-11-20T10:00:00+05:30", ended_by: null, ended_at: null,
  status: "APPROVED", decided_by: 3, decided_at: "2026-11-21T10:00:00+05:30", decision_note: "",
  plan_version: null, bound_target_basis: "",
};
const END_REQ: KpiCfgTargetOverrideEndRequest = {
  id: 91, override: 61, employee: { id: 42, full_name: "Rahul Verma" }, kpi: { id: 8, code: "RM_R08", name: "Outbound calls" },
  target_value: "15.0000", override_effective_from: "2026-12-01", override_effective_to: null, last_day: "2026-12-31",
  reason: "Role changed", requested_by: 1, requested_at: "2026-12-10T10:00:00+05:30", status: "PROPOSED",
  decided_by: null, decided_at: null, decision_note: "", withdrawn_by: null, withdrawn_at: null, withdrawal_reason: "",
};
// 29 Oct 2026: a new target is a proposal until an Admin / Boss other than the proposer decides.
const PROPOSED: KpiCfgTargetOverride = { ...ROW, id: 62, status: "PROPOSED", decided_by: null, decided_at: null };
const KPIS: KpiCfgKpi[] = [{ id: 8, code: "RM_R08", name: "Outbound calls", description: "", is_active: true }];
const employees = { count: 1, next: null, previous: null,
  results: [{ id: 42, full_name: "Rahul Verma", department: { id: 3, code: "RM", name: "Relationship" } }] };

function serve(rows: KpiCfgTargetOverride[] = [ROW], requests: KpiCfgTargetOverrideEndRequest[] = []) {
  const writes: { path: string; body: unknown }[] = [];
  server.use(
    http.get("*/api/v1/performance/plan-defaults/", () => HttpResponse.json([])),
    http.get("*/api/v1/performance/assignments/", () => HttpResponse.json([])),
    http.get("*/api/v1/performance/plans/", () => HttpResponse.json([])),
    http.get("*/api/v1/performance/kpis/", () => HttpResponse.json(KPIS)),
    http.get("*/api/v1/performance/target-overrides/", () => HttpResponse.json(rows)),
    http.get("*/api/v1/performance/target-override-end-requests/", () => HttpResponse.json(requests)),
    http.get("*/api/v1/departments/", () => HttpResponse.json([])),
    http.get("*/api/v1/employees/", () => HttpResponse.json(employees)),
    http.post("*/api/v1/performance/*", async ({ request }) => {
      writes.push({ path: new URL(request.url).pathname, body: await request.json() });
      return HttpResponse.json(ROW, { status: 201 });
    }),
  );
  return writes;
}

describe("Employee KPI targets (item G)", () => {
  it("lists targets read-only for an approver without configure_kpis", async () => {
    server.use(signedInAsKraApproverOnly());
    serve();
    renderApp("/performance/config?tab=selection");
    const table = await screen.findByRole("table", { name: "Employee target overrides table" });
    expect(await within(table).findByText("RM_R08 · Outbound calls")).toBeInTheDocument();
    expect(within(table).getByText("15.0000")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add target" })).toBeNull();
  });

  it("adds a target with a reason and requests its end", async () => {
    server.use(signedInAs("HR"));
    const writes = serve();
    renderApp("/performance/config?tab=selection");
    await userEvent.click(await screen.findByRole("button", { name: "Add target" }));
    const dialog = await screen.findByRole("dialog", { name: "Add employee KPI target" });
    await userEvent.click(within(dialog).getByRole("combobox", { name: "Employee" }));
    await userEvent.click(await screen.findByRole("option", { name: /Rahul Verma/ }));
    await userEvent.click(within(dialog).getByRole("combobox", { name: "KPI" }));
    await userEvent.click(await screen.findByRole("option", { name: /RM_R08/ }));
    expect(within(dialog).getByText(/Percentage KPIs are entered in percentage points: 90 means 90%, 0\.9 means 0\.9% \(nothing is rescaled\)/)).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Target"), "15");
    await userEvent.type(within(dialog).getByLabelText("Effective from"), "2026-12-01");
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(save).toBeDisabled(); // the reason is mandatory
    await userEvent.type(within(dialog).getByLabelText("Reason"), "Ramp-up month");
    await userEvent.click(save);
    await waitFor(() => expect(writes).toEqual([{ path: "/api/v1/performance/target-overrides/",
      body: { employee: 42, kpi: 8, target_value: "15", effective_from: "2026-12-01", effective_to: null, reason: "Ramp-up month" } }]));
    await userEvent.click(await screen.findByRole("button", { name: "Request end of target for Rahul Verma RM_R08" }));
    const end = await screen.findByRole("dialog", { name: /Request end of the RM_R08 target.*separate approver/ });
    await userEvent.type(within(end).getByLabelText("Last effective date"), "2026-12-31");
    const submit = within(end).getByRole("button", { name: "Submit request" });
    expect(submit).toBeDisabled(); // the reason is mandatory
    await userEvent.type(within(end).getByLabelText("Reason for ending"), "  Role changed  ");
    await userEvent.click(submit);
    await waitFor(() => expect(writes[1]).toEqual({ path: "/api/v1/performance/target-overrides/61/end-requests/", body: { last_day: "2026-12-31", reason: "Role changed" } }));
  });

  it("shows each target's status; HR cannot approve and a proposal cannot be ended", async () => {
    server.use(signedInAs("HR"));
    serve([ROW, PROPOSED]);
    renderApp("/performance/config?tab=selection");
    const table = await screen.findByRole("table", { name: "Employee target overrides table" });
    const rows = await within(table).findAllByText("RM_R08 · Outbound calls");
    expect(rows[0].closest("tr")).toHaveTextContent("Approved");
    expect(rows[1].closest("tr")).toHaveTextContent("Awaiting approval");
    expect(within(rows[1].closest("tr") as HTMLElement).queryByRole("button", { name: /Request end/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Approve target/ })).toBeNull();
  });

  it("lets another approver approve a proposal", async () => {
    server.use(signedInAsKraApproverOnly()); // signed-in user id 1; the proposer is user 2
    const writes = serve([PROPOSED]);
    renderApp("/performance/config?tab=selection");
    await userEvent.click(await screen.findByRole("button", { name: "Approve target for Rahul Verma RM_R08" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve the RM_R08 target for Rahul Verma" });
    expect(dialog).toHaveTextContent("Target 15.0000");
    const approve = within(dialog).getByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled(); // 30 Oct 2026 (Release A): every decision needs a reason
    await userEvent.type(within(dialog).getByLabelText("Reason for approving"), "Agreed ramp-up for December");
    await userEvent.click(approve);
    await waitFor(() => expect(writes).toEqual([{ path: "/api/v1/performance/target-overrides/62/decide/", body: { decision: "APPROVED", note: "Agreed ramp-up for December" } }]));
  });

  it("needs a reason to reject", async () => {
    server.use(signedInAsKraApproverOnly());
    const writes = serve([PROPOSED]);
    renderApp("/performance/config?tab=selection");
    await userEvent.click(await screen.findByRole("button", { name: "Reject target for Rahul Verma RM_R08" }));
    const dialog = await screen.findByRole("dialog", { name: "Reject the RM_R08 target for Rahul Verma" });
    const reject = within(dialog).getByRole("button", { name: "Reject" });
    expect(reject).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText("Reason for rejecting"), "Too low for December");
    await userEvent.click(reject);
    await waitFor(() => expect(writes).toEqual([{ path: "/api/v1/performance/target-overrides/62/decide/", body: { decision: "REJECTED", note: "Too low for December" } }]));
  });

  it("never offers the proposer the approval of their own proposal", async () => {
    server.use(signedInAsKraApproverOnly());
    serve([{ ...PROPOSED, created_by: 1 }]);
    renderApp("/performance/config?tab=selection");
    const table = await screen.findByRole("table", { name: "Employee target overrides table" });
    expect(await within(table).findByText("Another approver must decide")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve target/ })).toBeNull();
  });

  it("shows a pending end request with its chip and hides Request end for that override", async () => {
    server.use(signedInAs("HR"));
    serve([ROW], [END_REQ]);
    renderApp("/performance/config?tab=selection");
    const table = await screen.findByRole("table", { name: "Target override end requests table" });
    const row = (await within(table).findByText("Role changed")).closest("tr") as HTMLElement;
    expect(row).toHaveTextContent("Rahul Verma");
    expect(row).toHaveTextContent("Pending approval");
    expect(screen.queryByRole("button", { name: /Request end of target/ })).toBeNull();
  });

  it("renders all four end-request statuses with decision note and withdrawal reason", async () => {
    server.use(signedInAs("HR"));
    const mk = (id: number, status: KpiCfgEndRequestStatus, extra: Partial<KpiCfgTargetOverrideEndRequest> = {}) =>
      ({ ...END_REQ, id, status, reason: `Reason ${id}`, ...extra });
    serve([ROW], [mk(1, "PROPOSED"), mk(2, "APPROVED", { decision_note: "Fine by me" }), mk(3, "REJECTED", { decision_note: "Not yet" }),
      mk(4, "WITHDRAWN", { withdrawal_reason: "Raised by mistake" })]);
    renderApp("/performance/config?tab=selection");
    const table = await screen.findByRole("table", { name: "Target override end requests table" });
    await within(table).findByText("Reason 1");
    const line = (n: number) => within(table).getByText(`Reason ${n}`).closest("tr") as HTMLElement;
    expect(line(1)).toHaveTextContent("Pending approval");
    expect(line(2)).toHaveTextContent("Approved");
    expect(line(2)).toHaveTextContent("Fine by me");
    expect(line(3)).toHaveTextContent("Rejected");
    expect(line(3)).toHaveTextContent("Not yet");
    expect(line(4)).toHaveTextContent("Withdrawn");
    expect(line(4)).toHaveTextContent("Raised by mistake");
  });

  it("lets another approver approve an end request, with a mandatory note", async () => {
    server.use(http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Admin", { id: 5 }))));
    const writes = serve([ROW], [END_REQ]);
    renderApp("/performance/config?tab=selection");
    await userEvent.click(await screen.findByRole("button", { name: "Approve end request for Rahul Verma RM_R08" }));
    const dialog = await screen.findByRole("dialog", { name: /Approve ending the RM_R08 target/ });
    const approve = within(dialog).getByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText("Reason for approving"), "Agreed");
    await userEvent.click(approve);
    await waitFor(() => expect(writes).toEqual([{ path: "/api/v1/performance/target-override-end-requests/91/decide/", body: { decision: "APPROVED", note: "Agreed" } }]));
  });

  it("needs a note to reject an end request", async () => {
    server.use(http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Admin", { id: 5 }))));
    const writes = serve([ROW], [END_REQ]);
    renderApp("/performance/config?tab=selection");
    await userEvent.click(await screen.findByRole("button", { name: "Reject end request for Rahul Verma RM_R08" }));
    const dialog = await screen.findByRole("dialog", { name: /Reject ending the RM_R08 target/ });
    const reject = within(dialog).getByRole("button", { name: "Reject" });
    expect(reject).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText("Reason for rejecting"), "Keep it");
    await userEvent.click(reject);
    await waitFor(() => expect(writes).toEqual([{ path: "/api/v1/performance/target-override-end-requests/91/decide/", body: { decision: "REJECTED", note: "Keep it" } }]));
  });

  it("never offers the requester Approve / Reject on their own request, but lets them withdraw with a reason", async () => {
    server.use(http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Admin", { id: 1 }))));
    const writes = serve([ROW], [END_REQ]); // requested_by 1 = the signed-in user
    renderApp("/performance/config?tab=selection");
    await userEvent.click(await screen.findByRole("button", { name: "Withdraw end request for Rahul Verma RM_R08" }));
    expect(screen.queryByRole("button", { name: /Approve end request/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Reject end request/ })).toBeNull();
    const dialog = await screen.findByRole("dialog", { name: /Withdraw the end request/ });
    const withdraw = within(dialog).getByRole("button", { name: "Withdraw request" });
    expect(withdraw).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText("Reason for withdrawing"), "Raised by mistake");
    await userEvent.click(withdraw);
    await waitFor(() => expect(writes).toEqual([{ path: "/api/v1/performance/target-override-end-requests/91/withdraw/", body: { reason: "Raised by mistake" } }]));
  });

  it("offers Withdraw only to the requester", async () => {
    server.use(http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Admin", { id: 5 }))));
    serve([ROW], [END_REQ]);
    renderApp("/performance/config?tab=selection");
    await screen.findByRole("button", { name: "Approve end request for Rahul Verma RM_R08" });
    expect(screen.queryByRole("button", { name: /Withdraw end request/ })).toBeNull();
  });

  it("shows no Request end to a user without configure_kpis", async () => {
    server.use(signedInAsKraApproverOnly());
    serve();
    renderApp("/performance/config?tab=selection");
    await screen.findByRole("table", { name: "Employee target overrides table" });
    await screen.findByText("RM_R08 · Outbound calls");
    expect(screen.queryByRole("button", { name: /Request end/ })).toBeNull();
  });

  it("turns the retired end endpoint's 410 into a clear message", async () => {
    server.use(http.post("*/api/v1/performance/target-overrides/61/end-requests/", () => HttpResponse.json(
      { code: "target_override_end_retired", message: "Request the ending instead: POST /performance/target-overrides/61/end-requests/", fields: {} },
      { status: 410 },
    )));
    const err = await cfgApi.requestTargetOverrideEnd(61, { last_day: "2026-12-31", reason: "x" }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toBe(END_RETIRED_MESSAGE);
    expect(END_RETIRED_MESSAGE).toBe("Ending an override now needs an end request that a different approver approves.");
  });
});
