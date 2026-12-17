/** Package 8: declarations in the portfolio review form, the RM's portfolio-update list and detail
 * (Unable to Assess, Resume) and the Action Center card. The server decides every rule; these tests
 * check what the screens show and send. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PortfolioReviewDetail, PortfolioRow, ReviewCapabilities } from "../../api/types";
import { clientHistoryHandlers } from "../../test/clientContext";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type {
  ActionCenterPortfolioCard, PortfolioUpdate, PortfolioUpdateDetail, ReviewRedemptionState,
} from "./portfolioApi";

afterEach(() => { vi.unstubAllEnvs(); server.events.removeAllListeners(); });

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const error = (code: string, message: string, status: number, fields: Record<string, string[]> = {}) =>
  HttpResponse.json({ code, message, fields }, { status });
const ACCESS = { can_handle: false, is_rm: true, can_create: true, can_view: true };
const accessOn = http.get("*/api/v1/redemptions/access/", () => HttpResponse.json(ACCESS));

interface Seen { method: string; path: string; body: unknown }

// --- the review form ---------------------------------------------------------------------------

const NONE: ReviewCapabilities = { can_edit_draft: false, can_submit: false, can_revise: false, can_recommend: false, can_return: false, can_final_decide: false, can_accept: false };
const OFFICIAL: PortfolioRow[] = [{ metric: "AUM", label: "AUM", state: "KNOWN", amount: "1000.00", as_of_date: "2026-10-01", entered_amount: null, entered_frequency: "", recorded: true }];
const draftRevision = (number: number) => ({ id: 20 + number, number, status: "DRAFT" as const, notes: "", confirms_no_change: false, base_portfolio_version: null,
  created_by: "Ravi RM", created_at: "2026-11-20T09:00:00Z", submitted_by: "", submitted_at: null, version: 4, lines: [] });
const submittedRevision = { ...draftRevision(1), status: "SUBMITTED" as const, submitted_by: "Ravi RM", submitted_at: "2026-11-20T10:00:00Z" };
function review(over: Partial<PortfolioReviewDetail> = {}): PortfolioReviewDetail {
  return {
    id: 9, client: 1, client_code: "CFS-00001", status: "DRAFT", review_date: "2026-11-20", notes: "", submitted_at: null, decided_at: null,
    decision_remarks: "", version: 1, snapshot: [], can_decide: false, revisions_count: 1, proposer_name: "Ravi RM",
    capabilities: { ...NONE, can_edit_draft: true, can_submit: true }, official: OFFICIAL, portfolio_version: 7, stale: false,
    revisions: [draftRevision(1)], decisions: [], ...over,
  };
}
const ITEM = { id: 31, kind: "REDEMPTION_UPDATE" as const, status: "PENDING" as const, product_category: "PMS", execution_date: "2026-11-20",
  amount: "40000.00", reference: "UTR 123", declared: false, evidence_reference: "" };
const itemsState = (over: Partial<ReviewRedemptionState> = {}, item = {}): ReviewRedemptionState => ({
  review_status: "DRAFT", stage: "DRAFT", can_declare: true, items: [{ ...ITEM, ...item }], ...over });

function serveReview(body: PortfolioReviewDetail, items: () => Response | Promise<Response>, seen: Seen[] = []) {
  server.use(
    http.get("*/api/v1/clients/reviews/9/", () => HttpResponse.json(body)),
    ...clientHistoryHandlers(),
    http.get("*/api/v1/crm/flows/", () => HttpResponse.json({ code: "permission_denied", message: "No.", fields: {} }, { status: 403 })),
    http.get("*/api/v1/redemptions/reviews/9/items/", items),
    http.post("*/api/v1/redemptions/reviews/9/:action/", async ({ request }) => {
      seen.push({ method: "POST", path: new URL(request.url).pathname, body: await request.json() });
      return undefined;
    }),
  );
}

describe("Redemption items in the portfolio review form", () => {
  it("lists the eligible items with category, date, amount and reference, and sends nothing without evidence", async () => {
    const seen: Seen[] = [];
    server.use(signedInAs("Relationship Manager"));
    serveReview(review(), () => HttpResponse.json(itemsState()), seen);
    renderApp("/clients/reviews/9");
    const section = (await screen.findByRole("region", { name: "Redemption portfolio updates" }));
    expect(within(section).getByText(/₹40,000/)).toBeInTheDocument();
    expect(within(section).getByText(/PMS/)).toBeInTheDocument();
    expect(within(section).getByText(/Reference UTR 123/)).toBeInTheDocument();
    expect(within(section).getByText("Pending")).toBeInTheDocument();
    expect(within(section).getByText(/Declaring does not close anything/)).toBeInTheDocument();
    await userEvent.click(within(section).getByRole("button", { name: "Declare" }));
    expect(await within(section).findByText("The evidence reference is required.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
    expect(screen.getByRole("group", { name: "Proposal for AUM" })).toBeInTheDocument(); // the normal form is untouched
  });

  it("declares with the evidence reference and then withdraws", async () => {
    const seen: Seen[] = [];
    server.use(signedInAs("Relationship Manager"));
    serveReview(review(), () => HttpResponse.json(itemsState()), seen);
    server.use(
      http.post("*/api/v1/redemptions/reviews/9/declare/", async ({ request }) => {
        seen.push({ method: "POST", path: "declare", body: await request.json() });
        return HttpResponse.json(itemsState({}, { declared: true, evidence_reference: "Call note 21 Nov" }));
      }),
      http.post("*/api/v1/redemptions/reviews/9/withdraw/", async ({ request }) => {
        seen.push({ method: "POST", path: "withdraw", body: await request.json() });
        return HttpResponse.json(itemsState());
      }),
    );
    renderApp("/clients/reviews/9");
    const section = await screen.findByRole("region", { name: "Redemption portfolio updates" });
    await userEvent.type(within(section).getByRole("textbox", { name: /Evidence reference/ }), "Call note 21 Nov");
    await userEvent.click(within(section).getByRole("button", { name: "Declare" }));
    expect(await within(section).findByText("Declared on this round")).toBeInTheDocument();
    expect(seen[0]).toEqual({ method: "POST", path: "declare", body: { declarations: [{ item: 31, evidence_reference: "Call note 21 Nov" }] } });
    await userEvent.click(within(section).getByRole("button", { name: "Withdraw" }));
    await within(section).findByRole("button", { name: "Declare" });
    expect(seen[1]).toEqual({ method: "POST", path: "withdraw", body: { item: 31 } });
    expect(within(section).queryByText("Declared on this round")).toBeNull();
  });

  it("shows the server's conflict and field errors", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveReview(review(), () => HttpResponse.json(itemsState()));
    server.use(http.post("*/api/v1/redemptions/reviews/9/declare/", () => error("portfolio_update_invalid_state", "Item 31 is no longer pending.", 409)));
    renderApp("/clients/reviews/9");
    const section = await screen.findByRole("region", { name: "Redemption portfolio updates" });
    await userEvent.type(within(section).getByRole("textbox", { name: /Evidence reference/ }), "x");
    await userEvent.click(within(section).getByRole("button", { name: "Declare" }));
    expect(await within(section).findByText("Item 31 is no longer pending.")).toBeInTheDocument();
  });

  it("asks for fresh declarations in a correction round", async () => {
    server.use(signedInAs("Relationship Manager"));
    const second = review({ status: "RETURNED", revisions_count: 2, revisions: [submittedRevision, draftRevision(2)] });
    serveReview(second, () => HttpResponse.json(itemsState({ review_status: "RETURNED" })));
    renderApp("/clients/reviews/9");
    expect(await screen.findByText(/This is a correction round\. Declarations from the earlier round do not carry over/)).toBeInTheDocument();
  });

  it("is read-only for a reader and shows what the round declared", async () => {
    server.use(signedInAs("Admin"));
    const submitted = review({ status: "SUBMITTED", submitted_at: "2026-11-20T10:00:00Z", capabilities: NONE, revisions: [submittedRevision] });
    serveReview(submitted, () => HttpResponse.json(itemsState({ review_status: "SUBMITTED", stage: "SUBMITTED", can_declare: false },
      { declared: true, evidence_reference: "Call note 21 Nov" })));
    renderApp("/clients/reviews/9");
    const section = await screen.findByRole("region", { name: "Redemption portfolio updates" });
    expect(within(section).getByText("Evidence: Call note 21 Nov")).toBeInTheDocument();
    expect(within(section).queryByRole("button")).toBeNull();
    expect(within(section).queryByRole("textbox")).toBeNull();
  });

  it("shows nothing while the module is off", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveReview(review(), () => error("not_found", "Not found.", 404));
    renderApp("/clients/reviews/9");
    await screen.findByRole("group", { name: "Proposal for AUM" });
    expect(screen.queryByRole("region", { name: "Redemption portfolio updates" })).toBeNull();
  });
});

// --- the list and detail -----------------------------------------------------------------------

const UPDATE: PortfolioUpdate = {
  id: 7, kind: "REDEMPTION_UPDATE", status: "OPEN", client: { id: 3, code: "CFS-00003", name: "Asha Verma" }, responsible_rm: { name: "Ravi RM" },
  pending_items: 2, covered_items: 0, outstanding_amount: "70000.00", next_followup_on: null, unable_reason: "", opened_at: "2026-11-20T05:00:00Z",
  closed_at: null, version: 3, anchor_date: "2026-11-20", business_days_elapsed: 4, stage_due: "reminder", stage_due_number: 1,
  last_stage: "fu:2026-11-20", last_stage_at: null, no_recipient: false, overdue: true,
};
const DETAIL: PortfolioUpdateDetail = {
  ...UPDATE, can_mark_unable: true, can_resume: false,
  items: [{ id: 31, kind: "REDEMPTION_UPDATE", status: "PENDING", request: 5, execution: 9, reference: "UTR 123", amount: "40000.00", execution_date: "2026-11-20",
    product_category: "PMS", verified_at: "2026-11-20T05:00:00Z", frozen_rm_name: "Ravi RM", covered_at: null, voided_at: null, void_reason: "" }],
  events: [
    { id: 1, action: "pu.opened", stage_key: "", from_status: "", to_status: "OPEN", reason: "", reference: "", actor_name: "System", outcome: null, created_at: "2026-11-20T05:00:00Z" },
    { id: 2, action: "pu.responsibility_transferred", stage_key: "", from_status: "", to_status: "", reason: "", reference: "", actor_name: "Admin Asha",
      outcome: { from_rm_name: "Ravi RM", to_rm_name: "Rita RM" }, created_at: "2026-11-21T05:00:00Z" },
  ],
};

describe("Portfolio updates list", () => {
  it("shows the RM's outstanding updates with the reminder state", async () => {
    const seen: string[] = [];
    server.use(signedInAs("Relationship Manager"), accessOn,
      http.get("*/api/v1/portfolio-updates/", ({ request }) => { seen.push(new URL(request.url).search); return HttpResponse.json(page([UPDATE, { ...UPDATE, id: 8, no_recipient: true, overdue: false, kind: "CORRECTION" }])); }));
    renderApp("/portfolio-updates");
    expect(await screen.findAllByText("CFS-00003 · Asha Verma")).toHaveLength(2);
    expect(screen.getByRole("link", { name: "Portfolio updates" })).toBeInTheDocument();
    expect(screen.getByText("Overdue")).toBeInTheDocument();
    expect(screen.getByText("No recipient")).toBeInTheDocument();
    expect(screen.getByText("Correction")).toBeInTheDocument();
    expect(screen.getAllByText(/₹70,000/)).toHaveLength(2);
    expect(seen[0]).toContain("open=1");
  });

  it("shows empty, error and module-off states", async () => {
    server.use(signedInAs("Relationship Manager"), accessOn, http.get("*/api/v1/portfolio-updates/", () => HttpResponse.json(page([]))));
    renderApp("/portfolio-updates");
    expect(await screen.findByText("No portfolio updates match.")).toBeInTheDocument();
  });

  it("says when the module is off", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/portfolio-updates/", () => error("not_found", "Not found.", 404)));
    renderApp("/portfolio-updates");
    expect(await screen.findByText("Portfolio updates are not available.")).toBeInTheDocument();
  });

  it("offers a retry after a server error", async () => {
    let fail = true;
    server.use(signedInAs("Relationship Manager"), accessOn,
      http.get("*/api/v1/portfolio-updates/", () => (fail ? error("server_error", "Could not load.", 500) : HttpResponse.json(page([UPDATE])))));
    renderApp("/portfolio-updates");
    expect(await screen.findByText("Could not load.")).toBeInTheDocument();
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("CFS-00003 · Asha Verma")).toBeInTheDocument();
  });
});

describe("Portfolio update detail", () => {
  function show(detail: PortfolioUpdateDetail, seen: Seen[] = []) {
    server.use(signedInAs("Relationship Manager"), accessOn,
      http.get("*/api/v1/portfolio-updates/7/", () => HttpResponse.json(detail)),
      http.post("*/api/v1/portfolio-updates/7/:action/", async ({ request }) => {
        seen.push({ method: "POST", path: new URL(request.url).pathname, body: await request.json() });
        return undefined;
      }));
    renderApp("/portfolio-updates/7");
  }

  it("shows the items and the safe history, with names and no ids", async () => {
    show(DETAIL);
    expect(await screen.findByText("UTR 123")).toBeInTheDocument();
    expect(screen.getByText("Portfolio update opened")).toBeInTheDocument();
    expect(screen.getByText("Responsibility moved")).toBeInTheDocument();
    expect(screen.getByText("Ravi RM → Rita RM")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Unable to assess" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resume assessment" })).toBeNull();
  });

  it("marks unable with a reason and a follow-up date, sends the version, and shows the server's field error", async () => {
    const seen: Seen[] = [];
    show(DETAIL, seen);
    server.use(http.post("*/api/v1/portfolio-updates/7/unable/", async ({ request }) => {
      const body = await request.json() as { next_followup_on: string };
      seen.push({ method: "POST", path: "unable", body });
      return body.next_followup_on === "2027-06-01"
        ? error("validation_error", "Invalid input.", 400, { next_followup_on: ["The follow-up cannot be more than 30 days away."] })
        : HttpResponse.json({ ...UPDATE, status: "UNABLE", next_followup_on: "2026-11-27" });
    }));
    await userEvent.click(await screen.findByRole("button", { name: "Unable to assess" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText("Reason is required.")).toBeInTheDocument();
    expect(within(dialog).getByText("Next follow-up date is required.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "Client abroad");
    await userEvent.type(within(dialog).getByLabelText(/Next follow-up date/), "2027-06-01");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText("The follow-up cannot be more than 30 days away.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ reason: "Client abroad", next_followup_on: "2027-06-01", version: 3 });
  });

  it("explains a stale version with a reload offer", async () => {
    show(DETAIL);
    server.use(http.post("*/api/v1/portfolio-updates/7/unable/", () => error("version_conflict", "This portfolio update changed since you opened it.", 409)));
    await userEvent.click(await screen.findByRole("button", { name: "Unable to assess" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "Client abroad");
    await userEvent.type(within(dialog).getByLabelText(/Next follow-up date/), "2026-11-27");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText("This portfolio update changed since you opened it.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Reload the latest version" })).toBeInTheDocument();
  });

  it("resumes an assessment and shows the earlier reason while unable", async () => {
    const seen: Seen[] = [];
    show({ ...DETAIL, status: "UNABLE", can_mark_unable: false, can_resume: true, unable_reason: "Client abroad", next_followup_on: "2026-11-27" }, seen);
    expect(await screen.findByText(/Unable to assess: Client abroad\./)).toBeInTheDocument();
    server.use(http.post("*/api/v1/portfolio-updates/7/resume/", async ({ request }) => {
      seen.push({ method: "POST", path: "resume", body: await request.json() });
      return HttpResponse.json({ ...UPDATE, status: "OPEN" });
    }));
    await userEvent.click(screen.getByRole("button", { name: "Resume assessment" }));
    await vi.waitFor(() => expect(seen.some((s) => s.path === "resume")).toBe(true));
    expect(seen.find((s) => s.path === "resume")?.body).toEqual({ version: 3 });
  });

  it("gives a reader no actions and a 404 the not-found message", async () => {
    show({ ...DETAIL, can_mark_unable: false, can_resume: false });
    await screen.findByText("UTR 123");
    expect(screen.queryByRole("button", { name: "Unable to assess" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Resume assessment" })).toBeNull();
  });

  it("shows the not-found state", async () => {
    server.use(signedInAs("Relationship Manager"), accessOn, http.get("*/api/v1/portfolio-updates/7/", () => error("not_found", "Not found.", 404)));
    renderApp("/portfolio-updates/7");
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
  });
});

// --- the Action Center card --------------------------------------------------------------------

const EMPTY_FIRST = { limit_seconds: 7200, counts: { total: 0, due: 0, overdue: 0 }, results: [] };
const COUNTS = { total: 0, completed: 0, pending: 0, overdue: 0, completed_late: 0 };
const WORK = { date: "2026-11-20", responsibilities: COUNTS, tasks: COUNTS };
const CARD: ActionCenterPortfolioCard = {
  counts: { total: 2, overdue: 1, unable: 1, no_recipient: 1 },
  results: [
    { id: 7, kind: "REDEMPTION_UPDATE", status: "OPEN", client: { id: 3, code: "CFS-00003", name: "Asha Verma" }, pending_items: 2, outstanding_amount: "70000.00",
      oldest_outstanding_since: "2026-11-20", next_followup_on: null, business_days_elapsed: 4, stage_due: "reminder", last_stage: "", overdue: true, no_recipient: true },
    { id: 8, kind: "CORRECTION", status: "UNABLE", client: { id: 4, code: "CFS-00004", name: "Meera Shah" }, pending_items: 1, outstanding_amount: "5000.00",
      oldest_outstanding_since: "2026-11-21", next_followup_on: "2026-11-30", business_days_elapsed: 1, stage_due: null, last_stage: "", overdue: false, no_recipient: false },
  ],
};

describe("Action Center portfolio-update card", () => {
  function home(cardHandler: Parameters<typeof http.get>[1], access = accessOn) {
    vi.stubEnv("VITE_ACTION_CENTER", "true");
    server.use(signedInAs("Relationship Manager"), access,
      http.get("*/api/v1/action-center/awaiting-first-call/", () => HttpResponse.json(EMPTY_FIRST)),
      http.get("*/api/v1/action-center/my-work/", () => HttpResponse.json(WORK)),
      http.get("*/api/v1/action-center/portfolio-updates/", cardHandler));
    renderApp("/");
  }

  it("shows the outstanding updates, overdue, the stage, the recipient warning and a link to the detail", async () => {
    home(() => HttpResponse.json(CARD));
    const card = (await screen.findByRole("heading", { name: "Portfolio updates after redemptions" })).closest("section") as HTMLElement;
    expect(await within(card).findByText("2 outstanding")).toBeInTheDocument();
    expect(within(card).getAllByText(/1 overdue/).length).toBeGreaterThan(0);
    expect(within(card).getByText("1 unable to assess")).toBeInTheDocument();
    expect(within(card).getByText("1 with no reminder recipient")).toBeInTheDocument();
    expect(within(card).getByText(/reminder due/)).toBeInTheDocument();
    expect(within(card).getAllByRole("link", { name: "Open" })[0]).toHaveAttribute("href", "/portfolio-updates/7");
  });

  it("says when nothing is outstanding", async () => {
    home(() => HttpResponse.json({ counts: { total: 0, overdue: 0, unable: 0, no_recipient: 0 }, results: [] }));
    expect(await screen.findByText("No portfolio update is outstanding.")).toBeInTheDocument();
  });

  it("stays hidden while the redemption module or the Action Center card is off", async () => {
    home(() => error("not_found", "Not found.", 404));
    await screen.findByRole("heading", { name: /Welcome/ });
    await new Promise((r) => setTimeout(r, 100));
    expect(screen.queryByRole("heading", { name: "Portfolio updates after redemptions" })).toBeNull();
  });

  it("sends no card request while the redemption module is off", async () => {
    const urls: string[] = [];
    server.events.on("request:start", ({ request }) => { if (request.url.includes("/action-center/portfolio-updates/")) urls.push(request.url); });
    home(() => HttpResponse.json(CARD), http.get("*/api/v1/redemptions/access/", () => error("not_found", "Not found.", 404)));
    await screen.findByRole("heading", { name: /Welcome/ });
    await new Promise((r) => setTimeout(r, 100));
    expect(urls).toEqual([]);
  });
});
