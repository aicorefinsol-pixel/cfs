/** Portfolio Package 3: the review screen (RM proposal, Admin Accept All / Reject All, correction flow) and the
 * legacy fallback while the feature is off. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { clientHistoryHandlers } from "../../test/clientContext";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { access, ACTION_LABELS, changes, HOLDINGS, NOT_FOUND, SECTION, serveProposal, SIP_HOLDINGS } from "../../test/portfolioChanges";

// MUI form typing is slow on a loaded machine; these flows type into many fields.
vi.setConfig({ testTimeout: 40000 });

const AREA_LABELS = ["Lump Sum", "SIP (Monthly)", "Insurance Premium / Cover", "Loan Sanctioned", "Loan Outstanding"];

async function choose(scope: ReturnType<typeof within>, name: string, option: string) {
  await userEvent.click(scope.getByRole("combobox", { name }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}
async function addSection(area: string) {
  await userEvent.click(await screen.findByRole("button", { name: "Add Another Product" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: area }));
}
const lastRegion = (name: string) => within(screen.getAllByRole("region", { name }).at(-1) as HTMLElement);

async function fillManualSection(area: string) {
  await addSection(area);
  const region = lastRegion(area);
  await userEvent.click(region.getByLabelText("Enter the product name manually"));
  await userEvent.type(region.getByRole("textbox", { name: "Recommended / New Product" }), "Partner Fund Z");
  await choose(region, "Product Category", "Mutual Fund");
  await userEvent.type(region.getByLabelText("Reason for Change"), "Client wants growth");
  await userEvent.type(region.getByLabelText("Reference / Evidence"), "Call note 12 Nov");
  return region;
}

describe("Portfolio review proposal (RM)", () => {
  it("offers exactly the five areas and no AUM", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal();
    renderApp("/clients/reviews/5");
    await userEvent.click(await screen.findByRole("button", { name: "Add Another Product" }));
    const items = (await screen.findAllByRole("menuitem")).map((i) => i.textContent);
    expect(items).toEqual(AREA_LABELS);
    expect(document.body.textContent).not.toMatch(/AUM|Assets under management/);
  });

  it("shows the screen in order, with the holdings first", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal();
    renderApp("/clients/reviews/5");
    await screen.findByRole("button", { name: "Add Another Product" });
    const titles = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent ?? "");
    const idx = (t: string) => titles.findIndex((x) => x.startsWith(t));
    expect(idx("1. Current Portfolio Holdings")).toBeGreaterThanOrEqual(0);
    expect(idx("1. Current")).toBeLessThan(idx("2. Previous"));
    expect(idx("2. Previous")).toBeLessThan(idx("4. Portfolio Recommendations"));
    expect(await screen.findByRole("region", { name: "Client Portfolio Holdings" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Nothing Changes" })).toBeInTheDocument();
  });

  it("titles each section with the chosen area (never 'Product Change #') and allows the same area twice", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal();
    renderApp("/clients/reviews/5");
    await addSection("Lump Sum");
    await addSection("Lump Sum");
    await addSection("Loan Outstanding");
    expect(screen.getAllByRole("heading", { name: "Lump Sum" })).toHaveLength(2);
    expect(screen.getByRole("heading", { name: "Loan Outstanding" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/Product Change #/);
    await userEvent.click(within(screen.getAllByRole("region", { name: "Lump Sum" })[0]).getByRole("button", { name: "Remove section" }));
    expect(screen.getAllByRole("region", { name: "Lump Sum" })).toHaveLength(1);
  });

  it("lists only matching-asset-class holdings plus No Existing Product, and the categories", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal();
    renderApp("/clients/reviews/5");
    await addSection("Insurance Premium / Cover");
    const region = lastRegion("Insurance Premium / Cover");
    await userEvent.click(await region.findByRole("combobox", { name: "Existing Product" }));
    const names = screen.getAllByRole("option").map((o) => o.textContent ?? "");
    expect(names).toHaveLength(2);
    expect(names[0]).toBe("No Existing Product");
    expect(names[1]).toMatch(/Term Cover Plan — POLICY P-77/);
    expect(names.join()).not.toMatch(/Example Fund A|Home Loan/);
    await userEvent.keyboard("{Escape}");
    await userEvent.click(region.getByRole("combobox", { name: "Product Category" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Mutual Fund", "Term Insurance"]);
    expect(region.getByText("This is the product category, not the SIP / Lump Sum area.")).toBeInTheDocument();
  });

  it("offers an Existing Product for closure required/optional areas but never for SIP, and lists a loan once", async () => {
    server.use(signedInAs("Relationship Manager"));
    const holdingsWithTwoLoanRows = {
      ...HOLDINGS, rows: [...(HOLDINGS.rows ?? []), { ...(HOLDINGS.rows ?? [])[2], entry_id: 9, value_kind: "LOAN_SANCTIONED" as const, value: "900000.00" }],
    };
    serveProposal();
    server.use(http.get("*/api/v1/clients/1/holdings/", () => HttpResponse.json(holdingsWithTwoLoanRows)));
    renderApp("/clients/reviews/5");
    await addSection("SIP (Monthly)");
    expect(lastRegion("SIP (Monthly)").queryByRole("combobox", { name: "Existing Product" })).toBeNull();
    await addSection("Loan Sanctioned");
    const sanctioned = lastRegion("Loan Sanctioned");
    expect(sanctioned.getByText(/Operations may record how the existing one is closed/)).toBeInTheDocument();
    await userEvent.click(await sanctioned.findByRole("combobox", { name: "Existing Product" }));
    const names = screen.getAllByRole("option").map((o) => o.textContent ?? "");
    expect(names).toHaveLength(2); // No Existing Product + the one loan (de-duplicated by position)
    expect(names[1]).toMatch(/Home Loan — LOAN L-1 — ₹9,00,000\.00/); // the row of the area's own kind
    await userEvent.keyboard("{Escape}");
    await addSection("Loan Outstanding");
    expect(lastRegion("Loan Outstanding").getByRole("combobox", { name: "Existing Product" })).toBeInTheDocument();
    await userEvent.click(lastRegion("Loan Outstanding").getByRole("combobox", { name: "Existing Product" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent ?? "")[1]).toMatch(/₹75,000\.00/);
  });

  it("saves a draft with a manual product (product_id null), no existing product and a blank amount as null", async () => {
    server.use(signedInAs("Relationship Manager"));
    const { writes } = serveProposal();
    renderApp("/clients/reviews/5");
    const region = await fillManualSection("SIP (Monthly)");
    expect(region.getByText(/never creates a Product Master record/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ method: "PUT", path: "/changes/draft/" });
    expect(writes[0].body).toEqual({
      revision_version: 2, notes: "", confirms_no_change: false,
      sections: [{ area: "SIP_MONTHLY", existing_position_id: null, product_id: null, manual_product_name: "Partner Fund Z", category_id: 1,
        amount: null, reason: "Client wants growth", evidence_reference: "Call note 12 Nov", action: "", stop_source: "", stop_id: null }],
    });
    expect(await screen.findByText("Draft saved.")).toBeInTheDocument();
  });

  it("sends a searched Product Master product, an existing position and an entered amount", async () => {
    server.use(signedInAs("Relationship Manager"));
    const { writes, productQueries } = serveProposal();
    renderApp("/clients/reviews/5");
    await addSection("Lump Sum");
    const region = lastRegion("Lump Sum");
    await choose(region, "Existing Product", "Example Fund A — FOLIO F-1001 — ₹1,25,000.00");
    await userEvent.type(region.getByRole("combobox", { name: "Recommended / New Product" }), "Exam");
    await userEvent.click(await screen.findByRole("option", { name: "Example Fund A — Example AMC" }));
    expect(productQueries).toContain("Exam");
    expect(region.getByRole("combobox", { name: "Product Category" })).toHaveTextContent("Mutual Fund"); // taken from the product
    await userEvent.type(region.getByLabelText("Amount"), "25000.50");
    await userEvent.type(region.getByLabelText("Reason for Change"), "Switch");
    await userEvent.type(region.getByLabelText("Reference / Evidence"), "Email");
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect((writes[0].body as { sections: unknown[] }).sections).toEqual([{
      area: "LUMP_SUM", existing_position_id: 11, product_id: 3, manual_product_name: "", category_id: 1, amount: "25000.50", reason: "Switch", evidence_reference: "Email",
      action: "", stop_source: "", stop_id: null,
    }]);
  });

  it("requires a reason and evidence (and a valid optional amount) before anything is sent", async () => {
    server.use(signedInAs("Relationship Manager"));
    const { writes } = serveProposal();
    renderApp("/clients/reviews/5");
    await addSection("Lump Sum");
    const region = lastRegion("Lump Sum");
    await userEvent.type(region.getByLabelText("Amount"), "abc");
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    expect(await region.findByText("Reason for Change is required.")).toBeInTheDocument();
    expect(region.getByText("Reference / Evidence is required.")).toBeInTheDocument();
    expect(region.getByText("Choose a product or enter one manually.")).toBeInTheDocument();
    expect(region.getByText("Choose a Product Category.")).toBeInTheDocument();
    expect(region.getByText(/Enter a number/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(writes).toHaveLength(0);
  });

  it("saves then submits with the new review version", async () => {
    server.use(signedInAs("Relationship Manager"));
    const { writes } = serveProposal({ response: () => HttpResponse.json(changes({ review_version: 5 })) });
    renderApp("/clients/reviews/5");
    await fillManualSection("Lump Sum");
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(writes.map((w) => `${w.method} ${w.path}`)).toEqual(["PUT /changes/draft/", "POST /changes/submit/"]));
    expect(writes[1].body).toEqual({ review_version: 5, notes: "", confirms_no_change: false });
  });

  it("shows a stale-version conflict from the server", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal({ response: () => HttpResponse.json({ code: "stale_version", message: "This review was changed by someone else.", fields: {} }, { status: 409 }) });
    renderApp("/clients/reviews/5");
    await fillManualSection("Lump Sum");
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    expect(await screen.findByText("This review was changed by someone else.")).toBeInTheDocument();
  });

  it("needs a reason for Nothing Changes, and Nothing Changes cannot be combined with sections", async () => {
    server.use(signedInAs("Relationship Manager"));
    const { writes } = serveProposal({ response: () => HttpResponse.json(changes({ review_version: 5 })) });
    renderApp("/clients/reviews/5");
    await addSection("Lump Sum");
    expect(screen.getByLabelText(/Nothing Changes —/)).toBeDisabled();
    await userEvent.click(within(screen.getByRole("region", { name: "Lump Sum" })).getByRole("button", { name: "Remove section" }));
    await userEvent.click(screen.getByLabelText(/Nothing Changes —/));
    expect(screen.getByRole("button", { name: "Add Another Product" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    expect(await screen.findByText("Nothing Changes needs a reason.")).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await userEvent.type(screen.getByLabelText("Reason for Nothing Changes"), "Portfolio reviewed, all suitable");
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(writes[0].body).toEqual({ revision_version: 2, notes: "Portfolio reviewed, all suitable", confirms_no_change: true, sections: [] });
    expect(writes[1].body).toEqual({ review_version: 5, notes: "Portfolio reviewed, all suitable", confirms_no_change: true });
  });

  it("after a rejection shows the reason and a Start correction that opens a prefilled new revision", async () => {
    server.use(signedInAs("Relationship Manager"));
    const rejected = changes({
      status: "RETURNED", capabilities: { can_edit: false, can_submit: false, can_revise: true, can_accept_all: false, can_reject_all: false },
      current_revision: { number: 1, status: "SUBMITTED", version: 3, confirms_no_change: false, notes: "", sections: [SECTION] },
      history: [{ number: 1, status: "SUBMITTED", submitted_at: "2026-11-14T10:00:00Z", confirms_no_change: false, notes: "", sections: [SECTION],
        decision: { action: "REJECT_ALL", comment: "Evidence is too thin", actor_name: "Asha Admin", created_at: "2026-11-14T12:00:00Z" } }],
    });
    const revision = changes({
      status: "DRAFT", review_version: 6, current_revision: { number: 2, status: "DRAFT", version: 1, confirms_no_change: false, notes: "", sections: [SECTION] },
    });
    const { writes } = serveProposal({ payload: rejected, response: () => HttpResponse.json(revision) });
    renderApp("/clients/reviews/5");
    expect(await screen.findByLabelText("Rejection reason")).toHaveTextContent("Evidence is too thin");
    expect(screen.queryByRole("button", { name: "Submit" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Start correction" }));
    await waitFor(() => expect(writes[0]).toMatchObject({ method: "POST", path: "/changes/revise/", body: { review_version: 4 } }));
    const region = within(await screen.findByRole("region", { name: "Lump Sum" }));
    expect(region.getByLabelText("Reason for Change")).toHaveValue("Rebalance into equity");
    expect(region.getByLabelText("Reference / Evidence")).toHaveValue("CAS Nov");
    await userEvent.click(screen.getByRole("button", { name: "Submit" }));
    await waitFor(() => expect(writes.map((w) => w.path)).toEqual(["/changes/revise/", "/changes/draft/", "/changes/submit/"]));
    expect(writes[1].body).toMatchObject({ revision_version: 1, sections: [expect.objectContaining({ existing_position_id: 11, product_id: 3, category_id: 1, amount: null })] });
  });
});

describe("Portfolio review actions (RM)", () => {
  const optionsOf = async (region: ReturnType<typeof within>, name: string) => {
    await userEvent.click(region.getByRole("combobox", { name }));
    const names = screen.getAllByRole("option").map((o) => o.textContent);
    await userEvent.keyboard("{Escape}");
    return names;
  };

  it("offers each area only its own actions (Loan Sanctioned has none) and keeps the five area labels", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal();
    renderApp("/clients/reviews/5");
    const redeem = ["Change / switch", ACTION_LABELS.PARTIAL_REDEMPTION, ACTION_LABELS.FULL_REDEMPTION];
    await addSection("Lump Sum");
    expect(await optionsOf(lastRegion("Lump Sum"), "Action")).toEqual(redeem);
    await addSection("SIP (Monthly)");
    expect(await optionsOf(lastRegion("SIP (Monthly)"), "Action")).toEqual(["Change / switch", ACTION_LABELS.SIP_STOP]);
    await addSection("Insurance Premium / Cover");
    expect(await optionsOf(lastRegion("Insurance Premium / Cover"), "Action")).toEqual(redeem);
    await addSection("Loan Sanctioned");
    expect(lastRegion("Loan Sanctioned").queryByRole("combobox", { name: "Action" })).toBeNull();
    await addSection("Loan Outstanding");
    expect(await optionsOf(lastRegion("Loan Outstanding"), "Action")).toEqual(redeem);
    await userEvent.click(screen.getByRole("button", { name: "Add Another Product" }));
    expect((await screen.findAllByRole("menuitem")).map((i) => i.textContent)).toEqual(AREA_LABELS);
  });

  it("a redemption hides the new-product block, needs an existing product and sends product_id null", async () => {
    server.use(signedInAs("Relationship Manager"));
    const { writes } = serveProposal();
    renderApp("/clients/reviews/5");
    await addSection("Lump Sum");
    const region = lastRegion("Lump Sum");
    await choose(region, "Action", ACTION_LABELS.FULL_REDEMPTION);
    expect(region.getByText("Nothing changes in the holdings until Operations executes the redemption.")).toBeInTheDocument();
    expect(region.queryByRole("combobox", { name: "Recommended / New Product" })).toBeNull();
    expect(region.queryByRole("textbox", { name: "Recommended / New Product" })).toBeNull();
    expect(region.queryByLabelText("Enter the product name manually")).toBeNull();
    await choose(region, "Product Category", "Mutual Fund");
    await userEvent.type(region.getByLabelText("Reason for Change"), "Client needs cash");
    await userEvent.type(region.getByLabelText("Reference / Evidence"), "Email 14 Nov");
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    expect(await region.findByText("Choose the existing product to redeem.")).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await userEvent.click(region.getByRole("combobox", { name: "Existing Product" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Example Fund A — FOLIO F-1001 — ₹1,25,000.00"]); // no "No Existing Product"
    await userEvent.click(screen.getByRole("option"));
    await userEvent.type(region.getByLabelText("Amount"), "40000");
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect((writes[0].body as { sections: unknown[] }).sections).toEqual([{
      area: "LUMP_SUM", existing_position_id: 11, product_id: null, manual_product_name: "", category_id: 1, amount: "40000", reason: "Client needs cash",
      evidence_reference: "Email 14 Nov", action: "FULL_REDEMPTION", stop_source: "", stop_id: null,
    }]);
  });

  it("a redemption's amount is optional (blank is null, never zero)", async () => {
    server.use(signedInAs("Relationship Manager"));
    const { writes } = serveProposal();
    renderApp("/clients/reviews/5");
    await addSection("Loan Outstanding");
    const region = lastRegion("Loan Outstanding");
    await choose(region, "Action", ACTION_LABELS.PARTIAL_REDEMPTION);
    await choose(region, "Existing Product", "Home Loan — LOAN L-1 — ₹75,000.00");
    await choose(region, "Product Category", "Mutual Fund");
    await userEvent.type(region.getByLabelText("Reason for Change"), "Part prepayment");
    await userEvent.type(region.getByLabelText("Reference / Evidence"), "Bank letter");
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect((writes[0].body as { sections: unknown[] }).sections).toEqual([expect.objectContaining({
      existing_position_id: 13, product_id: null, amount: null, action: "PARTIAL_REDEMPTION",
    })]);
  });

  it("SIP stop lists only the client's SIP commitments, requires one and sends stop_source / stop_id", async () => {
    server.use(signedInAs("Relationship Manager"));
    const { writes } = serveProposal();
    server.use(http.get("*/api/v1/clients/1/holdings/", () => HttpResponse.json(SIP_HOLDINGS)));
    renderApp("/clients/reviews/5");
    await addSection("SIP (Monthly)");
    const region = lastRegion("SIP (Monthly)");
    await choose(region, "Action", ACTION_LABELS.SIP_STOP);
    expect(region.getByText("Stopping a SIP stops future monthly contributions; it does not reduce the accumulated investment.")).toBeInTheDocument();
    for (const hidden of ["Existing Product", "Recommended / New Product"]) {
      expect(region.queryByRole("combobox", { name: hidden })).toBeNull();
      expect(region.queryByRole("textbox", { name: hidden })).toBeNull();
    }
    expect(region.queryByLabelText("Amount")).toBeNull();
    await choose(region, "Product Category", "Mutual Fund");
    await userEvent.type(region.getByLabelText("Reason for Change"), "Client stopping contributions");
    await userEvent.type(region.getByLabelText("Reference / Evidence"), "Mandate cancellation form");
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    expect(await region.findByText("Choose the SIP to stop.")).toBeInTheDocument();
    expect(writes).toHaveLength(0);
    await userEvent.click(region.getByRole("combobox", { name: "SIP to stop" }));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Example Fund A — ₹5,000.00/month (Baseline mandate)", "Example Fund A — Amount unavailable (Executed task)", "Example Fund B — ₹2,000.00/month (Executed task)",
    ]);
    await userEvent.click(screen.getByRole("option", { name: "Example Fund B — ₹2,000.00/month (Executed task)" }));
    await userEvent.click(screen.getByRole("button", { name: "Save Draft" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect((writes[0].body as { sections: unknown[] }).sections).toEqual([{
      area: "SIP_MONTHLY", existing_position_id: null, product_id: null, manual_product_name: "", category_id: 1, amount: null, reason: "Client stopping contributions",
      evidence_reference: "Mandate cancellation form", action: "SIP_STOP", stop_source: "EXECUTED_TASK", stop_id: 9,
    }]);
  });

  it("switching back to Change / switch brings the product block back and sends an empty action", async () => {
    server.use(signedInAs("Relationship Manager"));
    serveProposal();
    renderApp("/clients/reviews/5");
    await addSection("Lump Sum");
    const region = lastRegion("Lump Sum");
    await choose(region, "Action", ACTION_LABELS.PARTIAL_REDEMPTION);
    expect(region.queryByLabelText("Enter the product name manually")).toBeNull();
    await choose(region, "Action", "Change / switch");
    expect(region.getByLabelText("Enter the product name manually")).toBeInTheDocument();
    expect(region.getByRole("combobox", { name: "Recommended / New Product" })).toBeInTheDocument();
  });
});

describe("Portfolio review proposal (Admin)", () => {
  const submitted = (caps = { can_accept_all: true, can_reject_all: true }) => changes({
    status: "SUBMITTED", capabilities: { can_edit: false, can_submit: false, can_revise: false, ...caps },
    current_revision: { number: 2, status: "SUBMITTED", version: 3, confirms_no_change: false, notes: "", sections: [{ ...SECTION, amount: "1000.00" }] },
    history: [{ number: 1, status: "SUBMITTED", submitted_at: "2026-11-10T10:00:00Z", confirms_no_change: false, notes: "", sections: [{ ...SECTION, id: 30, reason: "First attempt" }],
      decision: { action: "REJECT_ALL", comment: "Needs a clearer reason", actor_name: "Asha Admin", created_at: "2026-11-11T10:00:00Z" } }],
    tasks: [],
  });

  it("shows the whole proposal read-only with exactly Accept All and Reject All, and no execution or review controls", async () => {
    server.use(signedInAs("Admin"));
    serveProposal({ payload: submitted(), access: access({ can_handle_escalations: true }) });
    renderApp("/clients/reviews/5");
    const section = within((await screen.findAllByRole("region", { name: "Lump Sum" }))[0]);
    expect(section.getByText("Rebalance into equity")).toBeInTheDocument();
    expect(section.getByText("₹1,000.00")).toBeInTheDocument();
    expect(screen.getByText("First attempt")).toBeInTheDocument(); // earlier revision
    expect(screen.getByText(/Needs a clearer reason/)).toBeInTheDocument(); // earlier decision
    expect(screen.queryByRole("button", { name: "Add Another Product" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Reason for Change" })).toBeNull();
    const buttons = screen.getAllByRole("button").map((b) => b.textContent);
    expect(buttons).toEqual(expect.arrayContaining(["Accept All", "Reject All"]));
    expect(buttons.join("|")).not.toMatch(/Execute|Record|Review|Per product|Approve|Return/i);
  });

  it("shows the action chip and the SIP to stop on the read-only proposal; a plain section has no chip", async () => {
    server.use(signedInAs("Admin"));
    const redemption = { ...SECTION, id: 40, action: "FULL_REDEMPTION" as const, action_label: ACTION_LABELS.FULL_REDEMPTION, product: null, product_display: "" };
    const stop = { ...SECTION, id: 41, area: "SIP_MONTHLY" as const, area_label: "SIP (Monthly)", existing: null, action: "SIP_STOP" as const, action_label: ACTION_LABELS.SIP_STOP,
      product: null, product_display: "", stop_target: { source: "EXECUTED_TASK" as const, id: 9, product_name: "Example Fund B", amount: null } };
    const payload = submitted();
    payload.current_revision.sections = [SECTION, redemption, stop];
    serveProposal({ payload });
    renderApp("/clients/reviews/5");
    const lump = await screen.findAllByRole("region", { name: "Lump Sum" });
    expect(within(lump[0]).queryByText(/Redemption|Stop/)).toBeNull();
    expect(within(lump[1]).getByText("Full Redemption / Full Exit")).toBeInTheDocument();
    expect(within(lump[1]).queryByText("Recommended / New Product")).toBeNull();
    const sip = within(screen.getByRole("region", { name: "SIP (Monthly)" }));
    expect(sip.getByText("SIP Stop / Mandate Cancellation")).toBeInTheDocument();
    expect(sip.getByText("Example Fund B — Amount unavailable")).toBeInTheDocument();
  });

  it("requires remarks for Accept All and a reason for Reject All", async () => {
    server.use(signedInAs("Admin"));
    const { writes } = serveProposal({ payload: submitted(), response: () => HttpResponse.json(submitted()) });
    renderApp("/clients/reviews/5");
    await userEvent.click(await screen.findByRole("button", { name: "Reject All" }));
    let dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Confirm Reject All" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText("Reason for rejecting"), "Not enough evidence");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm Reject All" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ path: "/reject-all/", body: { review_version: 4, reason: "Not enough evidence" } });

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await userEvent.click(screen.getByRole("button", { name: "Accept All" }));
    dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Confirm Accept All" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText("Remarks"), "Looks good");
    await userEvent.click(dialog.getByRole("button", { name: "Confirm Accept All" }));
    await waitFor(() => expect(writes).toHaveLength(2));
    expect(writes[1]).toMatchObject({ path: "/accept-all/", body: { review_version: 4, remarks: "Looks good" } });
  });

  it("shows the operations tasks with Executed, Review pending and Escalation open as separate badges", async () => {
    server.use(signedInAs("Admin"));
    serveProposal({ payload: changes({
      status: "APPROVED", capabilities: { can_edit: false, can_submit: false, can_revise: false, can_accept_all: false, can_reject_all: false },
      current_revision: { number: 1, status: "SUBMITTED", version: 3, confirms_no_change: false, notes: "", sections: [SECTION] },
      tasks: [{ id: 7, area_label: "Lump Sum", product_display: "Example Fund A", status: "EXECUTED", review_status: "PENDING", escalation_open: true }],
    }) });
    renderApp("/clients/reviews/5");
    const table = within(await screen.findByRole("table", { name: "Operations tasks" }));
    expect(table.getByText("Executed")).toBeInTheDocument();
    expect(table.getByText("Review pending")).toBeInTheDocument();
    expect(table.getByText("Escalation open")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Accept All|Reject All/ })).toBeNull();
    // the review page itself never says "overdue" (the Admin Panel's tab bar above it lists "Overdue review queue", so it is left out)
    const page = screen.getByRole("main").cloneNode(true) as HTMLElement;
    page.querySelectorAll("nav").forEach((n) => n.remove());
    expect(page.textContent).not.toMatch(/overdue/i);
  });
});

describe("Portfolio review while the redesign is off", () => {
  it("keeps the legacy metric-line editor when the access endpoint answers 404", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/portfolio-reviews/access/", () => HttpResponse.json(NOT_FOUND, { status: 404 })));
    const official = [{ metric: "AUM", label: "AUM", state: "KNOWN", amount: "1000.00", as_of_date: "2026-10-01", entered_amount: null, entered_frequency: "", recorded: true }];
    let changesAsked = false;
    server.use(
      http.get("*/api/v1/portfolio-reviews/:id/changes/", () => { changesAsked = true; return HttpResponse.json(NOT_FOUND, { status: 404 }); }),
      http.get("*/api/v1/clients/reviews/9/", () => HttpResponse.json({
        id: 9, client: 1, client_code: "CFS-00001", status: "DRAFT", review_date: "2026-10-30", notes: "", submitted_at: null, decided_at: null, decision_remarks: "",
        version: 1, snapshot: [], can_decide: false, revisions_count: 0, proposer_name: "Ravi RM", official, portfolio_version: 7, stale: false, revisions: [], decisions: [],
        capabilities: { can_edit_draft: true, can_submit: true, can_revise: false, can_recommend: false, can_return: false, can_final_decide: false, can_accept: false },
      })),
      http.get("*/api/v1/crm/flows/", () => HttpResponse.json({ code: "permission_denied", message: "No.", fields: {} }, { status: 403 })),
      ...clientHistoryHandlers(),
    );
    renderApp("/clients/reviews/9");
    expect(await screen.findByRole("group", { name: "Proposal for AUM" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add Another Product" })).toBeNull();
    expect(changesAsked).toBe(false);
  });
});
