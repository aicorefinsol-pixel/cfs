/** Single-Admin workflow (31 Oct 2026): the portfolio review screens. The proposer drafts per-metric
 * changes with reasons and submits; an Admin (never a Boss) accepts it (disabled when stale) or
 * returns it for changes with a reason and metric-wise suggestions. There is no Recommend or Reject
 * for a new submission. Every button follows the backend's capabilities; the server re-checks. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ClientDetail, PortfolioReviewDetail, PortfolioRow, ReviewCapabilities } from "../../api/types";
import { clientHistoryHandlers } from "../../test/clientContext";
import { server, signedInAs } from "../../test/server";
import { interceptMultipart, readFileText } from "../../test/multipartFetch";
import { renderApp } from "../../test/utils";

const NONE: ReviewCapabilities = { can_edit_draft: false, can_submit: false, can_revise: false, can_recommend: false, can_return: false, can_final_decide: false, can_accept: false };
const ROW = (metric: PortfolioRow["metric"], label: string, amount: string | null, recorded = true): PortfolioRow => ({
  metric, label, state: amount === null ? "UNKNOWN" : "KNOWN", amount, as_of_date: recorded ? "2026-10-01" : null,
  entered_amount: null, entered_frequency: "", recorded,
});
const OFFICIAL = [ROW("AUM", "AUM", "1000.00"), ROW("SIP", "SIP (per month)", null, false)];
const LINE = {
  metric: "AUM" as const, old_state: "KNOWN", old_amount: "1000.00", old_as_of_date: "2026-10-01", old_source_amount: null,
  old_source_frequency: "", new_state: "KNOWN" as const, new_amount: "2500.00", new_as_of_date: "2026-10-30", new_source_amount: null,
  new_source_frequency: "", reason: "Statement received", evidence_reference: "CAS Oct",
};
const review = (over: Partial<PortfolioReviewDetail> = {}): PortfolioReviewDetail => ({
  id: 9, client: 1, client_code: "CFS-00001", status: "SUBMITTED", review_date: "2026-10-30", notes: "", submitted_at: "2026-10-30T10:00:00Z",
  decided_at: null, decision_remarks: "", version: 2, snapshot: [], can_decide: false, revisions_count: 1, proposer_name: "Ravi RM",
  capabilities: NONE, official: OFFICIAL, portfolio_version: 7, stale: false,
  revisions: [{ id: 21, number: 1, status: "SUBMITTED", notes: "", confirms_no_change: false, base_portfolio_version: 7, created_by: "Ravi RM",
    created_at: "2026-10-30T09:00:00Z", submitted_by: "Ravi RM", submitted_at: "2026-10-30T10:00:00Z", version: 3, lines: [LINE], summary: null }], // `summary` present (null until submitted) = the Summary workflow payload
  decisions: [], ...over,
});

function serve(body: PortfolioReviewDetail) {
  const writes: { path: string; method: string; body: unknown }[] = [];
  server.use(
    http.get("*/api/v1/clients/reviews/9/", () => HttpResponse.json(body)),
    ...clientHistoryHandlers(), // Phase 4: the history context reads four more scoped lists
    http.get("*/api/v1/crm/flows/", () => HttpResponse.json({ code: "permission_denied", message: "No.", fields: {} }, { status: 403 })), // Phase 3 Client Context panel
    http.all("*/api/v1/clients/reviews/9/*", async ({ request }) => {
      const isForm = (request.headers.get("content-type") ?? "").includes("multipart");
      writes.push({ path: new URL(request.url).pathname, method: request.method, body: isForm ? Object.fromEntries((await request.formData()).entries()) : await request.json() });
      return HttpResponse.json({ ...body, version: body.version + 1 });
    }),
  );
  return writes;
}

describe("Portfolio review workflow screens", () => {
  afterEach(() => vi.restoreAllMocks());
  it("lets the proposer submit Date - As of, Reason and an Attachment, with no official values to pick or enter", async () => {
    server.use(signedInAs("Relationship Manager"));
    const draft = review({ status: "DRAFT", submitted_at: null, version: 1, capabilities: { ...NONE, can_edit_draft: true, can_submit: true },
      revisions: [{ ...review().revisions[0], status: "DRAFT", submitted_by: "", submitted_at: null, base_portfolio_version: null, version: 4, lines: [] }] });
    const writes = serve(draft);
    // the real multipart request: the FormData the page hands to fetch for this one endpoint (see multipartFetch.ts)
    const forms: FormData[] = [];
    interceptMultipart("/api/v1/clients/reviews/9/submit-summary/", (form) => {
      forms.push(form);
      writes.push({ path: "/api/v1/clients/reviews/9/submit-summary/", method: "POST", body: Object.fromEntries(form.entries()) });
      return HttpResponse.json({ ...draft, version: draft.version + 1 });
    });
    renderApp("/clients/reviews/9");
    expect(await screen.findByLabelText(/Date – As of/)).toBeInTheDocument();
    // no official-value displays or value-selection rows (19 Dec 2026)
    expect(screen.queryByRole("group", { name: /Proposal for/ })).toBeNull();
    expect(screen.queryByText(/official now/i)).toBeNull();
    expect(screen.queryByText(/^AUM$/)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Submit to the Admin…" }));
    expect(await screen.findByText("Give the reason.")).toBeInTheDocument(); // reason and attachment are mandatory
    expect(screen.getByText("Attach the supporting document.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Submit this proposal?" })).toBeNull();
    await userEvent.type(screen.getByLabelText(/^Reason/), "Statement received");
    await userEvent.upload(screen.getByLabelText("Attachment"), new File(["x"], "cas.pdf", { type: "application/pdf" }));
    await userEvent.click(screen.getByRole("button", { name: "Submit to the Admin…" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Submit this proposal?" }));
    expect(dialog.getByText(/Statement received/)).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(writes.map((w) => [w.method, w.path])).toEqual([["POST", "/api/v1/clients/reviews/9/submit-summary/"]]));
    expect(forms).toHaveLength(1);
    const sent = forms[0];
    expect(sent.get("version")).toBe("1");
    expect(sent.get("as_of_date")).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(sent.get("reason")).toBe("Statement received");
    expect(sent.get("nothing_changes")).toBe("false");
    const attachment = sent.get("attachment") as File;
    expect(attachment.name).toBe("cas.pdf"); // the actual chosen file, not a placeholder
    expect(await readFileText(attachment)).toBe("x");
  });

  it("shows only Accept and Return for changes on a submitted proposal, with a mandatory reason", async () => {
    server.use(signedInAs("Admin"));
    const writes = serve(review({ capabilities: { ...NONE, can_accept: true, can_return: true, can_final_decide: true } }));
    renderApp("/clients/reviews/9");
    const table = await screen.findByRole("table", { name: "Proposed changes" });
    expect(table).toHaveTextContent("Statement received");
    expect(table).toHaveTextContent("CAS Oct");
    expect(screen.queryByRole("button", { name: /Recommend/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    const dialog = within(await screen.findByRole("dialog"));
    const go = dialog.getByRole("button", { name: "Accept" });
    expect(go).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason for accepting/), "Matches the CAS");
    await userEvent.click(go);
    await waitFor(() => expect(writes).toEqual([{ method: "POST", path: "/api/v1/clients/reviews/9/decide/",
      body: { version: 2, decision: "APPROVED", remarks: "Matches the CAS" } }]));
  });

  it("needs a reason and at least one metric suggestion to return, and sends only the suggestions given", async () => {
    server.use(signedInAs("Admin"));
    const writes = serve(review({ capabilities: { ...NONE, can_accept: true, can_return: true, can_final_decide: true } }));
    renderApp("/clients/reviews/9");
    await userEvent.click(await screen.findByRole("button", { name: "Return for changes" }));
    const dialog = within(await screen.findByRole("dialog"));
    const go = dialog.getByRole("button", { name: "Return for changes" });
    await userEvent.type(dialog.getByLabelText(/Reason for returning/), "Amount differs from the CAS");
    expect(go).toBeDisabled(); // a reason alone is not enough
    expect(dialog.queryByLabelText(/What should be corrected/)).toBeNull();
    await userEvent.type(dialog.getByLabelText(/Suggested correction for Lumpsum/), "Should be 2,450");
    expect(go).toBeEnabled();
    await userEvent.click(go);
    await waitFor(() => expect(writes[0]).toEqual({ method: "POST", path: "/api/v1/clients/reviews/9/return/", body: {
      version: 2, reason: "Amount differs from the CAS", field_comments: { AUM: "Should be 2,450" } } }));
  });

  it("a submitted summary shows date, reason and attachment; the Admin returns it with only a reason", async () => {
    server.use(signedInAs("Admin"));
    const base = review();
    const summarised = review({ capabilities: { ...NONE, can_accept: true, can_return: true, can_final_decide: true },
      revisions: [{ ...base.revisions[0], lines: [], summary: { id: 4, as_of_date: "2026-12-18", reason: "New SIP started", nothing_changes: false,
        attachment_name: "mandate.pdf", ops_task_id: null, ops_task_note: "", created_at: "2026-12-18T10:00:00Z" } }] });
    const writes = serve(summarised);
    renderApp("/clients/reviews/9");
    expect(await screen.findByText(/As of 2026-12-18/)).toBeInTheDocument();
    expect(screen.getAllByText(/New SIP started/).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("link", { name: "mandate.pdf" })[0]).toHaveAttribute("href", "/api/v1/clients/reviews/9/summaries/4/attachment/");
    await userEvent.click(screen.getByRole("button", { name: "Return for changes" }));
    const dialog = within(await screen.findByRole("dialog"));
    const go = dialog.getByRole("button", { name: "Return for changes" });
    expect(go).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason for returning/), "Attach the signed mandate");
    expect(go).toBeEnabled(); // no per-metric suggestion is needed for a summary
    await userEvent.click(go);
    await waitFor(() => expect(writes[0]).toMatchObject({ method: "POST", path: "/api/v1/clients/reviews/9/return/" }));
  });

  it("disables Accept while the proposal is stale and never offers Reject", async () => {
    server.use(signedInAs("Admin"));
    serve(review({ stale: true, capabilities: { ...NONE, can_accept: true, can_return: true, can_final_decide: true } }));
    renderApp("/clients/reviews/9");
    expect(await screen.findByText(/The official portfolio changed after this proposal was submitted/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Accept" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Return for changes" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Recommend/ })).toBeNull();
  });

  it("sends the review version with the decision and shows a 409 stale-portfolio refusal without a false success", async () => {
    server.use(signedInAs("Admin"));
    const stale = "The client's official portfolio changed after this proposal was submitted.";
    const bodies: unknown[] = [];
    serve(review({ capabilities: { ...NONE, can_accept: true, can_return: true, can_final_decide: true } }));
    server.use(http.post("*/api/v1/clients/reviews/9/decide/", async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json({ code: "portfolio_stale", message: stale, fields: {} }, { status: 409 });
    }));
    renderApp("/clients/reviews/9");
    await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Reason for accepting/), "Confirmed");
    await userEvent.click(dialog.getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(bodies).toEqual([{ version: 2, decision: "APPROVED", remarks: "Confirmed" }]));
    expect(await screen.findByText(stale)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument(); // not closed: no false success
  });

  it("marks a resubmission with its round", async () => {
    server.use(signedInAs("Admin"));
    const base = review();
    serve(review({ revisions_count: 2, revisions: [base.revisions[0], { ...base.revisions[0], id: 22, number: 2 }],
      capabilities: { ...NONE, can_accept: true, can_return: true } }));
    renderApp("/clients/reviews/9");
    expect(await screen.findByText("Resubmission — round 2")).toBeInTheDocument();
  });

  it("lets an Admin accept a review that was recommended before the single-Admin workflow", async () => {
    server.use(signedInAs("Admin"));
    const writes = serve(review({ status: "RECOMMENDED", capabilities: { ...NONE, can_accept: true, can_return: true, can_final_decide: true, is_legacy_recommended: true },
      decisions: [{ id: 4, revision_number: 1, stage: "ADMIN", action: "RECOMMEND", comment: "Matches the CAS", recommendation: "",
        field_comments: {}, observed_portfolio_version: 7, actor: "Asha Admin", created_at: "2026-10-30T11:00:00Z" }] }));
    renderApp("/clients/reviews/9");
    expect(await screen.findByText(/Admin Asha Admin:/)).toHaveTextContent("Recommended (earlier workflow)");
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Reason for accepting/), "Confirmed");
    await userEvent.click(dialog.getByRole("button", { name: "Accept" }));
    await waitFor(() => expect(writes).toEqual([{ method: "POST", path: "/api/v1/clients/reviews/9/decide/",
      body: { version: 2, decision: "APPROVED", remarks: "Confirmed" } }]));
  });

  it("still shows a historical Boss-stage decision", async () => {
    server.use(signedInAs("Admin"));
    serve(review({ status: "RECOMMENDED",
      decisions: [{ id: 2, revision_number: 1, stage: "BOSS", action: "RECOMMEND", comment: "Looks right", recommendation: "",
        field_comments: {}, observed_portfolio_version: 7, actor: "Boss B", created_at: "2026-10-29T11:00:00Z" }] }));
    renderApp("/clients/reviews/9");
    const line = await screen.findByText(/Boss \(earlier workflow\) Boss B:/);
    expect(line).toHaveTextContent("Recommended (earlier workflow)");
    expect(line).toHaveTextContent("Looks right");
  });

  it("shows no decision to the proposer or to anyone the backend does not allow", async () => {
    server.use(signedInAs("Admin"));
    serve(review({ status: "RECOMMENDED" }));
    renderApp("/clients/reviews/9");
    await screen.findByRole("table", { name: "Proposed changes" });
    expect(screen.queryByRole("region", { name: "Decision" })).toBeNull();
  });

  it("shows the return comments and lets the proposer start a correction", async () => {
    server.use(signedInAs("Relationship Manager"));
    const writes = serve(review({ status: "RETURNED", capabilities: { ...NONE, can_revise: true },
      decisions: [{ id: 3, revision_number: 1, stage: "BOSS", action: "RETURN", comment: "Amount differs", recommendation: "Use the CAS",
        field_comments: { AUM: "Should be 2,450" }, observed_portfolio_version: 7, actor: "Boss B", created_at: "2026-10-30T11:00:00Z" }] }));
    renderApp("/clients/reviews/9");
    const comments = await screen.findByLabelText("Return comments");
    expect(comments).toHaveTextContent("Returned for changes by Boss B: Amount differs");
    expect(within(comments).getByRole("list", { name: "Suggested corrections" })).toHaveTextContent("AUM: Should be 2,450");
    await userEvent.click(screen.getByRole("button", { name: "Start a correction" }));
    await waitFor(() => expect(writes).toEqual([{ method: "POST", path: "/api/v1/clients/reviews/9/revise/", body: { version: 2 } }]));
  });

  it("shows the Admin one queue with submitted and earlier-recommended reviews and filters it with the tabs", async () => {
    const asked: (string | null)[] = [];
    const row = (id: number, status: "SUBMITTED" | "RECOMMENDED") => review({ id, status, capabilities: { ...NONE, can_return: true, can_accept: true } });
    server.use(signedInAs("Admin"), http.get("*/api/v1/clients/reviews/queue/", ({ request }) => {
      const status = new URL(request.url).searchParams.get("status");
      asked.push(status);
      const all = [row(1, "SUBMITTED"), row(2, "RECOMMENDED")];
      return HttpResponse.json({ count: 2, next: null, previous: null, results: all.filter((r) => !status || r.status === status) });
    }));
    renderApp("/clients/reviews");
    expect(await screen.findByRole("region", { name: "Review 1" })).toHaveTextContent("Submitted — waiting for an Admin's decision");
    expect(screen.getByRole("region", { name: "Review 2" })).toHaveTextContent("Recommended earlier");
    await userEvent.click(screen.getByRole("tab", { name: "Recommended earlier" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Review 1" })).toBeNull());
    expect(screen.getByRole("region", { name: "Review 2" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Awaiting decision" }));
    expect(await screen.findByRole("region", { name: "Review 1" })).toBeInTheDocument();
    expect(asked).toEqual([null, "RECOMMENDED", "SUBMITTED"]);
  });

  it("shows no review queue to a Boss", async () => {
    server.use(signedInAs("Boss"));
    renderApp("/clients/reviews");
    expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
  });

  it("never offers a direct portfolio update on the client page", async () => {
    const CLIENT: ClientDetail = { id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "+919876543210", email: "", city: "Jaipur",
      client_type: null, potential: null, kyc_status: "COMPLETED", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
      onboarded_at: "2026-10-01T10:00:00Z", version: 3, pan: null, remarks: "", source_lead: null, allowed_actions: ["edit", "create_review"],
      review_due_on: null } as unknown as ClientDetail;
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/clients/1/", () => HttpResponse.json(CLIENT)),
      http.get("*/api/v1/clients/1/portfolio/", () => HttpResponse.json(OFFICIAL)),
      http.get("*/api/v1/clients/1/reviews/", () => HttpResponse.json([])));
    renderApp("/clients/1");
    await userEvent.click(await screen.findByRole("tab", { name: "Portfolio & reviews" }));
    expect(await screen.findByRole("table", { name: "Portfolio values" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Update" })).toBeNull();
    expect(screen.getByRole("button", { name: "Start a review / propose changes" })).toBeInTheDocument();
  });
});

/** Business dates are IST dates. Between 00:00 and 05:30 IST the UTC date is still the previous
 * day; a UTC-based default then dated a new review before a client onboarded that IST morning,
 * and the server refused it. The clock is fixed, so the machine's own zone does not matter. */
describe("IST business-date defaults on the review screens", () => {
  afterEach(() => {
    vi.useRealTimers();
  });
  const AT = (now: string) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(now));
  };
  const CASES = [
    ["just after IST midnight (the UTC date is still 11 Nov)", "2026-11-11T19:00:00Z"],
    ["during an ordinary IST day", "2026-11-12T06:00:00Z"],
  ] as const;
  const DRAFT = () => review({ status: "DRAFT", submitted_at: null, version: 1, capabilities: { ...NONE, can_edit_draft: true, can_submit: true },
    revisions: [{ ...review().revisions[0], status: "DRAFT", submitted_by: "", submitted_at: null, base_portfolio_version: null, version: 4, lines: [] }] });

  it.each(CASES)("starts a review dated 12 Nov 2026 for a client onboarded that IST morning, %s", async (_, now) => {
    AT(now);
    const CLIENT = { id: 1, client_code: "CFS-00001", name: "Asha Verma", mobile: "+919876543210", email: "", city: "Jaipur",
      client_type: null, potential: null, kyc_status: "COMPLETED", assigned_rm: 5, assigned_rm_name: "Ravi RM", is_active: true,
      onboarded_at: "2026-11-11T18:40:00Z", // 00:10 IST on 12 Nov
      version: 3, pan: null, remarks: "", source_lead: null, allowed_actions: ["edit", "create_review"], review_due_on: null } as unknown as ClientDetail;
    const created: unknown[] = [];
    serve(DRAFT());
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/clients/1/", () => HttpResponse.json(CLIENT)),
      http.get("*/api/v1/clients/1/portfolio/", () => HttpResponse.json(OFFICIAL)),
      http.get("*/api/v1/clients/1/reviews/", () => HttpResponse.json([])),
      http.post("*/api/v1/clients/1/reviews/", async ({ request }) => {
        created.push(await request.json());
        return HttpResponse.json(DRAFT(), { status: 201 });
      }));
    renderApp("/clients/1");
    await userEvent.click(await screen.findByRole("tab", { name: "Portfolio & reviews" }));
    await userEvent.click(await screen.findByRole("button", { name: "Start a review / propose changes" }));
    await waitFor(() => expect(created).toEqual([{ review_date: "2026-11-12", notes: "" }]));
    expect(await screen.findByLabelText(/Date – As of/)).toBeInTheDocument(); // opened the new review
  });

  it.each(CASES)("defaults Date - As of to 12 Nov 2026, %s", async (_, now) => {
    AT(now);
    server.use(signedInAs("Relationship Manager"));
    serve(DRAFT());
    renderApp("/clients/reviews/9");
    expect(await screen.findByLabelText(/Date – As of/)).toHaveValue("2026-11-12");
  });
});
