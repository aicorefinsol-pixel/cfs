import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { PERM } from "../../api/types";
import { server, signedInAs, signedInWithPerms } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { LeavePolicy, LeaveType, LeaveYear } from "./api";

const READ = [PERM.viewLeaveConfiguration];
const POLICY_WRITE = [...READ, PERM.configureLeavePolicy, PERM.activateLeavePolicy];
const YEAR_WRITE = [...READ, PERM.configureLeaveYear, PERM.activateLeaveYear];

const TYPES: LeaveType[] = [
  { id: 1, code: "CL", name: "Casual Leave", generates_balance: true, is_active: true, sort_order: 1 },
  { id: 2, code: "SL", name: "Sick Leave", generates_balance: true, is_active: true, sort_order: 2 },
  { id: 3, code: "EL", name: "Earned Leave", generates_balance: true, is_active: true, sort_order: 3 },
  { id: 4, code: "LWP", name: "Leave Without Pay", generates_balance: false, is_active: true, sort_order: 4 },
];

const policy = (o: Partial<LeavePolicy>): LeavePolicy => ({
  id: 10, leave_type: 1, leave_type_code: "CL", version: 1, status: "DRAFT", effective_from: null, effective_to: null, note: "",
  weekly_off_consumption: "", public_holiday_consumption: "", non_working_saturday_consumption: "", special_working_day_consumption: "",
  notice_days: null, emergency_window_days: null, entitlement_method: "", annual_credit_days: null, monthly_accrual_days: null,
  carry_forward_allowed: null, carry_forward_limit_days: null, carry_forward_expiry_months: null, lapse_rule: "",
  missing_for_activation: {}, ...o,
});
const CL_ACTIVE = policy({ id: 11, version: 1, status: "ACTIVE", effective_from: "2026-04-01", activated_by_name: "Asha Verma", activated_at: "2026-03-30T10:00:00+05:30", missing_for_activation: undefined });
const CL_DRAFT = policy({ id: 12, version: 2, missing_for_activation: { notice_days: "Notice days is not configured.", entitlement_method: "Entitlement method is not configured." } });
const SL_RETIRED = policy({ id: 20, leave_type: 2, leave_type_code: "SL", version: 1, status: "RETIRED", effective_from: "2025-04-01", effective_to: "2026-03-31", retired_by_name: "Asha Verma", retired_at: "2026-04-01T10:00:00+05:30", retirement_reason: "Replaced" });

const year = (o: Partial<LeaveYear>): LeaveYear => ({
  id: 30, version: 1, status: "DRAFT", effective_from: null, effective_to: null, note: "",
  year_start_month: null, year_start_day: null, year_end_month: null, year_end_day: null,
  missing_for_activation: {}, current_problems: {}, ...o,
});

interface Call { method: string; path: string; body: unknown }
function serve(opts: { policies?: LeavePolicy[]; years?: LeaveYear[] } = {}) {
  const calls: Call[] = [];
  const record = async (request: Request): Promise<Call> => {
    const text = await request.text();
    const call = { method: request.method, path: new URL(request.url).pathname, body: text ? JSON.parse(text) : null };
    calls.push(call);
    return call;
  };
  server.use(
    http.get("*/api/v1/leave/types/", () => HttpResponse.json(TYPES)),
    http.get("*/api/v1/leave/policies/", () => HttpResponse.json(opts.policies ?? [CL_ACTIVE, CL_DRAFT, SL_RETIRED])),
    http.get("*/api/v1/leave/years/", () => HttpResponse.json(opts.years ?? [])),
    http.get("*/api/v1/leave/policies/:id/history/", () => HttpResponse.json([
      { id: 1, action: "leave.policy_created", actor: "Asha Verma", occurred_at: "2026-03-01T10:00:00+05:30", old_value: null, new_value: { version: 1 } },
    ])),
    http.post("*/api/v1/leave/*", async ({ request }) => { await record(request); return HttpResponse.json(policy({ id: 99 }), { status: 201 }); }),
    http.patch("*/api/v1/leave/*", async ({ request }) => { await record(request); return HttpResponse.json(policy({})); }),
    http.delete("*/api/v1/leave/*", async ({ request }) => { await record(request); return new HttpResponse(null, { status: 204 }); }),
  );
  return calls;
}
const section = async (code: string) => within(await screen.findByRole("region", { name: `${code} policy` }));

describe("Leave policy: access", () => {
  it("shows the nav item and page with any leave permission, and neither without", async () => {
    server.use(signedInWithPerms(READ));
    serve();
    const { unmount } = renderApp("/");
    expect(await screen.findByRole("link", { name: "Leave policy" })).toHaveAttribute("href", "/leave/policy");
    unmount();

    server.use(signedInWithPerms([PERM.activateLeaveYear]));
    renderApp("/leave/policy");
    expect(await screen.findByRole("heading", { name: "Leave policy" })).toBeInTheDocument();
  });

  it("hides the nav item and blocks the route for a user without a leave permission", async () => {
    server.use(signedInAs("Employee"));
    serve();
    const { unmount } = renderApp("/");
    await screen.findByRole("link", { name: "Home" });
    expect(screen.queryByRole("link", { name: "Leave policy" })).not.toBeInTheDocument();
    unmount();
    renderApp("/leave/policy");
    expect(await screen.findByRole("heading", { name: /access/i })).toBeInTheDocument();
  });
});

describe("Leave policy: policies tab", () => {
  it("lists one section per leave type with its version history", async () => {
    server.use(signedInWithPerms(READ));
    serve();
    renderApp("/leave/policy");
    for (const code of ["CL", "SL", "EL", "LWP"]) expect(await screen.findByRole("region", { name: `${code} policy` })).toBeInTheDocument();
    const cl = await section("CL");
    const rows = cl.getAllByRole("row");
    expect(rows).toHaveLength(3); // header + v2 draft + v1 active, newest first
    expect(within(rows[1]).getByText("Draft")).toBeInTheDocument();
    expect(within(rows[2]).getByText("Active")).toBeInTheDocument();
    expect(rows[2]).toHaveTextContent(/Activated .* by Asha Verma/);
    expect(within(rows[1]).getByText(/Still to configure: 2 value/)).toBeInTheDocument();
    const sl = await section("SL");
    expect(sl.getByText("Retired")).toBeInTheDocument();
    expect(sl.getByRole("table")).toHaveTextContent(/Retired .* by Asha Verma: Replaced/);
    expect((await section("EL")).getByText(/no policy version exists for EL/)).toBeInTheDocument();
  });

  it("hides every write control without the write permissions, but keeps View history", async () => {
    server.use(signedInWithPerms(READ));
    serve();
    renderApp("/leave/policy");
    const cl = await section("CL");
    await cl.findByText("Draft");
    expect(screen.queryByRole("button", { name: "New draft" })).not.toBeInTheDocument();
    for (const name of [/^Edit/, /^Activate/, /^Discard/, /^End-date/, /^Retire/]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    expect(cl.getAllByRole("button", { name: /View history/ })).toHaveLength(2);
  });

  it("shows the audit entries of a version in a dialog", async () => {
    server.use(signedInWithPerms(READ));
    serve();
    renderApp("/leave/policy");
    const cl = await section("CL");
    await userEvent.click(await cl.findByRole("button", { name: "View history of version 1" }));
    const dialog = await screen.findByRole("dialog");
    expect(await within(dialog).findByText("Draft created")).toBeInTheDocument();
  });

  it("creates a draft sending only the entered values and no invented defaults", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    // Everything starts unconfigured.
    expect(within(dialog).getByLabelText("Notice days")).toHaveValue(null);
    expect(within(dialog).getByLabelText("Weekly offs")).toHaveTextContent("Not configured");
    expect(within(dialog).getByLabelText("Entitlement method")).toHaveTextContent("Not configured");
    expect(within(dialog).queryByLabelText("Annual credit days")).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Notice days"), "3");
    await userEvent.click(within(dialog).getByLabelText("Weekly offs"));
    await userEvent.click(await screen.findByRole("option", { name: "Does not count" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Create draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/policies/", body: { leave_type: "CL", weekly_off_consumption: "NOT_CHARGED", notice_days: 3 } });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("shows the draft's unconfigured values as 'Still to configure' and sends only changed keys on edit", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "Edit version 2" }));
    const dialog = await screen.findByRole("dialog");
    const missing = within(dialog).getByRole("list", { name: "Still to configure" });
    expect(within(missing).getByText("Notice days is not configured.")).toBeInTheDocument();
    expect(within(missing).getByText("Entitlement method is not configured.")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Emergency window days"), "2");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "PATCH", path: "/api/v1/leave/policies/12/", body: { emergency_window_days: 2 } });
  });

  it("shows server field errors under the fields and no success", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    serve();
    server.use(http.post("*/api/v1/leave/policies/", () =>
      HttpResponse.json({ code: "validation_error", message: "Fix the highlighted values.", fields: { notice_days: ["Must be zero or more."] } }, { status: 400 })));
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Notice days"), "1");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create draft" }));
    expect(await within(dialog).findByText("Must be zero or more.")).toBeInTheDocument();
    expect(within(dialog).getByText("Fix the highlighted values.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("hides entitlement and carry-forward for leave without pay", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("LWP")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/never generates a paid balance/)).toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Entitlement method")).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Carry-forward allowed")).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText("Notice days")).toBeInTheDocument();
  });

  it("shows the entitlement number that applies to the chosen method", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByLabelText("Entitlement method"));
    await userEvent.click(await screen.findByRole("option", { name: "Monthly accrual" }));
    expect(within(dialog).getByLabelText("Monthly accrual days")).toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Annual credit days")).not.toBeInTheDocument();
  });

  it("shows carry-forward as Not Applicable for leave without pay and never sends entitlement or carry-forward keys", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("LWP")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Not Applicable")).toBeInTheDocument();
    for (const label of ["Carry-forward allowed", "Carry-forward limit days", "Carry-forward expiry months", "Lapse rule", "Entitlement method", "Annual credit days"]) {
      expect(within(dialog).queryByLabelText(label)).not.toBeInTheDocument();
    }
    await userEvent.type(within(dialog).getByLabelText("Notice days"), "3");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    const body = calls[0].body as Record<string, unknown>;
    expect(body).toEqual({ leave_type: "LWP", notice_days: 3 });
    for (const key of ["carry_forward_allowed", "carry_forward_limit_days", "carry_forward_expiry_months", "lapse_rule", "entitlement_method", "annual_credit_days", "monthly_accrual_days"]) {
      expect(body).not.toHaveProperty(key);
    }
  });

  it("edits a leave-without-pay draft that the server stored with carry-forward false without sending it", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const lwp = policy({ id: 40, leave_type: 4, leave_type_code: "LWP", version: 1, carry_forward_allowed: false, notice_days: 3, missing_for_activation: {} });
    const calls = serve({ policies: [lwp] });
    renderApp("/leave/policy");
    await userEvent.click(await (await section("LWP")).findByRole("button", { name: "Edit version 1" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Not Applicable")).toBeInTheDocument();
    expect(within(dialog).queryByRole("list", { name: "Still to configure" })).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Emergency window days"), "2");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "PATCH", path: "/api/v1/leave/policies/40/", body: { emergency_window_days: 2 } });
  });

  it("clears a stored amount that no longer applies after the entitlement method changes, instead of sending it stale", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const cl = policy({ id: 13, version: 3, entitlement_method: "ANNUAL_UPFRONT", annual_credit_days: "12.00", missing_for_activation: {} });
    const calls = serve({ policies: [CL_ACTIVE, cl] });
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "Edit version 3" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Annual credit days")).toHaveValue(12);
    await userEvent.click(within(dialog).getByLabelText("Entitlement method"));
    await userEvent.click(await screen.findByRole("option", { name: "Monthly accrual" }));
    expect(within(dialog).queryByLabelText("Annual credit days")).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ entitlement_method: "MONTHLY_ACCRUAL", annual_credit_days: null });
  });

  it("keeps carry-forward configurable for other leave types and clears the limit and expiry when it is switched off", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const cl = policy({ id: 13, version: 3, carry_forward_allowed: true, carry_forward_limit_days: "5.00", carry_forward_expiry_months: 3, missing_for_activation: {} });
    const calls = serve({ policies: [CL_ACTIVE, cl] });
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "Edit version 3" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Carry-forward allowed")).toHaveTextContent("Yes");
    expect(within(dialog).queryByText("Not Applicable")).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByLabelText("Carry-forward allowed"));
    await userEvent.click(await screen.findByRole("option", { name: "No" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ carry_forward_allowed: false, carry_forward_limit_days: null, carry_forward_expiry_months: null });
  });

  it("still sends the carry-forward choice, limit and expiry that a user enters for a balance leave type", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("SL")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByText("Not Applicable")).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByLabelText("Carry-forward allowed"));
    await userEvent.click(await screen.findByRole("option", { name: "Yes" }));
    await userEvent.type(within(dialog).getByLabelText("Carry-forward limit days"), "5");
    await userEvent.type(within(dialog).getByLabelText("Carry-forward expiry months"), "2");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ leave_type: "SL", carry_forward_allowed: true, carry_forward_limit_days: "5", carry_forward_expiry_months: 2 });
  });

  it("shows a server error for a field that is hidden right now, names it, and keeps what was entered", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    serve();
    server.use(http.post("*/api/v1/leave/policies/", () =>
      HttpResponse.json({ code: "validation_error", message: "Fix the highlighted values.", fields: { annual_credit_days: ["Must be zero or more."] } }, { status: 400 })));
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByLabelText("Entitlement method"));
    await userEvent.click(await screen.findByRole("option", { name: "Annual credit up front" }));
    await userEvent.type(within(dialog).getByLabelText("Annual credit days"), "12");
    await userEvent.type(within(dialog).getByLabelText("Notice days"), "3");
    await userEvent.click(within(dialog).getByLabelText("Entitlement method"));
    await userEvent.click(await screen.findByRole("option", { name: "Monthly accrual" }));
    expect(within(dialog).queryByLabelText("Annual credit days")).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Create draft" }));
    const hidden = await within(dialog).findByRole("list", { name: "Hidden field problems" });
    expect(within(hidden).getByText("Annual credit days: Must be zero or more.")).toBeInTheDocument();
    expect(within(dialog).getByText("Fix the highlighted values.")).toBeInTheDocument();
    // what the person typed is still there, in the visible and in the hidden field
    expect(within(dialog).getByLabelText("Notice days")).toHaveValue(3);
    await userEvent.click(within(dialog).getByLabelText("Entitlement method"));
    await userEvent.click(await screen.findByRole("option", { name: "Annual credit up front" }));
    expect(within(dialog).getByLabelText("Annual credit days")).toHaveValue(12);
    expect(within(dialog).getByText("Must be zero or more.")).toBeInTheDocument(); // now under its own field
  });

  it("does not send a stale hidden value after the entitlement method changes on a new draft", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByLabelText("Entitlement method"));
    await userEvent.click(await screen.findByRole("option", { name: "Annual credit up front" }));
    await userEvent.type(within(dialog).getByLabelText("Annual credit days"), "12");
    await userEvent.click(within(dialog).getByLabelText("Entitlement method"));
    await userEvent.click(await screen.findByRole("option", { name: "Monthly accrual" }));
    await userEvent.type(within(dialog).getByLabelText("Monthly accrual days"), "1");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ leave_type: "CL", entitlement_method: "MONTHLY_ACCRUAL", monthly_accrual_days: "1" });
  });

  it("hides the carry-forward limit and expiry when carry-forward is No and never sends them", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("SL")).findByRole("button", { name: "New draft" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByLabelText("Carry-forward allowed"));
    await userEvent.click(await screen.findByRole("option", { name: "Yes" }));
    await userEvent.type(within(dialog).getByLabelText("Carry-forward limit days"), "5");
    await userEvent.click(within(dialog).getByLabelText("Carry-forward allowed"));
    await userEvent.click(await screen.findByRole("option", { name: "No" }));
    expect(within(dialog).queryByLabelText("Carry-forward limit days")).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText("Carry-forward expiry months")).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Create draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ leave_type: "SL", carry_forward_allowed: false });
  });

  it("offers End-date only for an active version that has no end date, and shows the end date otherwise", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const ended = policy({ id: 14, version: 3, status: "ACTIVE", effective_from: "2027-04-01", effective_to: "2028-03-31", missing_for_activation: undefined });
    serve({ policies: [CL_ACTIVE, ended] });
    renderApp("/leave/policy");
    const cl = await section("CL");
    expect(await cl.findByRole("button", { name: "End-date version 1" })).toBeInTheDocument();
    expect(cl.queryByRole("button", { name: "End-date version 3" })).not.toBeInTheDocument();
    expect(cl.getByText(/Already end-dated: last effective day 2028-03-31/)).toBeInTheDocument();
    expect(cl.getByRole("button", { name: "Retire version 3" })).toBeInTheDocument(); // retiring stays possible
  });

  it("does the same for a leave year", async () => {
    server.use(signedInWithPerms(YEAR_WRITE));
    serve({ years: [
      year({ id: 30, version: 1, status: "ACTIVE", effective_from: "2026-04-01", effective_to: "2027-03-31", year_start_month: 4, year_start_day: 1, year_end_month: 3, year_end_day: 31 }),
      year({ id: 31, version: 2, status: "ACTIVE", effective_from: "2027-04-01", year_start_month: 4, year_start_day: 1, year_end_month: 3, year_end_day: 31 }),
    ] });
    renderApp("/leave/policy?tab=year");
    expect(await screen.findByRole("button", { name: "End-date version 2" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "End-date version 1" })).not.toBeInTheDocument();
    expect(screen.getByText(/Already end-dated: last effective day 2027-03-31/)).toBeInTheDocument();
  });

  it("sends the reason on activation", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "Activate version 2" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("button", { name: "Activate" })).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Approved by HR head");
    await userEvent.click(within(dialog).getByRole("button", { name: "Activate" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/policies/12/activate/", body: { reason: "Approved by HR head" } });
  });

  it("lists the missing values when activation is refused as incomplete", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    serve();
    server.use(http.post("*/api/v1/leave/policies/:id/activate/", () => HttpResponse.json({
      code: "leave_configuration_incomplete", message: "The policy is not fully configured.",
      fields: { notice_days: ["Notice days is not configured."], lapse_rule: ["Lapse rule is not configured."] },
    }, { status: 400 })));
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "Activate version 2" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Go live");
    await userEvent.click(within(dialog).getByRole("button", { name: "Activate" }));
    expect(await within(dialog).findByText("The policy is not fully configured.")).toBeInTheDocument();
    expect(within(dialog).getByText("Notice days is not configured.")).toBeInTheDocument();
    expect(within(dialog).getByText("Lapse rule is not configured.")).toBeInTheDocument();
  });

  it("blocks activation of a draft the user prepared or edited and says why (maker-checker)", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    serve({ policies: [CL_ACTIVE, { ...CL_DRAFT, you_prepared_or_edited: true, editor_names: ["Me"] }] });
    renderApp("/leave/policy");
    const cl = await section("CL");
    expect(await cl.findByRole("button", { name: "Activate version 2" })).toBeDisabled();
    expect(cl.getByText(/A different authorised user must activate this version/)).toBeInTheDocument();
  });

  it("shows the maker-checker refusal from the server without a false success", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    serve();
    server.use(http.post("*/api/v1/leave/policies/:id/activate/", () => HttpResponse.json({
      code: "leave_maker_checker", message: "A policy version must be activated by a different authorised user than the one who prepared or edited it.", fields: {},
    }, { status: 403 })));
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "Activate version 2" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Mine");
    await userEvent.click(within(dialog).getByRole("button", { name: "Activate" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("different authorised user");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("shows the server's message when activation overlaps another period (409)", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    serve();
    server.use(http.post("*/api/v1/leave/policies/:id/activate/", () => HttpResponse.json({
      code: "leave_period_overlap", message: "These dates overlap active version 1.", fields: {},
    }, { status: 409 })));
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "Activate version 2" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Go live");
    await userEvent.click(within(dialog).getByRole("button", { name: "Activate" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("These dates overlap active version 1.");
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("end-dates an active version with a date and a reason, and retires with a reason", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    const cl = await section("CL");
    await userEvent.click(await cl.findByRole("button", { name: "End-date version 1" }));
    let dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Last effective day/), "2027-03-31");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Year closes");
    await userEvent.click(within(dialog).getByRole("button", { name: "Set end date" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/policies/11/end-date/", body: { effective_to: "2027-03-31", reason: "Year closes" } });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await userEvent.click(await cl.findByRole("button", { name: "Retire version 1" }));
    dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Superseded");
    await userEvent.click(within(dialog).getByRole("button", { name: "Retire" }));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1]).toEqual({ method: "POST", path: "/api/v1/leave/policies/11/retire/", body: { reason: "Superseded" } });
  });

  it("discards a draft with a reason (DELETE body)", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    await userEvent.click(await (await section("CL")).findByRole("button", { name: "Discard version 2" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Mistake");
    await userEvent.click(within(dialog).getByRole("button", { name: "Discard draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "DELETE", path: "/api/v1/leave/policies/12/", body: { reason: "Mistake" } });
  });

  it("shows an UNCONFIGURED resolve answer plainly as Not configured, never as success", async () => {
    server.use(signedInWithPerms(READ));
    serve();
    server.use(http.get("*/api/v1/leave/policies/resolve/", ({ request }) => {
      const q = new URL(request.url).searchParams;
      expect(q.get("leave_type")).toBe("CL");
      expect(q.get("date")).toBe("2026-01-15");
      return HttpResponse.json({ state: "UNCONFIGURED", message: "No active CL policy covers this date.", version: null });
    }));
    renderApp("/leave/policy");
    const cl = await section("CL");
    await userEvent.type(await cl.findByLabelText("Which version applies on"), "2026-01-15");
    await userEvent.click(cl.getByRole("button", { name: "Check" }));
    const alert = await cl.findByText("No active CL policy covers this date.");
    expect(alert.closest(".MuiAlert-root")).toHaveClass("MuiAlert-colorWarning");
    expect(cl.getAllByText("Not configured").length).toBeGreaterThan(0);
    expect(cl.queryByText(/applies\./)).not.toBeInTheDocument();
  });
});

describe("Leave policy: leave year tab", () => {
  it("lists leave years with start and end, problems and the no-reset helper text", async () => {
    server.use(signedInWithPerms(READ));
    serve({ years: [
      year({ id: 31, version: 2, status: "DRAFT", missing_for_activation: { year_end_day: "End day is not configured." } }),
      year({ id: 30, version: 1, status: "ACTIVE", effective_from: "2026-04-01", year_start_month: 4, year_start_day: 1, year_end_month: 3, year_end_day: 31, current_problems: { overlap: "Gap before 2026-04-01." } }),
    ] });
    renderApp("/leave/policy?tab=year");
    expect(await screen.findByText("1 April")).toBeInTheDocument();
    expect(screen.getByText("31 March")).toBeInTheDocument();
    expect(screen.getAllByText("Changing the leave year never resets or rewrites any balance.").length).toBeGreaterThan(0);
    expect(screen.getByText(/End day is not configured\./)).toBeInTheDocument();
    expect(screen.getByText(/Gap before 2026-04-01\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New draft" })).not.toBeInTheDocument();
  });

  it("creates a leave year draft with only the entered values, then activates it with a reason", async () => {
    server.use(signedInWithPerms(YEAR_WRITE));
    const calls = serve({ years: [year({ id: 30, version: 1, status: "DRAFT" })] });
    renderApp("/leave/policy?tab=year");
    await userEvent.click(await screen.findByRole("button", { name: "New draft" }));
    let dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Year starts in month")).toHaveTextContent("Not configured");
    await userEvent.click(within(dialog).getByLabelText("Year starts in month"));
    await userEvent.click(await screen.findByRole("option", { name: "April" }));
    await userEvent.type(within(dialog).getByLabelText("Start day"), "1");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/years/", body: { year_start_month: 4, year_start_day: 1 } });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    await userEvent.click(await screen.findByRole("button", { name: "Activate version 1" }));
    dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "New year rules");
    await userEvent.click(within(dialog).getByRole("button", { name: "Activate" }));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1]).toEqual({ method: "POST", path: "/api/v1/leave/years/30/activate/", body: { reason: "New year rules" } });
  });

  it("shows the incomplete-configuration messages when a leave year cannot be activated", async () => {
    server.use(signedInWithPerms(YEAR_WRITE));
    serve({ years: [year({ id: 30, version: 1, status: "DRAFT" })] });
    server.use(http.post("*/api/v1/leave/years/:id/activate/", () => HttpResponse.json({
      code: "leave_configuration_incomplete", message: "The leave year is not fully configured.",
      fields: { year_start_month: ["Start month is not configured."] },
    }, { status: 400 })));
    renderApp("/leave/policy?tab=year");
    await userEvent.click(await screen.findByRole("button", { name: "Activate version 1" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Go");
    await userEvent.click(within(dialog).getByRole("button", { name: "Activate" }));
    expect(await within(dialog).findByText("Start month is not configured.")).toBeInTheDocument();
  });

  it("shows a CONFLICT resolve answer as an error and UNCONFIGURED as Not configured", async () => {
    server.use(signedInWithPerms(READ));
    serve();
    let state = "CONFLICT";
    server.use(http.get("*/api/v1/leave/years/resolve/", () => HttpResponse.json(
      { state, message: state === "CONFLICT" ? "Two active leave years cover this date." : "No leave year covers this date.", version: null })));
    renderApp("/leave/policy?tab=year");
    await userEvent.type(await screen.findByLabelText("Which version applies on"), "2026-05-01");
    await userEvent.click(screen.getByRole("button", { name: "Check" }));
    expect(await screen.findByText(/Two active leave years cover this date\./)).toBeInTheDocument();
    state = "UNCONFIGURED";
    await userEvent.clear(screen.getByLabelText("Which version applies on"));
    await userEvent.type(screen.getByLabelText("Which version applies on"), "2020-05-01");
    await userEvent.click(screen.getByRole("button", { name: "Check" }));
    expect(await screen.findByText("No leave year covers this date.")).toBeInTheDocument();
    expect(screen.getAllByText("Not configured").length).toBeGreaterThan(0);
  });
});

describe("Leave policy: leave-year end-date boundary", () => {
  const ACTIVE_YEAR = year({ id: 30, version: 1, status: "ACTIVE", effective_from: "2026-04-01", year_start_month: 4, year_start_day: 1, year_end_month: 3, year_end_day: 31 });

  it("shows the boundary rule on the tab and the day it implies in the End-date dialog", async () => {
    server.use(signedInWithPerms(YEAR_WRITE));
    serve({ years: [ACTIVE_YEAR] });
    renderApp("/leave/policy?tab=year");
    expect(await screen.findByText(/can only end at the normal end of its own leave year/)).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "End-date version 1" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/must end at the normal end of its own leave year \(31 March\)/)).toBeInTheDocument();
    expect(within(dialog).getByText(/separate approved process/)).toBeInTheDocument();
  });

  it("shows a rejected mid-year date under the date field, keeps it, and reports no success", async () => {
    server.use(signedInWithPerms(YEAR_WRITE));
    const calls = serve({ years: [ACTIVE_YEAR] });
    let attempts = 0;
    server.use(http.post("*/api/v1/leave/years/30/end-date/", () => {
      attempts += 1;
      return HttpResponse.json({ code: "validation_error", message: "Some fields are not valid.", fields: { effective_to: ["A leave-year configuration can only end on the last day of a leave year of its own pattern; for 2026-12-15 that day is 2027-03-31."] } }, { status: 400 });
    }));
    renderApp("/leave/policy?tab=year");
    await userEvent.click(await screen.findByRole("button", { name: "End-date version 1" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Last effective day/), "2026-12-15");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Mid-year attempt");
    await userEvent.click(within(dialog).getByRole("button", { name: "Set end date" }));
    expect(await within(dialog).findByText(/for 2026-12-15 that day is 2027-03-31/)).toBeInTheDocument();
    expect(attempts).toBe(1);
    expect(screen.getByRole("dialog")).toBeInTheDocument(); // not closed: nothing was done
    expect(within(dialog).getByLabelText(/Last effective day/)).toHaveValue("2026-12-15"); // the rejected date stays visible
    expect(calls).toHaveLength(0);
    expect(screen.queryByText(/Already end-dated/)).not.toBeInTheDocument();
  });

  it("names the year-end day in the draft dialog from the pattern entered, and shows a server rejection of the date", async () => {
    server.use(signedInWithPerms(YEAR_WRITE));
    const draft = year({ id: 31, version: 2, status: "DRAFT", year_start_month: 3, year_start_day: 1, year_end_month: 2, year_end_day: 28 });
    serve({ years: [draft] });
    server.use(http.patch("*/api/v1/leave/years/31/", () =>
      HttpResponse.json({ code: "validation_error", message: "Some fields are not valid.", fields: { effective_to: ["Not a year end."] } }, { status: 400 })));
    renderApp("/leave/policy?tab=year");
    await userEvent.click(await screen.findByRole("button", { name: "Edit version 2" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/\(28 February \(29 February in a leap year\)\)/)).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Effective to"), "2027-07-15");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save draft" }));
    expect(await within(dialog).findByText("Not a year end.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("leaves the leave-policy End-date dialog unchanged: no boundary rule, any date may be typed", async () => {
    server.use(signedInWithPerms(POLICY_WRITE));
    const calls = serve();
    renderApp("/leave/policy");
    const cl = await section("CL");
    await userEvent.click(await cl.findByRole("button", { name: "End-date version 1" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).queryByText(/normal end of its own leave year/)).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText(/Last effective day/), "2026-12-15");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Mid-year end of a policy");
    await userEvent.click(within(dialog).getByRole("button", { name: "Set end date" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/policies/11/end-date/", body: { effective_to: "2026-12-15", reason: "Mid-year end of a policy" } });
  });
});
