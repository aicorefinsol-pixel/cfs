import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { LeaveType } from "./api";
import type { Escalation, MyRequest, RequestAccess, ReviewRequest, ReviewRow } from "./requestApi";

const NONE: RequestAccess = {
  enabled: true, can_submit: false, can_review: false, can_view_all: false, can_revoke: false,
  can_view_escalations: false, can_resolve_escalations: false, can_configure_reminders: false, reminder_mode: null,
};
const EMPLOYEE: RequestAccess = { ...NONE, can_submit: true };
const HR: RequestAccess = { ...NONE, can_submit: true, can_review: true };
const ADMIN: RequestAccess = { ...NONE, can_view_all: true, can_revoke: true, can_view_escalations: true, can_resolve_escalations: true, can_configure_reminders: true, reminder_mode: "ALL_DAYS" };

const TYPES: LeaveType[] = [
  { id: 1, code: "CL", name: "Casual Leave", generates_balance: true, is_active: true, sort_order: 1 },
  { id: 4, code: "LWP", name: "Leave Without Pay", generates_balance: false, is_active: true, sort_order: 4 },
];

const MINE = { id: 11, status: "SUBMITTED", version: 3, leave_type_code: "CL", leave_type_name: "Casual Leave", first_date: "2027-06-14", last_date: "2027-06-15", total_days: "2.00", notice_class: "NORMAL", submitted_at: "2027-06-01T10:00:00+05:30" };
// the server never sends the private fields; the extras here prove the screen would not show them anyway
const MY_DETAIL = {
  ...MINE, charged_days: "2.00", reason: "Family function", evidence: "", decided_at: null, decision_reason: "", withdrawn_at: null,
  days_detail: [
    { id: 1, leave_date: "2027-06-14", slot: "FULL", days: "1.00", charge_days: "1.00", status: "REQUESTED", release_reason: "", release_evidence: "SECRET-EVIDENCE" },
    { id: 2, leave_date: "2027-06-15", slot: "FIRST_HALF", days: "0.50", charge_days: "0.50", status: "RELEASED", release_reason: "Client deadline" },
  ],
  events: [{ id: 1, event_type: "SUBMITTED", from_status: "", to_status: "SUBMITTED", occurred_at: "2027-06-01T10:00:00+05:30", reason: "" }],
  reviewer_note: "SECRET-NOTE", policy_digest: "d".repeat(64), category_flags: ["hr_source_mismatch"],
} as unknown as MyRequest;

const ROW: ReviewRow = {
  id: 21, status: "SUBMITTED", version: 5, employee: 7, employee_name: "Asha Rao", employee_code: "E-7", leave_type_code: "CL", leave_type_name: "Casual Leave",
  first_date: "2027-06-14", last_date: "2027-06-16", total_days: "3.00", charged_days: "3.00", notice_class: "SHORT_NOTICE", applicant_category: "HR",
  category_flags: ["hr_source_mismatch"], submitted_at: "2027-06-12T10:00:00+05:30", beyond_leaving_date: true, can_decide: true,
};
const DETAIL = (o: Partial<ReviewRequest> = {}): ReviewRequest => ({
  ...ROW, reason: "Urgent", evidence: "Doc-1", reviewer_note: "Looks fine", decision_reason: "", decided_by: null, decided_by_name: null, decided_at: null,
  notice_settings: {}, notice_policy_digest: "n".repeat(64), open_escalation: null,
  days_detail: [
    { id: 31, leave_date: "2027-06-14", slot: "FULL", days: "1.00", day_kind: "WORKING_DAY", charge_days: "1.00", status: "REQUESTED", year_start: "2027-04-01", year_end: "2028-03-31", policy_version: 2, policy_version_number: 2, policy_digest: "p".repeat(64), reserve_entry: null, consume_entry: null, release_entry: null, taken_at: null, released_at: null, release_reason: "", release_evidence: "" },
  ],
  events: [{ id: 1, event_type: "SUBMITTED", from_status: "", to_status: "SUBMITTED", actor: 7, actor_name: "Asha Rao", occurred_at: "2027-06-12T10:00:00+05:30", reason: "", detail: {} }],
  ...o,
});
const APPROVED = DETAIL({
  status: "APPROVED", can_decide: false, beyond_leaving_date: false, category_flags: [],
  days_detail: [{ ...DETAIL().days_detail[0], status: "RESERVED", reserve_entry: 5 }],
});
const ESC: Escalation = { id: 41, request_id: 21, status: "OPEN", reason_code: "NO_ELIGIBLE_REVIEWER", opened_at: "2027-06-12T10:00:00+05:30", resolved_at: null, resolution: "", resolution_note: "", resolved_by_name: null, employee_name: "Bo Boss", applicant_category: "BOSS", leave_type_code: "CL", first_date: "2027-06-14", last_date: "2027-06-14", request_status: "SUBMITTED" };

interface Call { method: string; path: string; body: Record<string, unknown> | null }
function serve(access: RequestAccess | "off", o: { detail?: ReviewRequest; post?: (path: string) => Response | undefined; mine?: unknown[]; review?: ReviewRow[] } = {}) {
  const calls: Call[] = [];
  const log = async (request: Request) => {
    const text = await request.text();
    const call = { method: request.method, path: new URL(request.url).pathname.replace("/api/v1/leave", ""), body: text ? JSON.parse(text) : null };
    calls.push(call);
    return call;
  };
  server.use(
    http.get("*/api/v1/leave/requests/access/", () => access === "off" ? HttpResponse.json({ code: "x", message: "Not found.", fields: {} }, { status: 404 }) : HttpResponse.json(access)),
    http.get("*/api/v1/leave/types/", () => HttpResponse.json(TYPES)),
    http.get("*/api/v1/leave/requests/", () => HttpResponse.json(o.mine ?? [MINE])),
    http.get("*/api/v1/leave/requests/mine/:id/", () => HttpResponse.json(MY_DETAIL)),
    http.get("*/api/v1/leave/requests/review/", () => HttpResponse.json(o.review ?? [ROW])),
    http.get("*/api/v1/leave/requests/all/", () => HttpResponse.json([{ ...ROW, can_decide: false }])),
    http.get("*/api/v1/leave/requests/settings/", () => HttpResponse.json({ reminder_mode: "ALL_DAYS" })),
    http.get("*/api/v1/leave/requests/:id/", () => HttpResponse.json(o.detail ?? DETAIL())),
    http.get("*/api/v1/leave/escalations/", () => HttpResponse.json([ESC])),
    http.post("*/api/v1/leave/*", async ({ request }) => {
      const call = await log(request);
      const early = o.post?.(call.path);
      if (early) return early;
      return call.path === "/requests/" ? HttpResponse.json(MY_DETAIL, { status: 201 }) : HttpResponse.json(DETAIL());
    }),
    http.put("*/api/v1/leave/requests/settings/", async ({ request }) => { const c = await log(request); return HttpResponse.json(c.body); }),
  );
  return calls;
}
const fail = (status: number, code: string, message: string) => HttpResponse.json({ code, message, fields: {} }, { status });

describe("Leave requests: the module switch and the menu", () => {
  it("is invisible while the module is off", async () => {
    server.use(signedInAs("HR"));
    serve("off");
    const { unmount } = renderApp("/");
    await screen.findByRole("link", { name: "Home" });
    expect(screen.queryByRole("link", { name: "My leave" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Leave review" })).not.toBeInTheDocument();
    unmount();
    renderApp("/leave/my-leave");
    expect(await screen.findByRole("heading", { name: /not available/i })).toBeInTheDocument();
  });

  it("shows only the entries the access answer allows, whatever the role is called", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE);
    const first = renderApp("/");
    expect(await screen.findByRole("link", { name: "My leave" })).toHaveAttribute("href", "/leave/my-leave");
    expect(screen.queryByRole("link", { name: "Leave review" })).not.toBeInTheDocument();
    first.unmount();
    server.use(signedInAs("Employee"));
    serve(ADMIN);
    renderApp("/");
    expect(await screen.findByRole("link", { name: "Leave review" })).toHaveAttribute("href", "/leave/review");
    expect(screen.queryByRole("link", { name: "My leave" })).not.toBeInTheDocument();
  });

  it("gives someone with no authority neither page", async () => {
    server.use(signedInAs("Employee"));
    serve(NONE);
    const first = renderApp("/leave/review");
    expect(await screen.findByRole("heading", { name: /no leave review authority/i })).toBeInTheDocument();
    first.unmount();
    renderApp("/leave/my-leave");
    expect(await screen.findByRole("heading", { name: /cannot submit/i })).toBeInTheDocument();
  });
});

describe("My leave", () => {
  it("lists my requests with their status", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE);
    renderApp("/leave/my-leave");
    const row = within(await screen.findByRole("row", { name: "Request 11" }));
    expect(row.getByText("Waiting for review")).toBeInTheDocument();
    expect(row.getByText("2027-06-14 to 2027-06-15")).toBeInTheDocument();
  });

  it("keeps ONE key across a refused attempt and a retry, and shows the server's reason", async () => {
    server.use(signedInAs("Employee"));
    let attempts = 0;
    const calls = serve(EMPLOYEE, { post: (path) => (path === "/requests/" && ++attempts === 1 ? fail(409, "leave_request_overlap", "The employee already has leave on one of these dates or half-day slots.") : undefined) });
    renderApp("/leave/my-leave");
    await userEvent.click(await screen.findByRole("button", { name: "New request" }));
    await userEvent.click(screen.getByLabelText(/^Leave type/));
    await userEvent.click(await screen.findByRole("option", { name: /CL - Casual Leave/ }));
    fireEvent.change(screen.getByLabelText(/^Date 1/), { target: { value: "2027-06-14" } });
    await userEvent.click(screen.getByLabelText(/^Part of day 1/));
    await userEvent.click(await screen.findByRole("option", { name: "First half" }));
    await userEvent.type(screen.getByLabelText("Reason"), "Family");
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));
    expect(await screen.findByText(/already has leave on one of these dates/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));
    await waitFor(() => expect(calls.filter((c) => c.path === "/requests/")).toHaveLength(2));
    const [one, two] = calls.filter((c) => c.path === "/requests/");
    expect(one.body?.client_key).toBeTruthy();
    expect(two.body?.client_key).toBe(one.body?.client_key);
    expect(two.body).toMatchObject({ leave_type: "CL", days: [{ date: "2027-06-14", slot: "FIRST_HALF" }], reason: "Family" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New leave request" })).not.toBeInTheDocument());
  });

  it("needs a leave type and a date before it can be submitted", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE);
    renderApp("/leave/my-leave");
    await userEvent.click(await screen.findByRole("button", { name: "New request" }));
    expect(screen.getByRole("button", { name: "Submit request" })).toBeDisabled();
  });

  it("shows the server's rule text for a refused date", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE, { post: () => HttpResponse.json({ code: "leave_date_not_eligible", message: "2027-06-13 is not a working day.", fields: { days: ["2027-06-13 is not a working day (weekly off); leave cannot be requested for it."] } }, { status: 400 }) });
    renderApp("/leave/my-leave");
    await userEvent.click(await screen.findByRole("button", { name: "New request" }));
    await userEvent.click(screen.getByLabelText(/^Leave type/));
    await userEvent.click(await screen.findByRole("option", { name: /CL - Casual Leave/ }));
    fireEvent.change(screen.getByLabelText(/^Date 1/), { target: { value: "2027-06-13" } });
    await userEvent.click(screen.getByRole("button", { name: "Submit request" }));
    expect(await screen.findByText(/leave cannot be requested for it/)).toBeInTheDocument();
  });

  it("never shows a reviewer note, revocation evidence, a digest or a category flag", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE);
    renderApp("/leave/my-leave");
    await userEvent.click(await screen.findByRole("button", { name: "Open request 11" }));
    const dialog = within(await screen.findByRole("dialog", { name: /Leave request 11/ }));
    expect(await dialog.findByText(/Revoked: Client deadline/)).toBeInTheDocument(); // the reason IS theirs to read
    const text = document.body.textContent ?? "";
    for (const secret of ["SECRET-NOTE", "SECRET-EVIDENCE", "d".repeat(64), "hr_source_mismatch"]) expect(text).not.toContain(secret);
  });

  it("withdraws a submitted request with its version", async () => {
    server.use(signedInAs("Employee"));
    const calls = serve(EMPLOYEE);
    renderApp("/leave/my-leave");
    await userEvent.click(await screen.findByRole("button", { name: "Open request 11" }));
    await userEvent.click(await screen.findByRole("button", { name: "Withdraw request" }));
    await waitFor(() => expect(calls).toContainEqual({ method: "POST", path: "/requests/11/withdraw/", body: { version: 3 } }));
  });
});

async function openRow(id = 21) {
  await userEvent.click(await screen.findByRole("button", { name: `Open request ${id}` }));
  return within(await screen.findByRole("dialog", { name: new RegExp(`Leave request ${id}$`) }));
}

describe("Leave review: the queue and the decision", () => {
  it("shows the applicant's category, the notice class and every warning", async () => {
    server.use(signedInAs("HR"));
    serve(HR);
    renderApp("/leave/review");
    const row = within(await screen.findByRole("row", { name: /Request 21 of Asha Rao/ }));
    expect(row.getByText("HR employee")).toBeInTheDocument();
    expect(row.getByText("Short notice")).toBeInTheDocument();
    expect(row.getByText("After last working day")).toBeInTheDocument();
    expect(row.getByText("Classification flag")).toBeInTheDocument();
    const dialog = await openRow();
    expect(dialog.getByText(/cannot be approved/)).toBeInTheDocument();
    expect(dialog.getByText("Reviewer note: Looks fine")).toBeInTheDocument();
    expect(dialog.getByText(/Notice policy digest n{64}/)).toBeInTheDocument();
  });

  it("approves with the version it showed", async () => {
    server.use(signedInAs("HR"));
    const calls = serve(HR);
    renderApp("/leave/review");
    const dialog = await openRow();
    await userEvent.click(dialog.getByRole("button", { name: "Approve" }));
    await userEvent.click(dialog.getByRole("button", { name: "Confirm approval" }));
    await waitFor(() => expect(calls).toContainEqual({ method: "POST", path: "/requests/21/approve/", body: { version: 5, note: "" } }));
  });

  it("will not reject without a reason", async () => {
    server.use(signedInAs("HR"));
    const calls = serve(HR);
    renderApp("/leave/review");
    const dialog = await openRow();
    await userEvent.click(dialog.getByRole("button", { name: "Reject" }));
    expect(dialog.getByRole("button", { name: "Confirm rejection" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason for rejecting/), "Team cover needed");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm rejection" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/requests/21/reject/" && c.body?.reason === "Team cover needed")).toBe(true));
  });

  it("explains a request that changed and offers to reload it", async () => {
    server.use(signedInAs("HR"));
    serve(HR, { post: () => fail(409, "leave_request_stale", "This request changed since you opened it; reload it and try again.") });
    renderApp("/leave/review");
    const dialog = await openRow();
    await userEvent.click(dialog.getByRole("button", { name: "Approve" }));
    await userEvent.click(dialog.getByRole("button", { name: "Confirm approval" }));
    expect(await dialog.findByRole("button", { name: "Reload the request" })).toBeInTheDocument();
    expect(dialog.getAllByText(/changed since you opened it/).length).toBeGreaterThan(0);
  });

  it("shows the balance refusal as the server worded it and leaves the request pending", async () => {
    server.use(signedInAs("HR"));
    serve(HR, { post: () => fail(409, "leave_request_insufficient_balance", "The employee's available leave balance no longer covers this request. Nothing was reserved and the request stays pending.") });
    renderApp("/leave/review");
    const dialog = await openRow();
    await userEvent.click(dialog.getByRole("button", { name: "Approve" }));
    await userEvent.click(dialog.getByRole("button", { name: "Confirm approval" }));
    expect(await dialog.findByText(/Nothing was reserved and the request stays pending/)).toBeInTheDocument();
    expect(dialog.getByText("Waiting for review")).toBeInTheDocument();
  });

  it("shows the after-leaving-date refusal", async () => {
    server.use(signedInAs("HR"));
    serve(HR, { post: () => fail(409, "leave_request_after_leaving_date", "A requested date is after the employee's official last working day, so the whole request cannot be approved.") });
    renderApp("/leave/review");
    const dialog = await openRow();
    await userEvent.click(dialog.getByRole("button", { name: "Approve" }));
    await userEvent.click(dialog.getByRole("button", { name: "Confirm approval" }));
    expect(await dialog.findByText(/official last working day/)).toBeInTheDocument();
  });
});

describe("Leave review: revoke, viewers, tabs", () => {
  it("revokes only with a reason and evidence, and can name the days", async () => {
    server.use(signedInAs("Admin"));
    const calls = serve(ADMIN, { detail: APPROVED });
    renderApp("/leave/review");
    const dialog = await openRow();
    expect(dialog.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Revoke approved leave" }));
    const confirm = dialog.getByRole("button", { name: "Confirm revocation" });
    expect(confirm).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason for revoking/), "Client deadline");
    expect(confirm).toBeDisabled(); // evidence is required too
    await userEvent.type(dialog.getByLabelText(/Supporting evidence/), "REF-9");
    await userEvent.click(dialog.getByRole("checkbox", { name: "Revoke 2027-06-14" }));
    await userEvent.click(confirm);
    await waitFor(() => expect(calls).toContainEqual({ method: "POST", path: "/requests/21/revoke/", body: { version: 5, reason: "Client deadline", evidence: "REF-9", days: [31] } }));
  });

  it("gives a read-only viewer no decision buttons", async () => {
    server.use(signedInAs("Admin"));
    serve({ ...NONE, can_view_all: true }, { detail: DETAIL({ can_decide: false }) }); // the server says: not yours to decide
    renderApp("/leave/review");
    const dialog = await openRow();
    for (const name of ["Approve", "Reject", "Revoke approved leave"]) expect(dialog.queryByRole("button", { name })).not.toBeInTheDocument();
  });

  it("offers only the tabs the access answer allows", async () => {
    server.use(signedInAs("Admin"));
    serve({ ...NONE, can_view_all: true });
    renderApp("/leave/review");
    expect(await screen.findByRole("tab", { name: "All requests" })).toBeInTheDocument();
    for (const name of ["Pending my review", "Escalations", "Settings"]) expect(screen.queryByRole("tab", { name })).not.toBeInTheDocument();
  });

  it("lists escalations, says resolving never approves, and needs a note", async () => {
    server.use(signedInAs("Admin"));
    const calls = serve(ADMIN);
    renderApp("/leave/review");
    await userEvent.click(await screen.findByRole("tab", { name: "Escalations" }));
    expect(await screen.findByText(/never approves or rejects the request/)).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Resolve escalation 41" }));
    const dialog = within(await screen.findByRole("dialog", { name: /Resolve escalation/ }));
    expect(dialog.getByText(/does not approve the request/)).toBeInTheDocument();
    expect(dialog.getByRole("button", { name: "Record as resolved" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/What was done/), "Asked the owner to name a reviewer");
    await userEvent.click(dialog.getByRole("button", { name: "Record as resolved" }));
    await waitFor(() => expect(calls).toContainEqual({ method: "POST", path: "/escalations/41/resolve/", body: { note: "Asked the owner to name a reviewer" } }));
  });

  it("shows no Resolve button to someone who may only view escalations", async () => {
    server.use(signedInAs("Admin"));
    serve({ ...NONE, can_view_escalations: true });
    renderApp("/leave/review");
    expect(await screen.findByRole("row", { name: "Escalation 41" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Resolve escalation/ })).not.toBeInTheDocument();
  });

  it("changes the reminder calendar", async () => {
    server.use(signedInAs("Admin"));
    const calls = serve(ADMIN);
    renderApp("/leave/review");
    await userEvent.click(await screen.findByRole("tab", { name: "Settings" }));
    expect(await screen.findByRole("radio", { name: /Every calendar day/ })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: "Working days only" }));
    await waitFor(() => expect(calls).toContainEqual({ method: "PUT", path: "/requests/settings/", body: { reminder_mode: "WORKING_DAYS" } }));
  });
});

// `own` is the server's leave_request_own; left out, the payload is the older shape without it
const NOTE = (kind: string, leaveRequest: number | null, own?: boolean) => ({
  id: 900, kind, title: `Leave notice ${kind}`, body: "x", task: null, task_reference: null, leave_request: leaveRequest,
  created_at: "2027-06-12T10:00:00+05:30", read_at: null, email_status: "NOT_REQUIRED",
  ...(own === undefined ? {} : { leave_request_own: own }),
});
const notify = (n: ReturnType<typeof NOTE>) =>
  server.use(
    http.get("*/api/v1/notifications/", () => HttpResponse.json({ count: 1, next: null, previous: null, results: [n] })),
    http.post("*/api/v1/notifications/:id/read/", () => HttpResponse.json({})),
  );

describe("Leave notifications open the associated request", () => {
  it("opens my own request from ?request= on My leave", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE);
    renderApp("/leave/my-leave?request=11");
    expect(await screen.findByRole("dialog", { name: /Leave request 11$/ })).toBeInTheDocument();
  });

  it("opens the decision dialog from ?request= on Leave review, whichever tab is shown", async () => {
    server.use(signedInAs("HR"));
    serve(HR);
    renderApp("/leave/review?request=21");
    expect(await screen.findByRole("dialog", { name: /Leave request 21$/ })).toBeInTheDocument();
  });

  it("takes an employee's decision notification to that request", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE);
    notify(NOTE("LEAVE_DECISION", 11));
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));
    await userEvent.click(await screen.findByText("Leave notice LEAVE_DECISION"));
    expect(await screen.findByRole("dialog", { name: /Leave request 11$/ })).toBeInTheDocument();
  });

  it("takes a reviewer's alert to the request awaiting review", async () => {
    server.use(signedInAs("HR"));
    serve(HR);
    notify(NOTE("LEAVE_REQUEST", 21));
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));
    await userEvent.click(await screen.findByText("Leave notice LEAVE_REQUEST"));
    expect(await screen.findByRole("dialog", { name: /Leave request 21$/ })).toBeInTheDocument();
  });

  it("takes an employee's own submission confirmation to My leave, never to Leave review", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE);
    notify(NOTE("LEAVE_REQUEST", 11, true)); // "Your leave request 11 was submitted"
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));
    await userEvent.click(await screen.findByText("Leave notice LEAVE_REQUEST"));
    const dialog = await screen.findByRole("dialog", { name: /Leave request 11$/ });
    // the open dialog hides the page behind it from queries, so close it and look at the page itself
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("region", { name: "My leave" })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: /my leave requests/i })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Leave review" })).not.toBeInTheDocument();
    expect(screen.queryByText(/no leave review authority/i)).not.toBeInTheDocument();
  });

  it("keeps a reviewer's alert about someone else's request on Leave review", async () => {
    server.use(signedInAs("HR"));
    serve(HR);
    notify(NOTE("LEAVE_REQUEST", 21, false));
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));
    await userEvent.click(await screen.findByText("Leave notice LEAVE_REQUEST"));
    const dialog = await screen.findByRole("dialog", { name: /Leave request 21$/ });
    // close the dialog so the page behind it can be queried, then check which page that is
    await userEvent.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("region", { name: "Leave review" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "My leave" })).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: /my leave requests/i })).not.toBeInTheDocument();
  });

  it("falls back to the page when a notification carries no request", async () => {
    server.use(signedInAs("Employee"));
    serve(EMPLOYEE);
    notify(NOTE("LEAVE_DECISION", null));
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Notifications/ }));
    await userEvent.click(await screen.findByText("Leave notice LEAVE_DECISION"));
    expect(await screen.findByRole("table", { name: /my leave requests/i })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: /Leave request/ })).not.toBeInTheDocument();
  });
});

describe("The designated revoker (view all + revoke)", () => {
  const REVOKER: RequestAccess = { ...NONE, can_view_all: true, can_revoke: true };

  it("sees the requests and the revoke action only", async () => {
    server.use(signedInAs("Admin"));
    serve(REVOKER, { detail: APPROVED });
    renderApp("/leave/review");
    expect(await screen.findByRole("tab", { name: "All requests" })).toBeInTheDocument();
    for (const other of [/Pending my review/, /Escalations/, /Settings/]) {
      expect(screen.queryByRole("tab", { name: other })).not.toBeInTheDocument();
    }
    const dialog = await openRow();
    expect(dialog.getByRole("button", { name: "Revoke approved leave" })).toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: /Reject/ })).not.toBeInTheDocument();
  });

  it("shows nothing of the escalations or the reminder calendar", async () => {
    server.use(signedInAs("Admin"));
    serve(REVOKER, { detail: APPROVED });
    renderApp("/leave/review");
    await screen.findByRole("tab", { name: "All requests" });
    expect(screen.queryByText(/never approves/)).not.toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: /Working days only/ })).not.toBeInTheDocument();
  });
});
