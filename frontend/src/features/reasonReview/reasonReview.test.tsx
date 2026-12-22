import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { ReviewQueue, ReviewRow } from "./api";

const row = (over: Partial<ReviewRow>): ReviewRow => ({
  ref: "LEAD_SLA:1", source: "CFS_LEADS", source_id: 1, employee: { id: 1, name: "Ravi RM", department: "Operations" }, related: "L-1 · Sharma",
  stage_label: "First Touch", original_due_at: "2026-12-10T05:00:00Z", completed_at: null, overdue_seconds: 7200, reason: "Client unreachable",
  reason_submitted_at: "2026-12-11T05:00:00Z", review_status: "PENDING_REVIEW", reviewed_by: null, reviewed_at: null, admin_comment: "", ...over,
});
const ROWS = [
  row({}),
  row({ ref: "LEAD_SLA:2", source: "INSURANCE_LEADS", related: "L-2 · Gupta" }),
  row({ ref: "LEAD_SLA:3", source: "LOAN_LEADS", related: "L-3 · Jain" }),
  row({ ref: "HIRING:4", source: "HR_HIRING", related: "HR-REQ-00004 · Senior RM", stage_label: "Hiring requirement (7 working days)" }),
];
const queue = (over: Partial<ReviewQueue> = {}): ReviewQueue => ({ count: 4, page: 1, page_size: 20, results: ROWS, can_review: true, read_only: false, ...over });

describe("SLA reason review center", () => {
  it("lists all four sources with the review columns", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/reason-review/", () => HttpResponse.json(queue())));
    renderApp("/reason-review");
    const table = await screen.findByRole("table", { name: "Overdue reasons" });
    const text = table.textContent ?? "";
    for (const s of ["CFS Pipeline", "Insurance Leads", "Loan Leads", "HR Hiring"]) expect(text).toContain(s);
    for (const h of ["Employee", "SLA stage", "Original due", "Overdue", "Reason", "Status", "Reviewer"]) expect(within(table).getByRole("columnheader", { name: h })).toBeInTheDocument();
  });
  it("the source filter is sent to the server", async () => {
    const seen: string[] = [];
    server.use(signedInAs("Admin"), http.get("*/api/v1/reason-review/", ({ request }) => { seen.push(new URL(request.url).searchParams.get("source") ?? ""); return HttpResponse.json(queue()); }));
    renderApp("/reason-review");
    await screen.findByRole("table", { name: "Overdue reasons" });
    await userEvent.click(screen.getByLabelText("Source"));
    await userEvent.click(await screen.findByRole("option", { name: "HR Hiring" }));
    await waitFor(() => expect(seen).toContain("HR_HIRING"));
  });
  it("Admin rejects with a comment through the review endpoint", async () => {
    let sent: unknown = null;
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/reason-review/", () => HttpResponse.json(queue())),
      http.get("*/api/v1/reason-review/HIRING%3A4/", () => HttpResponse.json({ ...ROWS[3], log: [], can_review: true })),
      http.post("*/api/v1/reason-review/HIRING%3A4/review/", async ({ request }) => { sent = await request.json(); return HttpResponse.json({ ...ROWS[3], log: [], can_review: true }); }),
    );
    renderApp("/reason-review");
    const table = await screen.findByRole("table", { name: "Overdue reasons" });
    const hiring = within(table).getByText("HR-REQ-00004 · Senior RM").closest("tr")!;
    await userEvent.click(within(hiring).getByRole("button", { name: "Review" }));
    const reject = await screen.findByRole("button", { name: "Reject" });
    expect(reject).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Comment/), "Not enough detail");
    await userEvent.click(reject);
    await waitFor(() => expect(sent).toEqual({ decision: "REJECT", comment: "Not enough detail" }));
  });
  it("Boss gets a read-only view with no action buttons", async () => {
    server.use(
      signedInAs("Boss"),
      http.get("*/api/v1/reason-review/", () => HttpResponse.json(queue({ can_review: false, read_only: true }))),
      http.get("*/api/v1/reason-review/HIRING%3A4/", () => HttpResponse.json({ ...ROWS[3], log: [], can_review: false })),
    );
    renderApp("/reason-review");
    expect(await screen.findByText(/Read-only\. Only Admin can accept, reject or ask for clarification\./)).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Overdue reasons" });
    await userEvent.click(within(within(table).getByText("HR-REQ-00004 · Senior RM").closest("tr")!).getByRole("button", { name: "Open" }));
    await screen.findByRole("button", { name: "Close" });
    expect(screen.queryByRole("button", { name: /^(Accept|Reject|Request clarification)$/ })).not.toBeInTheDocument();
  });
  it("HR sees an empty state when nothing of theirs is overdue", async () => {
    server.use(signedInAs("HR"), http.get("*/api/v1/reason-review/", () => HttpResponse.json(queue({ count: 0, results: [], can_review: false, read_only: true }))));
    renderApp("/reason-review");
    expect(await screen.findByText("No overdue cases match.")).toBeInTheDocument();
  });
});
