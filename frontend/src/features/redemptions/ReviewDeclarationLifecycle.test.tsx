/** The redemption declarations follow the review's life without a page reload: editable while the
 * round is a draft, read-only (evidence still shown) the moment it is submitted, and editable again
 * only on the new draft that a correction starts. The server's answer drives every state. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { PortfolioReviewDetail, PortfolioRow, ReviewCapabilities } from "../../api/types";
import { clientHistoryHandlers } from "../../test/clientContext";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { ReviewRedemptionState } from "./portfolioApi";

type Phase = "draft" | "submitted" | "returned" | "correction";

const NONE: ReviewCapabilities = { can_edit_draft: false, can_submit: false, can_revise: false, can_recommend: false, can_return: false, can_final_decide: false, can_accept: false };
const OFFICIAL: PortfolioRow[] = [{ metric: "AUM", label: "AUM", state: "KNOWN", amount: "1000.00", as_of_date: "2026-10-01", entered_amount: null, entered_frequency: "", recorded: true }];
const REVISION = (number: number, status: "DRAFT" | "SUBMITTED") => ({
  id: 20 + number, number, status, notes: "", confirms_no_change: false, base_portfolio_version: null, created_by: "Ravi RM",
  created_at: "2026-11-20T09:00:00Z", submitted_by: status === "SUBMITTED" ? "Ravi RM" : "", submitted_at: status === "SUBMITTED" ? "2026-11-20T10:00:00Z" : null,
  version: 4, lines: [], summary: null, // `summary` present = the Summary workflow payload
});
const ITEM = { id: 31, kind: "REDEMPTION_UPDATE" as const, status: "PENDING" as const, product_category: "PMS", execution_date: "2026-11-20", amount: "40000.00", reference: "UTR 123" };
const EVIDENCE = "Call note 21 Nov";

function review(phase: Phase): PortfolioReviewDetail {
  const base = {
    id: 9, client: 1, client_code: "CFS-00001", review_date: "2026-11-20", notes: "", decided_at: null, decision_remarks: "", version: 1, snapshot: [],
    can_decide: false, revisions_count: 1, proposer_name: "Ravi RM", official: OFFICIAL, portfolio_version: 7, stale: false, decisions: [],
  };
  if (phase === "draft") return { ...base, status: "DRAFT", submitted_at: null, capabilities: { ...NONE, can_edit_draft: true, can_submit: true }, revisions: [REVISION(1, "DRAFT")] };
  if (phase === "submitted") return { ...base, status: "SUBMITTED", submitted_at: "2026-11-20T10:00:00Z", capabilities: NONE, revisions: [REVISION(1, "SUBMITTED")] };
  if (phase === "returned") return { ...base, status: "RETURNED", submitted_at: "2026-11-20T10:00:00Z", revisions_count: 1, capabilities: { ...NONE, can_revise: true }, revisions: [REVISION(1, "SUBMITTED")] };
  return { ...base, status: "RETURNED", submitted_at: "2026-11-20T10:00:00Z", revisions_count: 2, capabilities: { ...NONE, can_edit_draft: true, can_submit: true },
    revisions: [REVISION(1, "SUBMITTED"), REVISION(2, "DRAFT")] };
}

/** What the server answers for the items, per phase: the declaration belongs to one round. */
function items(phase: Phase, declared: boolean): ReviewRedemptionState {
  const row = (isDeclared: boolean) => ({ ...ITEM, declared: isDeclared, evidence_reference: isDeclared ? EVIDENCE : "" });
  if (phase === "draft") return { review_status: "DRAFT", stage: "DRAFT", can_declare: true, items: [row(declared)] };
  if (phase === "submitted") return { review_status: "SUBMITTED", stage: "SUBMITTED", can_declare: false, items: [row(true)] };
  if (phase === "returned") return { review_status: "RETURNED", stage: "SUBMITTED", can_declare: false, items: [row(true)] };
  return { review_status: "RETURNED", stage: "DRAFT", can_declare: true, items: [row(false)] }; // a fresh round: nothing declared
}

function serve(start: Phase, startDeclared = true) {
  const state = { phase: start, declared: startDeclared, itemCalls: 0, writes: [] as string[] };
  server.use(
    signedInAs("Relationship Manager"),
    ...clientHistoryHandlers(),
    http.get("*/api/v1/crm/flows/", () => HttpResponse.json({ code: "permission_denied", message: "No.", fields: {} }, { status: 403 })),
    http.get("*/api/v1/clients/reviews/9/", () => HttpResponse.json(review(state.phase))),
    http.get("*/api/v1/redemptions/reviews/9/items/", () => { state.itemCalls += 1; return HttpResponse.json(items(state.phase, state.declared)); }),
    http.put("*/api/v1/clients/reviews/9/draft/", () => { state.writes.push("draft"); return HttpResponse.json(review(state.phase)); }),
    // 19 Dec 2026: the proposer now submits a summary (Date - As of, Reason, Attachment)
    http.post("*/api/v1/clients/reviews/9/submit-summary/", () => { state.writes.push("submit"); state.phase = "submitted"; return HttpResponse.json(review("submitted")); }),
    http.post("*/api/v1/clients/reviews/9/submit/", () => { state.writes.push("submit"); state.phase = "submitted"; return HttpResponse.json(review("submitted")); }),
    http.post("*/api/v1/clients/reviews/9/revise/", () => { state.writes.push("revise"); state.phase = "correction"; return HttpResponse.json(review("correction")); }),
  );
  return state;
}

const section = () => screen.findByRole("region", { name: "Redemption portfolio updates" });

describe("redemption declarations through the life of a review", () => {
  it("offers the declaration controls while the round is a draft", async () => {
    serve("draft");
    renderApp("/clients/reviews/9");
    const region = await section();
    expect(within(region).getByRole("button", { name: "Update declaration" })).toBeInTheDocument();
    expect(within(region).getByRole("button", { name: "Withdraw" })).toBeInTheDocument();
    expect(within(region).getByRole("textbox", { name: /Evidence reference/ })).toHaveValue(EVIDENCE);
  });

  it("makes them unavailable the moment the review is submitted, without a reload, and keeps the evidence", async () => {
    const server_ = serve("draft");
    renderApp("/clients/reviews/9");
    const region = await section();
    expect(within(region).getByRole("button", { name: "Withdraw" })).toBeInTheDocument();
    const callsBefore = server_.itemCalls;
    await userEvent.click(screen.getByRole("checkbox", { name: /Nothing changes/ }));
    // 19 Dec 2026: the proposer's draft is Date - As of, Reason and an Attachment
    await userEvent.type(screen.getByLabelText(/^Reason/), "Statement received");
    await userEvent.upload(screen.getByLabelText("Attachment"), new File(["x"], "cas.pdf", { type: "application/pdf" }));
    await userEvent.click(screen.getByRole("button", { name: "Submit to the Admin…" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Submit this proposal?" })).getByRole("button", { name: "Submit" }));
    // no page reload: the open screen refetches the items and shows the read-only state
    expect(await within(region).findByText(`Evidence: ${EVIDENCE}`)).toBeInTheDocument();
    expect(within(region).queryByRole("button", { name: "Update declaration" })).toBeNull();
    expect(within(region).queryByRole("button", { name: "Withdraw" })).toBeNull();
    expect(within(region).queryByRole("button", { name: "Declare" })).toBeNull();
    expect(within(region).queryByRole("textbox")).toBeNull();
    expect(within(region).getByText(/The redemptions this round declares, with the evidence given/)).toBeInTheDocument();
    expect(server_.itemCalls).toBeGreaterThan(callsBefore);
    expect(server_.writes).toEqual(["submit"]); // 19 Dec 2026: the summary is submitted in one step (no separate draft save)
  });

  it("allows fresh declarations only on the new draft that a correction starts", async () => {
    const state = serve("returned");
    renderApp("/clients/reviews/9");
    const region = await section();
    // returned: the earlier round stays read-only, with its evidence
    expect(await within(region).findByText(`Evidence: ${EVIDENCE}`)).toBeInTheDocument();
    expect(within(region).queryByRole("button", { name: "Declare" })).toBeNull();
    await userEvent.click(await screen.findByRole("button", { name: "Start a correction" }));
    // the new round: nothing is carried over, and declaring is possible again
    expect(await within(region).findByRole("button", { name: "Declare" })).toBeInTheDocument();
    expect(within(region).getByText(/This is a correction round\. Declarations from the earlier round do not carry over/)).toBeInTheDocument();
    expect(within(region).getByRole("textbox", { name: /Evidence reference/ })).toHaveValue("");
    expect(within(region).queryByText(`Evidence: ${EVIDENCE}`)).toBeNull();
    expect(state.writes).toEqual(["revise"]);
  });
});
