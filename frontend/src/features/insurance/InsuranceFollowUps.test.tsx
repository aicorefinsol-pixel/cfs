import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { makeMe, server } from "../../test/server";
import { renderApp } from "../../test/utils";
import { capture, page, qualified, type Captured } from "./clientPolicy.fixtures";
import { linkTo, type FollowUpRow } from "./InsuranceFollowUpsPage";

// 4 Nov 2026 (correction 2): one Insurance Follow-ups screen over prospect, client call and
// renewal follow-ups, read from GET /insurance/follow-ups/overview/.

function row(overrides: Partial<FollowUpRow>): FollowUpRow {
  return {
    id: "PROSPECT_FOLLOW_UP-1", source: "PROSPECT", source_label: "Prospect", record_type: "PROSPECT_FOLLOW_UP",
    record_label: "Scheduled prospect follow-up", record_id: 1, due_on: "2026-11-08", due_at: "2026-11-08T03:30:00Z",
    state: "OPEN", state_label: "Open", state_detail: null, timing: "OVERDUE", timing_label: "Overdue", actionable: true,
    name: "Anita Prospect", reference: "IP-000001", link: { kind: "prospect", id: 4 }, contact_person: null,
    context_at: null, outcome_label: null, notes: "", assigned_to_name: "Rita Renewals", policy_number: null,
    insurer: null, renewal_due_date: null, case_status_label: null, ...overrides,
  };
}

const PROSPECT = row({});
const CALL = row({
  id: "CLIENT_CALL-5", source: "CLIENT_CALL", source_label: "Client call", record_type: "CLIENT_CALL",
  record_label: "Next follow-up noted on a client call (information only)", record_id: 5, due_on: "2026-11-10",
  due_at: null, timing: "TODAY", timing_label: "Due today", actionable: false, name: "Kavita Sharma", reference: null,
  link: { kind: "client", id: 9 }, contact_person: "Mr Sharma", context_at: "2026-11-05T05:30:00Z",
  outcome_label: "Call back requested", notes: "Call after Diwali.", assigned_to_name: "Asha Verma",
});
const RENEWAL = row({
  id: "RENEWAL_FOLLOW_UP-8", source: "RENEWAL", source_label: "Renewal", record_type: "RENEWAL_FOLLOW_UP",
  record_label: "Renewal follow-up", record_id: 8, due_on: "2026-11-12", due_at: null, timing: "UPCOMING",
  timing_label: "Upcoming", actionable: false, name: "Rohit Verma", reference: "RN-77", link: { kind: "renewal_case", id: 3 },
  policy_number: "RN-77", insurer: "Star Health", renewal_due_date: "2026-11-30", case_status_label: "Pending",
  notes: "Share the quote.",
});

function overview(rows: FollowUpRow[], seen: Captured[] = []) {
  const record = capture(seen);
  return [
    qualified(),
    http.get("*/api/v1/insurance/follow-ups/overview/", async (info) => { await record(info); return HttpResponse.json(page(rows)); }),
  ];
}

describe("Insurance Follow-ups: one view over three sources", () => {
  it("shows every source with its label, details and a link to the original record", async () => {
    server.use(...overview([PROSPECT, CALL, RENEWAL]));
    renderApp("/insurance/follow-ups");
    expect(await screen.findByRole("heading", { name: "Insurance Follow-ups" })).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Insurance follow-ups" });
    await within(table).findByText("Rohit Verma");
    const rows = within(table).getAllByRole("row");
    // Server order is kept: overdue, today, upcoming.
    expect(rows[1]).toHaveTextContent("Prospect");
    expect(rows[1]).toHaveTextContent("Overdue");
    expect(rows[1]).toHaveTextContent("Anita Prospect");
    expect(rows[1]).toHaveTextContent("IP-000001");
    expect(rows[2]).toHaveTextContent("Client call");
    expect(rows[2]).toHaveTextContent("Due today");
    expect(rows[2]).toHaveTextContent("Contact person: Mr Sharma");
    expect(rows[2]).toHaveTextContent("Outcome: Call back requested");
    expect(rows[2]).toHaveTextContent("Call after Diwali.");
    expect(rows[2]).toHaveTextContent("information only");
    expect(rows[3]).toHaveTextContent("Renewal");
    expect(rows[3]).toHaveTextContent("Policy RN-77 · Star Health");
    expect(rows[3]).toHaveTextContent("Renewal due 30 Nov 2026 · Case: Pending");
    expect(within(table).getByRole("link", { name: "Open prospect: Anita Prospect" })).toHaveAttribute("href", "/insurance/prospects/4");
    expect(within(table).getByRole("link", { name: "Open client call history: Kavita Sharma" })).toHaveAttribute("href", "/insurance/clients/9");
    expect(within(table).getByRole("link", { name: "Open renewal case: Rohit Verma" })).toHaveAttribute("href", "/insurance/renewals/cases/3");
    expect(screen.getByText(/no task or reminder is created from them/)).toBeInTheDocument();
  });

  it("offers Complete and Cancel only on scheduled prospect follow-ups", async () => {
    server.use(...overview([PROSPECT, CALL, RENEWAL]));
    renderApp("/insurance/follow-ups");
    const table = await screen.findByRole("table", { name: "Insurance follow-ups" });
    await within(table).findByText("Rohit Verma");
    expect(within(table).getAllByRole("button", { name: /^Complete follow-up of/ })).toHaveLength(1);
    expect(within(table).getByRole("button", { name: "Complete follow-up of Anita Prospect" })).toBeInTheDocument();
    expect(within(table).queryByRole("button", { name: /Kavita Sharma|Rohit Verma/ })).toBeNull();
  });

  it("sends the source, status and date filters to the server (default: open follow-ups)", async () => {
    const seen: Captured[] = [];
    server.use(...overview([PROSPECT], seen));
    renderApp("/insurance/follow-ups");
    await screen.findByRole("table", { name: "Insurance follow-ups" });
    await waitFor(() => expect(seen.length).toBeGreaterThan(0));
    expect(seen.at(-1)!.url.searchParams.get("status")).toBe("open");
    expect(seen.at(-1)!.url.searchParams.get("source")).toBe("all");

    await userEvent.click(screen.getByRole("combobox", { name: "Source" }));
    await userEvent.click(await screen.findByRole("option", { name: "Client call" }));
    await userEvent.click(screen.getByRole("combobox", { name: "Status" }));
    await userEvent.click(await screen.findByRole("option", { name: "Overdue" }));
    const from = screen.getByLabelText("From date");
    await userEvent.type(from, "2026-11-01");
    const to = screen.getByLabelText("To date");
    await userEvent.type(to, "2026-11-30");
    await waitFor(() => {
      const q = seen.at(-1)!.url.searchParams;
      expect(q.get("source")).toBe("client_call");
      expect(q.get("status")).toBe("overdue");
      expect(q.get("date_from")).toBe("2026-11-01");
      expect(q.get("date_to")).toBe("2026-11-30");
    });
  });

  it("completes a prospect follow-up through the existing endpoint", async () => {
    const seen: Captured[] = [];
    server.use(...overview([PROSPECT]));
    server.use(http.post("*/api/v1/insurance/follow-ups/1/complete/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ id: 1 });
    }));
    renderApp("/insurance/follow-ups");
    await userEvent.click(await screen.findByRole("button", { name: "Complete follow-up of Anita Prospect" }));
    const dialog = await screen.findByRole("dialog", { name: "Complete follow-up — Anita Prospect" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Save completion" }));
    expect(await within(dialog).findByText("Enter the contact date and time and the notes.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
    await userEvent.type(within(dialog).getByLabelText(/^Contact notes/), "Spoke to the client.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save completion" }));
    expect(await screen.findByText("Follow-up completed.")).toBeInTheDocument();
    expect(seen[0].body).toMatchObject({ mode: "CALL", outcome: "CONNECTED", notes: "Spoke to the client.", next_followup_at: null });
  });

  it("cancels a prospect follow-up only after confirmation", async () => {
    const seen: Captured[] = [];
    server.use(...overview([PROSPECT]));
    server.use(http.post("*/api/v1/insurance/follow-ups/1/cancel/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ id: 1 });
    }));
    renderApp("/insurance/follow-ups");
    await userEvent.click(await screen.findByRole("button", { name: "Cancel follow-up of Anita Prospect" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel follow-up" });
    expect(seen).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel follow-up" }));
    expect(await screen.findByText("Follow-up cancelled.")).toBeInTheDocument();
    expect(seen).toHaveLength(1);
  });

  it("shows an empty state when nothing matches", async () => {
    server.use(...overview([]));
    renderApp("/insurance/follow-ups");
    expect(await screen.findByText("No follow-ups match these filters.")).toBeInTheDocument();
  });

  it("is refused without Insurance access", async () => {
    server.use(http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee"))));
    renderApp("/insurance/follow-ups");
    expect(await screen.findByText(/don't have access/i)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Insurance Follow-ups" })).toBeNull();
  });

  it("links each record kind to its own screen", () => {
    expect(linkTo(PROSPECT)).toBe("/insurance/prospects/4");
    expect(linkTo(CALL)).toBe("/insurance/clients/9");
    expect(linkTo(RENEWAL)).toBe("/insurance/renewals/cases/3");
  });
});

describe("Insurance Follow-ups: CFS Lead follow-ups (linked view of the one lead record)", () => {
  const LEAD = row({
    id: "LEAD_FOLLOW_UP-21", source: "CFS_LEAD", source_label: "CFS Lead", record_type: "LEAD_FOLLOW_UP",
    record_label: "CFS Lead follow-up", record_id: 21, due_on: "2026-11-09", due_at: "2026-11-09T05:00:00Z",
    actionable: false, name: "Meera Kapoor", reference: "LD-000042", link: { kind: "lead", id: 42 }, notes: "Call back",
  });

  it("lists the lead follow-up with its lead reference and opens the lead workspace, not an Insurance copy", async () => {
    server.use(...overview([LEAD]));
    renderApp("/insurance/follow-ups");
    const table = await screen.findByRole("table", { name: "Insurance follow-ups" });
    await within(table).findByText("Meera Kapoor");
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("CFS Lead");
    expect(rows[1]).toHaveTextContent("LD-000042");
    expect(rows[1]).toHaveTextContent("Meera Kapoor");
    expect(within(rows[1]).queryByRole("button", { name: /Complete|Cancel/ })).not.toBeInTheDocument();
    expect(linkTo(LEAD)).toBe("/business-leads/42");
  });

  it("offers CFS Lead as a source filter", async () => {
    const seen: Captured[] = [];
    server.use(...overview([LEAD], seen));
    renderApp("/insurance/follow-ups");
    await screen.findByRole("table", { name: "Insurance follow-ups" });
    await userEvent.click(screen.getByLabelText("Source"));
    expect(await screen.findByRole("option", { name: "CFS Lead" })).toBeInTheDocument();
  });
});
