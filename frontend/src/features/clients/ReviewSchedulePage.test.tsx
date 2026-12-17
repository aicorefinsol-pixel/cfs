/** 31 Oct 2026: the RM's review schedule page. Loading, empty, error and populated states, the four
 * filters, the start / resume / view actions, who may open it, and the link from the client
 * page's "Review due" chip. The server decides every date and status; the page only shows them. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ClientDetail, PortfolioRow, ReviewScheduleRow } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const ROW = (over: Partial<ReviewScheduleRow> = {}): ReviewScheduleRow => ({
  client: 1, client_code: "CFS-00001", client_name: "Asha Verma", assigned_rm: 5, assigned_rm_name: "Ravi RM",
  last_approved_review_date: "2026-08-20", due_on: "2026-11-20", days_overdue: 0, state: "due", open_review: null,
  open_review_status: "", counts_in_current_r13_month: true, reviewed_this_month: false, allowed_action: "start", ...over,
});
const PAGE = (rows: ReviewScheduleRow[]) => ({ count: rows.length, next: null, previous: null, results: rows });

function serve(rows: ReviewScheduleRow[] | ((state: string | null) => ReviewScheduleRow[])) {
  const asked: (string | null)[] = [];
  server.use(http.get("*/api/v1/clients/review-schedule/", ({ request }) => {
    const state = new URL(request.url).searchParams.get("state");
    asked.push(state);
    return HttpResponse.json(PAGE(typeof rows === "function" ? rows(state) : rows));
  }));
  return asked;
}

describe("Review schedule page", () => {
  it("shows a loading state and then the clients with dates, status and R13 effect", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/clients/review-schedule/", async () => {
      await delay(80);
      return HttpResponse.json(PAGE([
        ROW({ client: 1, client_code: "CFS-00001", state: "overdue", due_on: "2026-07-01", days_overdue: 137, last_approved_review_date: null }),
        ROW({ client: 2, client_code: "CFS-00002", client_name: "Meera Rao", state: "due", due_on: "2026-11-20" }),
        ROW({ client: 3, client_code: "CFS-00003", client_name: "Dev Shah", state: "not_due", due_on: "2027-02-05", counts_in_current_r13_month: true, reviewed_this_month: true }),
      ]));
    }));
    renderApp("/clients/review-schedule");
    expect(await screen.findByRole("heading", { name: "Review Portfolio Summary" })).toBeInTheDocument();
    expect(await screen.findByLabelText("Loading review schedule")).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Review schedule table" });
    const first = within(table).getByRole("row", { name: "Client CFS-00001" });
    expect(first).toHaveTextContent("Never reviewed");
    expect(first).toHaveTextContent("01 Jul 2026");
    expect(first).toHaveTextContent("137");
    expect(first).toHaveTextContent("Overdue");
    expect(first).toHaveTextContent("Yes — not yet reviewed");
    const second = within(table).getByRole("row", { name: "Client CFS-00002" });
    expect(second).toHaveTextContent("20 Nov 2026");
    expect(second).toHaveTextContent("Due this month");
    expect(within(table).getByRole("row", { name: "Client CFS-00003" })).toHaveTextContent("Reviewed this month");
    expect(within(first).getByRole("link", { name: "CFS-00001" })).toHaveAttribute("href", "/clients/1");
  });

  it("shows the empty state of each filter and asks the server for that filter", async () => {
    server.use(signedInAs("Relationship Manager"));
    const asked = serve([]);
    renderApp("/clients/review-schedule");
    expect(await screen.findByText("You have no active clients yet.")).toBeInTheDocument();
    for (const [tab, state, text] of [
      ["Due", "due", "No client is due for a review this month."],
      ["Overdue", "overdue", "No client is overdue for a review."],
      ["In progress", "in_progress", "You have no review in progress."],
      ["Submitted", "submitted", "No review is waiting for approval."],
    ] as const) {
      await userEvent.click(screen.getByRole("tab", { name: tab }));
      expect(await screen.findByText(text)).toBeInTheDocument();
      await waitFor(() => expect(asked).toContain(state));
    }
    expect(asked[0]).toBeNull(); // "All" sends no filter
  });

  it("shows the server's error", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/clients/review-schedule/", () =>
      HttpResponse.json({ code: "server_error", message: "Something went wrong.", fields: {} }, { status: 500 })));
    renderApp("/clients/review-schedule");
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("offers start, resume and view according to the server, with the existing review links", async () => {
    server.use(signedInAs("Relationship Manager"));
    serve([
      ROW({ client: 1, client_code: "CFS-00001", allowed_action: "start" }),
      ROW({ client: 2, client_code: "CFS-00002", state: "in_progress", open_review: 12, open_review_status: "DRAFT", allowed_action: "resume" }),
      ROW({ client: 3, client_code: "CFS-00003", state: "submitted", open_review: 13, open_review_status: "SUBMITTED", allowed_action: "view" }),
    ]);
    renderApp("/clients/review-schedule");
    expect(await screen.findByRole("button", { name: "Start review for CFS-00001" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Resume review for CFS-00002" })).toHaveAttribute("href", "/clients/reviews/12");
    expect(screen.getByRole("link", { name: "View review for CFS-00003" })).toHaveAttribute("href", "/clients/reviews/13");
    expect(screen.getByText("Submitted — waiting for an Admin's decision")).toBeInTheDocument();
  });

  it("starts a review through the existing create call and leaves for the review page", async () => {
    server.use(signedInAs("Relationship Manager"));
    serve([ROW({ client: 1, client_code: "CFS-00001" })]);
    const posts: { path: string; body: unknown }[] = [];
    server.use(http.post("*/api/v1/clients/1/reviews/", async ({ request }) => {
      posts.push({ path: new URL(request.url).pathname, body: await request.json() });
      return HttpResponse.json({ id: 9, client: 1, client_code: "CFS-00001", status: "DRAFT" }, { status: 201 });
    }));
    server.use(http.get("*/api/v1/clients/reviews/9/", () => HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 })));
    renderApp("/clients/review-schedule");
    await userEvent.click(await screen.findByRole("button", { name: "Start review for CFS-00001" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].path).toBe("/api/v1/clients/1/reviews/");
    expect(posts[0].body).toEqual({ review_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), notes: "" });
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Review schedule" })).toBeNull());
  });

  it("is closed to a Boss and to roles without client work", async () => {
    for (const role of ["Boss", "Admin", "HR"] as const) {
      server.use(signedInAs(role));
      const { unmount } = renderApp("/clients/review-schedule");
      expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
      unmount();
    }
  });
});

describe("Link from the client page", () => {
  const OFFICIAL: PortfolioRow[] = [];
  const CLIENT = {
    id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "+919876543210", email: "", city: "Jaipur", client_type: null, potential: null,
    kyc_status: "COMPLETED", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true, onboarded_at: "2026-10-01T10:00:00Z", version: 3,
    pan: null, remarks: "", source_lead: null, allowed_actions: ["edit", "create_review"], review_due_on: "2027-01-01",
  } as unknown as ClientDetail;

  it("turns the Review due chip into a link to the schedule for an RM", async () => {
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/clients/1/", () => HttpResponse.json(CLIENT)),
      http.get("*/api/v1/clients/1/portfolio/", () => HttpResponse.json(OFFICIAL)),
      http.get("*/api/v1/clients/1/reviews/", () => HttpResponse.json([])));
    renderApp("/clients/1");
    const link = await screen.findByRole("link", { name: /Review due 2027-01-01/ });
    expect(link).toHaveAttribute("href", "/clients/review-schedule");
  });
});
