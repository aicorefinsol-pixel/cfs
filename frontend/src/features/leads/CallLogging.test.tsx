import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { FollowupQueue, LeadCallHistory, LeadDetail, MyLead } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const CALL: LeadCallHistory = {
  id: 1, called_at: "2026-10-15T04:30:00Z", logged_at: "2026-10-15T04:31:00Z", outcome: "CONNECTED_INTERESTED",
  outcome_label: "Connected - interested", notes: "Wants SIP details", next_followup_at: "2026-10-16T05:00:00Z", logged_by: "Ravi RM",
};
const MINE: MyLead = { insurance_type: null, insurance_type_details: "", id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur",
  product_interest: "", stage: "ASSIGNED", assigned_at: "2026-10-13T05:00:00Z", call_history: [], next_followup_at: null };
const item = (id: number, name: string, at: string) => ({ lead_id: id, ref: `L-00000${id}`, name, phone: "9000000000", city: "", call_id: id,
  next_followup_at: at, last_outcome: "BUSY_CALL_BACK" as const, last_outcome_label: "Busy / call back" });
const QUEUE: FollowupQueue = {
  as_of: "2026-10-15T05:00:00Z", counts: { overdue: 1, today: 1, upcoming: 1 },
  overdue: [item(3, "Overdue Olga", "2026-10-14T05:00:00Z")], today: [item(4, "Today Tara", "2026-10-15T09:00:00Z")],
  upcoming: [item(5, "Later Lata", "2026-10-20T05:00:00Z")],
};
const emptyQueue: FollowupQueue = { as_of: QUEUE.as_of, counts: { overdue: 0, today: 0, upcoming: 0 }, overdue: [], today: [], upcoming: [] };
const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });

describe("RM call logging", () => {
  it("shows the empty state, logs a call with an explicit IST offset, and refreshes the history", async () => {
    let sent: Record<string, unknown> | null = null;
    let detail: MyLead = MINE;
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(detail)),
      http.post("*/api/v1/my-leads/7/calls/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        detail = { ...MINE, call_history: [CALL], next_followup_at: CALL.next_followup_at };
        return HttpResponse.json(CALL, { status: 201 });
      }),
    );
    renderApp("/my-leads/7");
    expect(await screen.findByText("No calls recorded yet.")).toBeInTheDocument();
    expect(screen.queryByText(/not enabled/i)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("combobox", { name: /Outcome/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Connected - interested" }));
    await userEvent.type(screen.getByLabelText("Notes"), "Wants SIP details");
    await userEvent.type(screen.getByLabelText("Next follow-up (IST)"), "2026-10-16T10:30");
    await userEvent.click(screen.getByRole("button", { name: "Save call" }));
    await waitFor(() => expect(sent).toEqual({ outcome: "CONNECTED_INTERESTED", notes: "Wants SIP details", next_followup_at: "2026-10-16T10:30:00+05:30" }));
    const list = await screen.findByRole("list", { name: "Call history" });
    expect(within(list).getByText("Connected - interested")).toBeInTheDocument();
    expect(within(list).getByText(/Logged by Ravi RM/)).toBeInTheDocument();
    expect(within(list).getByText("Wants SIP details")).toBeInTheDocument();
    expect(sent).not.toHaveProperty("logged_by");
  });

  it("shows server validation errors next to the field and keeps what was typed", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(MINE)),
      http.post("*/api/v1/my-leads/7/calls/", () => HttpResponse.json(
        { code: "validation_error", message: "Please correct the highlighted fields.", fields: { next_followup_at: ["The next follow-up must be in the future."] } }, { status: 400 })),
    );
    renderApp("/my-leads/7");
    await userEvent.click(await screen.findByRole("combobox", { name: /Outcome/ }));
    await userEvent.click(await screen.findByRole("option", { name: "No answer" }));
    await userEvent.type(screen.getByLabelText("Notes"), "rang twice");
    await userEvent.type(screen.getByLabelText("Next follow-up (IST)"), "2020-01-01T10:00");
    await userEvent.click(screen.getByRole("button", { name: "Save call" }));
    expect(await screen.findByText("The next follow-up must be in the future.")).toBeInTheDocument();
    expect(screen.getByLabelText("Notes")).toHaveValue("rang twice");
  });

  it("shows a server error (for example a lead reassigned meanwhile) as an alert", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(MINE)),
      http.post("*/api/v1/my-leads/7/calls/", () => HttpResponse.json(
        { code: "version_conflict", message: "This lead was changed by someone else. Reload and try again.", fields: {} }, { status: 409 })),
    );
    renderApp("/my-leads/7");
    await userEvent.click(await screen.findByRole("combobox", { name: /Outcome/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Wrong number" }));
    await userEvent.click(screen.getByRole("button", { name: "Save call" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("changed by someone else");
  });

  it("does not allow saving until an outcome is chosen", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(MINE)));
    renderApp("/my-leads/7");
    expect(await screen.findByRole("button", { name: "Save call" })).toBeDisabled();
  });

  it("shows a 404 for a lead that is not theirs", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/99/", () => HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 })));
    renderApp("/my-leads/99");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not found.");
    expect(screen.queryByRole("button", { name: "Save call" })).not.toBeInTheDocument();
  });
});

describe("RM follow-up queue", () => {
  const withLeads = () => http.get("*/api/v1/my-leads/", () => HttpResponse.json(page([MINE])));
  it("renders Due today, Overdue and Upcoming with links to the lead", async () => {
    server.use(signedInAs("Relationship Manager"), withLeads(), http.get("*/api/v1/my-leads/follow-ups/", () => HttpResponse.json(QUEUE)),
      http.get("*/api/v1/my-leads/4/", () => HttpResponse.json({ ...MINE, id: 4, ref: "L-000004", name: "Today Tara" })));
    renderApp("/my-leads");
    const today = await screen.findByRole("region", { name: "Due today" });
    expect(within(today).getByText(/Today Tara/)).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Overdue" })).getByText(/Overdue Olga/)).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Upcoming" })).getByText(/Later Lata/)).toBeInTheDocument();
    expect(screen.getByText("Due today (1)")).toBeInTheDocument();
    await userEvent.click(within(today).getByRole("button", { name: "Open L-000004" }));
    expect(await screen.findByRole("heading", { name: /L-000004 · Today Tara/ })).toBeInTheDocument();
  });

  it("shows empty messages for each section", async () => {
    server.use(signedInAs("Relationship Manager"), withLeads(), http.get("*/api/v1/my-leads/follow-ups/", () => HttpResponse.json(emptyQueue)));
    renderApp("/my-leads");
    expect(await screen.findByText("No overdue follow-ups.")).toBeInTheDocument();
    expect(screen.getByText("Nothing else is due today.")).toBeInTheDocument();
    expect(screen.getByText("No upcoming follow-ups.")).toBeInTheDocument();
  });

  it("shows an error when the queue cannot load, while the lead list still works", async () => {
    server.use(signedInAs("Relationship Manager"), withLeads(),
      http.get("*/api/v1/my-leads/follow-ups/", () => HttpResponse.json({ code: "server_error", message: "Server unavailable.", fields: {} }, { status: 500 })));
    renderApp("/my-leads");
    expect(await screen.findByText("Server unavailable.")).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "My leads" })).toBeInTheDocument();
  });
});

describe("Marketing / Admin call history", () => {
  const DETAIL: LeadDetail = { insurance_type: null, insurance_type_details: "",
    id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur", product_interest: "", stage: "ASSIGNED",
    assigned_rm: 5, assigned_rm_name: "Ravi RM", rm_inactive_reason: null, version: 2, created_at: "2026-10-13T05:00:00Z",
    marketing_remarks: "", assigned_at: "2026-10-13T05:00:00Z", events: [], assignments: [], call_history: [CALL], next_followup_at: CALL.next_followup_at,
  };
  it("shows history read-only (no call form) to Admin", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/leads/7/", () => HttpResponse.json(DETAIL)));
    renderApp("/leads/7");
    expect(await screen.findByText("Wants SIP details")).toBeInTheDocument();
    expect(screen.getByText(/Logged by Ravi RM/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save call" })).not.toBeInTheDocument();
  });
});
