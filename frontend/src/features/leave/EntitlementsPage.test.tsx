import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { PERM } from "../../api/types";
import { server, signedInAs, signedInWithPerms } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { LeaveType } from "./api";
import type { Entitlement, EntitlementEmployee, EntitlementPreview, MyEntitlement } from "./entitlementApi";

const HR = [PERM.viewEmployeeEntitlement, PERM.enterEmployeeEntitlement];
const ADMIN = [PERM.viewEmployeeEntitlement, PERM.verifyEmployeeEntitlement];

const TYPES: LeaveType[] = [
  { id: 1, code: "CL", name: "Casual Leave", generates_balance: true, is_active: true, sort_order: 1 },
  { id: 4, code: "LWP", name: "Leave Without Pay", generates_balance: false, is_active: true, sort_order: 4 },
];

const row = (o: Partial<Entitlement>): Entitlement => ({
  id: 1, employee: 7, employee_name: "Asha Rao", employee_code: "E-7", leave_type: 1, leave_type_code: "CL", leave_type_name: "Casual Leave",
  year_start: "2027-04-01", year_end: "2028-03-31", effective_from: "2027-04-01", joining_date: "2024-01-10", kind: "ENTRY", supersedes: null,
  method: "ANNUAL_UPFRONT", days: "12.00", reason: "", evidence: "", policy_version: 3, policy_version_number: 2, policy_digest: "d".repeat(64),
  facts_digest: "f".repeat(64), status: "DRAFT", lifecycle: "AWAITING_VERIFICATION", is_current: false, effective_days: "0.00",
  created_by_name: "Hina HR", editor_names: ["Hina HR"], created_at: "2027-03-01T10:00:00+05:30", updated_at: "2027-03-01T10:00:00+05:30",
  decided_by_name: null, decided_at: null, decision_note: "", you_prepared_or_edited: false, you_are_the_employee: false, warnings: [], ...o,
});
const DRAFT = row({});
const CURRENT = row({ id: 2, employee: 8, employee_name: "Ravi Iyer", employee_code: "E-8", status: "VERIFIED", lifecycle: "CURRENT", is_current: true, effective_days: "12.00", decided_by_name: "Adi Admin" });
const SUPERSEDED = row({ id: 3, employee: 9, employee_name: "Meera Das", employee_code: "E-9", status: "VERIFIED", lifecycle: "SUPERSEDED", is_current: false, effective_days: "0.00" });
const REJECTED = row({ id: 4, employee: 10, employee_name: "Neel Roy", employee_code: "E-10", status: "REJECTED", lifecycle: "REJECTED", decision_note: "Wrong year" });

const EMPLOYEES: EntitlementEmployee[] = [
  { id: 7, full_name: "Asha Rao", employee_code: "E-7", department: "Operations", date_of_joining: "2024-01-10", blocked_reason: "", is_you: false },
  { id: 11, full_name: "Kiran Joshi", employee_code: "E-11", department: "Operations", date_of_joining: null, blocked_reason: "The official date of joining is not recorded.", is_you: false },
  { id: 12, full_name: "Hina HR", employee_code: "E-12", department: "HR", date_of_joining: "2023-01-01", blocked_reason: "", is_you: true },
];

const PREVIEW: EntitlementPreview = {
  employee: 7, employee_name: "Asha Rao", leave_type: "CL", year_start: "2027-04-01", year_end: "2028-03-31", joining_date: "2024-01-10",
  earliest_effective_from: "2027-04-01", effective_from: "2027-04-01", method: "ANNUAL_UPFRONT", derived_days: "12.00", days_entered_by_hr: false,
  reason_and_evidence_required: false, policy_version: 2, policy_digest: "d".repeat(64), warnings: [], current_entitlement: null, draft_entitlement: null,
};

interface Call { method: string; path: string; body: unknown }
function serve(opts: { rows?: Entitlement[]; preview?: EntitlementPreview | { error: object }; mine?: MyEntitlement } = {}) {
  const calls: Call[] = [];
  const record = async (request: Request): Promise<Call> => {
    const text = await request.text();
    const call = { method: request.method, path: new URL(request.url).pathname, body: text ? JSON.parse(text) : null };
    calls.push(call);
    return call;
  };
  server.use(
    http.get("*/api/v1/leave/types/", () => HttpResponse.json(TYPES)),
    http.get("*/api/v1/leave/entitlements/", () => HttpResponse.json(opts.rows ?? [DRAFT, CURRENT, SUPERSEDED, REJECTED])),
    http.get("*/api/v1/leave/entitlements/employees/", () => HttpResponse.json(EMPLOYEES)),
    http.get("*/api/v1/leave/entitlements/preview/", () => {
      const p = opts.preview ?? PREVIEW;
      return "error" in p ? HttpResponse.json(p.error, { status: 400 }) : HttpResponse.json(p);
    }),
    http.get("*/api/v1/leave/ledger/mine/", () => HttpResponse.json([])),
    http.get("*/api/v1/leave/entitlements/mine/", () => HttpResponse.json(opts.mine ?? { employee: null, as_of: "2027-06-01", leave_year: null, entitlements: [] })),
    http.get("*/api/v1/leave/entitlements/:id/history/", () => HttpResponse.json([
      { id: 1, action: "leave.entitlement_entered", actor: "Hina HR", occurred_at: "2027-03-01T10:00:00+05:30", old_value: null, new_value: {} },
    ])),
    http.post("*/api/v1/leave/entitlements/*", async ({ request }) => { await record(request); return HttpResponse.json(row({ id: 99 }), { status: 201 }); }),
    http.patch("*/api/v1/leave/entitlements/*", async ({ request }) => { await record(request); return HttpResponse.json(DRAFT); }),
    http.delete("*/api/v1/leave/entitlements/*", async ({ request }) => { await record(request); return new HttpResponse(null, { status: 204 }); }),
  );
  return calls;
}
const rowOf = async (name: RegExp) => within(await screen.findByRole("row", { name }));

describe("Leave entitlements: access", () => {
  it("shows the nav item with any entitlement permission and hides it without", async () => {
    server.use(signedInWithPerms(ADMIN));
    serve();
    const { unmount } = renderApp("/");
    expect(await screen.findByRole("link", { name: "Leave entitlements" })).toHaveAttribute("href", "/leave/entitlements");
    unmount();

    server.use(signedInAs("Employee"));
    renderApp("/");
    await screen.findByRole("link", { name: "Home" });
    expect(screen.queryByRole("link", { name: "Leave entitlements" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "My leave entitlement" })).not.toBeInTheDocument(); // not a menu item for every role
  });

  it("reaches the employee's own summary from My profile, for any signed-in user", async () => {
    server.use(signedInAs("Employee"));
    serve();
    renderApp("/profile");
    expect(await screen.findByRole("link", { name: "My leave entitlement" })).toHaveAttribute("href", "/leave/my-entitlement");
  });

  it("blocks the entitlement route for a user without an entitlement permission", async () => {
    server.use(signedInAs("Employee"));
    serve();
    renderApp("/leave/entitlements");
    expect(await screen.findByRole("heading", { name: /access/i })).toBeInTheDocument();
  });

  it("does not open the entitlement screen for a leave-configuration-only user", async () => {
    server.use(signedInWithPerms([PERM.viewLeaveConfiguration, PERM.activateLeavePolicy]));
    serve();
    renderApp("/leave/entitlements");
    expect(await screen.findByRole("heading", { name: /access/i })).toBeInTheDocument();
  });
});

describe("Leave entitlements: the list", () => {
  it("shows derived lifecycle and paid days: only the current verified entitlement counts", async () => {
    server.use(signedInWithPerms(ADMIN));
    serve();
    renderApp("/leave/entitlements");
    const draft = await rowOf(/Asha Rao \(E-7\)/);
    expect(draft.getByText("Awaiting verification")).toBeInTheDocument();
    expect(draft.getAllByText("0.00").length).toBeGreaterThan(0); // unverified = zero paid days
    const current = await rowOf(/Ravi Iyer \(E-8\)/);
    expect(current.getByText("Current")).toBeInTheDocument();
    expect(current.getAllByText("12.00").length).toBe(2); // days and paid days now
    expect((await rowOf(/Meera Das \(E-9\)/)).getByText("Superseded")).toBeInTheDocument();
    const rejected = await rowOf(/Neel Roy \(E-10\)/);
    expect(rejected.getByText("Rejected")).toBeInTheDocument();
    expect(rejected.getByText(/Wrong year/)).toBeInTheDocument();
  });

  it("gives HR entry controls only and gives Admin decision controls only", async () => {
    server.use(signedInWithPerms(HR));
    serve();
    const { unmount } = renderApp("/leave/entitlements");
    expect(await screen.findByRole("button", { name: "New entitlement" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /^Edit Asha Rao/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Correct Ravi Iyer/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Revoke Ravi Iyer/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Verify / })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Reject / })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Correct Meera Das/ })).not.toBeInTheDocument(); // superseded: not current
    unmount();

    server.use(signedInWithPerms(ADMIN));
    renderApp("/leave/entitlements");
    expect(await screen.findByRole("button", { name: /^Verify Asha Rao/ })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "New entitlement" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Edit / })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Correct / })).not.toBeInTheDocument();
  });

  it("disables Verify and Reject, and says why, for the person who prepared it and for the employee concerned", async () => {
    server.use(signedInWithPerms(ADMIN));
    serve({ rows: [row({ id: 5, you_prepared_or_edited: true }), row({ id: 6, employee_name: "Self Admin", you_are_the_employee: true })] });
    renderApp("/leave/entitlements");
    expect(await screen.findByRole("button", { name: /^Verify Asha Rao/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /^Reject Asha Rao/ })).toBeDisabled();
    expect(screen.getByText(/you prepared or edited it/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Verify Self Admin/ })).toBeDisabled();
    expect(screen.getByText(/cannot enter or decide your own entitlement/)).toBeInTheDocument();
  });

  it("shows the audit history of an entitlement", async () => {
    server.use(signedInWithPerms(ADMIN));
    serve();
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: /View history of Asha Rao CL entitlement 1/ }));
    expect(await within(await screen.findByRole("dialog")).findByText("Entered")).toBeInTheDocument();
  });
});

describe("Leave entitlements: HR entry", () => {
  async function chooseEmployeeTypeAndYear(dialog: ReturnType<typeof within>) {
    await userEvent.click(dialog.getByLabelText("Employee"));
    await userEvent.click(await screen.findByRole("option", { name: /Asha Rao/ }));
    await userEvent.click(dialog.getByLabelText("Leave type"));
    await userEvent.click(await screen.findByRole("option", { name: /CL - Casual Leave/ }));
    await userEvent.type(dialog.getByLabelText("First day of the leave year"), "2027-04-01");
  }

  it("previews an annual entitlement from the policy, offers no days field, and sends no days", async () => {
    server.use(signedInWithPerms(HR));
    const calls = serve();
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: "New entitlement" }));
    const dialog = within(await screen.findByRole("dialog"));
    await chooseEmployeeTypeAndYear(dialog);
    expect(await dialog.findByText(/Days: 12.00 \(from the policy; it cannot be changed here\)/)).toBeInTheDocument();
    expect(dialog.getByText(/Leave policy version 2 applies on that date/)).toBeInTheDocument();
    expect(dialog.queryByLabelText("Days")).not.toBeInTheDocument();
    expect(dialog.queryByLabelText("Reason")).not.toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Enter entitlement" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/entitlements/", body: { employee: 7, leave_type: "CL", year_start: "2027-04-01" } });
  });

  it("lists employees who cannot be chosen (no joining date, or yourself) as disabled with the reason", async () => {
    server.use(signedInWithPerms(HR));
    serve();
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: "New entitlement" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByLabelText("Employee"));
    const blocked = await screen.findByRole("option", { name: /Kiran Joshi/ });
    expect(blocked).toHaveAttribute("aria-disabled", "true");
    expect(within(blocked).getByText(/official date of joining is not recorded/)).toBeInTheDocument();
    const self = screen.getByRole("option", { name: /Hina HR/ });
    expect(self).toHaveAttribute("aria-disabled", "true");
    expect(within(self).getByText(/cannot enter your own entitlement/)).toBeInTheDocument();
  });

  it("asks for days, a reason and evidence for a manual entitlement and sends them", async () => {
    server.use(signedInWithPerms(HR));
    const calls = serve({ preview: { ...PREVIEW, method: "MANUAL_VERIFIED", derived_days: null, days_entered_by_hr: true, reason_and_evidence_required: true } });
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: "New entitlement" }));
    const dialog = within(await screen.findByRole("dialog"));
    await chooseEmployeeTypeAndYear(dialog);
    await userEvent.type(await dialog.findByLabelText("Days"), "9");
    await userEvent.type(dialog.getByLabelText("Reason"), "Approved carry of service");
    await userEvent.type(dialog.getByLabelText("Evidence or reference"), "HR-2027-14");
    await userEvent.click(dialog.getByRole("button", { name: "Enter entitlement" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ employee: 7, leave_type: "CL", year_start: "2027-04-01", days: "9", reason: "Approved carry of service", evidence: "HR-2027-14" });
  });

  it("shows why an entitlement cannot be prepared and keeps the button disabled", async () => {
    server.use(signedInWithPerms(HR));
    serve({ preview: { error: { code: "entitlement_joining_date_missing", message: "The official date of joining is not recorded for this employee.", fields: { employee: ["The official date of joining is not recorded for this employee."] } } } });
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: "New entitlement" }));
    const dialog = within(await screen.findByRole("dialog"));
    await chooseEmployeeTypeAndYear(dialog);
    expect((await dialog.findAllByText(/official date of joining is not recorded/)).length).toBeGreaterThan(0);
    expect(dialog.getByRole("button", { name: "Enter entitlement" })).toBeDisabled();
  });

  it("lists a server problem for a field that is not shown, by name, and keeps what was typed", async () => {
    server.use(signedInWithPerms(HR));
    serve();
    server.use(http.post("*/api/v1/leave/entitlements/", () =>
      HttpResponse.json({ code: "validation_error", message: "Some fields are not valid.", fields: { days: ["Annual and monthly values come from the leave policy."] } }, { status: 400 })));
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: "New entitlement" }));
    const dialog = within(await screen.findByRole("dialog"));
    await chooseEmployeeTypeAndYear(dialog);
    await dialog.findByText(/Days: 12.00/);
    await userEvent.click(dialog.getByRole("button", { name: "Enter entitlement" }));
    const hidden = await dialog.findByRole("list", { name: "Hidden field problems" });
    expect(within(hidden).getByText("Days: Annual and monthly values come from the leave policy.")).toBeInTheDocument();
    expect(dialog.getByLabelText("First day of the leave year")).toHaveValue("2027-04-01");
  });

  it("shows a controlled conflict from the server without a false success", async () => {
    server.use(signedInWithPerms(HR));
    serve();
    server.use(http.post("*/api/v1/leave/entitlements/", () =>
      HttpResponse.json({ code: "leave_entitlement_draft_exists", message: "An entitlement is already awaiting verification.", fields: {} }, { status: 409 })));
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: "New entitlement" }));
    const dialog = within(await screen.findByRole("dialog"));
    await chooseEmployeeTypeAndYear(dialog);
    await dialog.findByText(/Days: 12.00/);
    await userEvent.click(dialog.getByRole("button", { name: "Enter entitlement" }));
    expect(await dialog.findByText(/already awaiting verification/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("edits a manual draft sending only what changed and never an annual value", async () => {
    server.use(signedInWithPerms(HR));
    const manual = row({ id: 8, method: "MANUAL_VERIFIED", days: "9.00", reason: "Service", evidence: "HR-1" });
    const calls = serve({ rows: [manual], preview: { ...PREVIEW, method: "MANUAL_VERIFIED", derived_days: null, days_entered_by_hr: true } });
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: /^Edit Asha Rao/ }));
    const dialog = within(await screen.findByRole("dialog"));
    const days = await dialog.findByLabelText("Days");
    await userEvent.clear(days);
    await userEvent.type(days, "10");
    await userEvent.click(dialog.getByRole("button", { name: "Save draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "PATCH", path: "/api/v1/leave/entitlements/8/", body: { days: "10" } });
  });

  it("discards a draft with a reason", async () => {
    server.use(signedInWithPerms(HR));
    const calls = serve();
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: /^Discard Asha Rao/ }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Reason/), "Entered for the wrong year");
    await userEvent.click(dialog.getByRole("button", { name: "Discard draft" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "DELETE", path: "/api/v1/leave/entitlements/1/", body: { reason: "Entered for the wrong year" } });
  });
});

describe("Leave entitlements: correction and revocation", () => {
  it("starts a correction of the current entitlement with a reason, evidence and a later effective date", async () => {
    server.use(signedInWithPerms(HR));
    const calls = serve({ preview: { ...PREVIEW, employee: 8, employee_name: "Ravi Iyer", earliest_effective_from: "2027-04-01", effective_from: "2027-10-01", policy_version: 3, derived_days: "14.00" } });
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: /^Correct Ravi Iyer/ }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(await dialog.findByText(/Days: 14.00/)).toBeInTheDocument();
    expect(dialog.queryByLabelText("Days")).not.toBeInTheDocument(); // derived: HR cannot type a number
    await userEvent.type(dialog.getByLabelText("Effective from"), "2027-10-01");
    await userEvent.type(dialog.getByLabelText("Reason"), "Policy changed in October");
    await userEvent.type(dialog.getByLabelText("Evidence or reference"), "Circular 9");
    await userEvent.click(dialog.getByRole("button", { name: "Start correction" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/entitlements/2/correct/", body: { reason: "Policy changed in October", evidence: "Circular 9", effective_from: "2027-10-01" } });
  });

  it("starts a revocation with a reason and evidence", async () => {
    server.use(signedInWithPerms(HR));
    const calls = serve();
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: /^Revoke Ravi Iyer/ }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Start revocation" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason/), "Resigned before the year began");
    await userEvent.type(dialog.getByLabelText(/Evidence/), "HR-77");
    await userEvent.click(dialog.getByRole("button", { name: "Start revocation" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/entitlements/2/revoke/", body: { reason: "Resigned before the year began", evidence: "HR-77" } });
  });
});

describe("Leave entitlements: Admin verification", () => {
  it("verifies exactly the version the verifier saw (its digest) with an optional note", async () => {
    server.use(signedInWithPerms(ADMIN));
    const calls = serve();
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: /^Verify Asha Rao/ }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByText(/12.00 days/)).toBeInTheDocument();
    await userEvent.type(dialog.getByLabelText(/Note/), "Checked against the contract");
    await userEvent.click(dialog.getByRole("button", { name: "Verify" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/entitlements/1/verify/", body: { digest: "f".repeat(64), note: "Checked against the contract" } });
  });

  it("shows the server's refusal (changed, or maker-checker) and does not close or report success", async () => {
    server.use(signedInWithPerms(ADMIN));
    serve();
    server.use(http.post("*/api/v1/leave/entitlements/1/verify/", () =>
      HttpResponse.json({ code: "leave_entitlement_changed", message: "This entitlement changed after you opened it; review it again before deciding.", fields: {} }, { status: 409 })));
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: /^Verify Asha Rao/ }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("button", { name: "Verify" }));
    expect(await dialog.findByText(/changed after you opened it/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("rejects only with a reason and says an earlier verified entitlement stays current", async () => {
    server.use(signedInWithPerms(ADMIN));
    const calls = serve();
    renderApp("/leave/entitlements");
    await userEvent.click(await screen.findByRole("button", { name: /^Reject Asha Rao/ }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Reject" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason/), "Wrong policy year");
    await userEvent.click(dialog.getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toEqual({ method: "POST", path: "/api/v1/leave/entitlements/1/reject/", body: { reason: "Wrong policy year", digest: "f".repeat(64) } });
  });
});

describe("My leave entitlement", () => {
  const mine: MyEntitlement = {
    employee: { id: 7, full_name: "Asha Rao" }, as_of: "2027-10-15",
    leave_year: { state: "CONFIGURED", message: "", start: "2027-04-01", end: "2028-03-31" },
    entitlements: [
      { credited: "0.00", reserved: "0.00", consumed: "0.00", available: "0.00", leave_type: "CL", leave_type_name: "Casual Leave", verified: true, method: "MONTHLY_ACCRUAL", days: "1.50", effective_from: "2027-04-01", policy_version: 2, months_counted: 6, accrued_to_date: "9.00" },
      { credited: "0.00", reserved: "0.00", consumed: "0.00", available: "0.00", leave_type: "SL", leave_type_name: "Sick Leave", verified: false, method: "", days: "0.00", effective_from: null, policy_version: null, months_counted: null, accrued_to_date: null },
    ],
  };

  it("shows only verified entitlement, zero for a leave type without one, and complete months for accrual", async () => {
    server.use(signedInAs("Employee"));
    serve({ mine });
    renderApp("/leave/my-entitlement");
    const cl = await rowOf(/CL - Casual Leave/);
    expect(cl.getByText("Yes")).toBeInTheDocument();
    expect(cl.getByText(/9.00 days \(6 complete months\)/)).toBeInTheDocument();
    const sl = await rowOf(/SL - Sick Leave/);
    expect(sl.getByText("No")).toBeInTheDocument();
    expect(sl.getAllByText("0.00").length).toBeGreaterThan(0); // entitlement, credited, reserved ... all zero
    expect(screen.queryByText(/awaiting verification/i)).not.toBeInTheDocument();
  });

  it("says plainly when the login has no employee record", async () => {
    server.use(signedInAs("Employee"));
    serve();
    renderApp("/leave/my-entitlement");
    expect(await screen.findByText(/not linked to an employee record/)).toBeInTheDocument();
  });
});
