import { screen, waitFor, within, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { Workspace } from "./sourcingApi";

const emp = (id: number, n: string) => ({ id, full_name: n });
const ABIL = {
  can_work: true, can_assign: false, can_claim: false, can_select_rm: true, can_submit_evidence: true, can_reopen: false,
  can_reverse: false, can_manage_followups: true, read_only: false,
};
function ws(over: Partial<Workspace> = {}, info: Partial<Workspace["info"]> = {}): Workspace {
  return {
    id: 5, version: 3,
    info: {
      name: "Meera Shah", mobile: "9876543210", product: "SIP", product_label: "SIP", source_employee: emp(7, "Ravi Source"),
      processing_department: { code: "OPS", name: "Operations" }, processing_employee: emp(9, "Olive Ops"), client_owner: null,
      expected_value: null, details: "", stage: "ASSIGNED", stage_label: "Assigned", status: "ASSIGNED", status_label: "Assigned",
      close_reason: "", created_at: "2026-12-01T05:00:00Z", last_activity: null, ...info,
    },
    flow: [
      { code: "ASSIGNED", label: "Assigned", kind: "system" }, { code: "DOCS_COLLECTED", label: "Documents collected", kind: "manual" },
      { code: "VERIFIED", label: "Verified", kind: "system" },
    ],
    stage_options: [{ code: "DOCS_COLLECTED", label: "Documents collected" }], abilities: ABIL,
    contacts: [], followups: [], assignments: [], documents: [], evidence: [], client: null, credit: null,
    assignable_employees: [], relationship_managers: [{ id: 21, full_name: "Rhea RM", department: "RM" }, { id: 22, full_name: "Rohan RM", department: "RM" }],
    ...over,
  };
}
const serve = (w: Workspace) => [
  http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json(w)),
  http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([
    { id: "a", origin: "sourcing", kind: "SUBMITTED", old_status: "", new_status: "SUBMITTED", note: "", actor_name: "Ravi Source", created_at: "2026-12-01T05:00:00Z" },
  ])),
];

describe("Prospect workspace", () => {
  it("shows info, timeline with actor, and never offers Verified/Completed as a stage", async () => {
    server.use(signedInAs("Employee"), ...serve(ws()));
    renderApp("/business-leads/5/work");
    expect(await screen.findByRole("heading", { name: "Meera Shah" })).toBeInTheDocument();
    expect(await screen.findByText(/Ravi Source/, { selector: "li *" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("combobox", { name: /Move to stage/ }));
    expect(await screen.findByRole("option", { name: "Documents collected" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Verified|Completed/ })).not.toBeInTheDocument();
  });

  it("selecting an RM by button posts the choice and confirms it; completion form is blocked until then", async () => {
    const posted: unknown[] = [];
    server.use(signedInAs("Employee"), ...serve(ws()),
      http.post("*/api/v1/sourcing/prospects/5/client-owner/", async ({ request }) => {
        posted.push(await request.json());
        return HttpResponse.json({ id: 5 });
      }));
    renderApp("/business-leads/5/work");
    expect(await screen.findByText(/Select the Relationship Manager above/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Submit evidence and complete" })).toBeDisabled();
    await userEvent.click(await screen.findByRole("button", { name: /Select Rhea RM as Relationship Manager/ }));
    await waitFor(() => expect(posted).toEqual([{ version: 3, rm: 21, reason: "" }]));
    expect(await screen.findByText(/Rhea RM is now the client owner/)).toBeInTheDocument();
  });

  it("dragging the prospect card onto an RM card selects that RM", async () => {
    const posted: unknown[] = [];
    server.use(signedInAs("Employee"), ...serve(ws()),
      http.post("*/api/v1/sourcing/prospects/5/client-owner/", async ({ request }) => {
        posted.push(await request.json());
        return HttpResponse.json({ id: 5 });
      }));
    renderApp("/business-leads/5/work");
    const card = await screen.findByTestId("prospect-card");
    const target = screen.getByTestId("rm-card-22");
    const dt = { setData: () => undefined, effectAllowed: "" };
    fireEvent.dragStart(card, { dataTransfer: dt });
    fireEvent.dragOver(target, { dataTransfer: dt });
    fireEvent.drop(target, { dataTransfer: dt });
    await waitFor(() => expect(posted).toEqual([{ version: 3, rm: 22, reason: "" }]));
    expect(await screen.findByText(/Rohan RM is now the client owner/)).toBeInTheDocument();
  });

  it("evidence submission shows the server's specific error and completes nothing", async () => {
    server.use(signedInAs("Employee"), ...serve(ws({}, { client_owner: emp(21, "Rhea RM") })),
      http.post("*/api/v1/sourcing/prospects/5/evidence/", () => HttpResponse.json(
        { code: "validation_error", message: "Evidence not accepted.", fields: { instalment_amount: ["Enter a monthly instalment above zero."] } }, { status: 400 })));
    renderApp("/business-leads/5/work");
    await userEvent.type(await screen.findByLabelText(/SIP folio/), "FOL-1");
    await userEvent.type(screen.getByLabelText(/First instalment cleared on/), "2026-12-01");
    await userEvent.type(screen.getByLabelText(/Monthly instalment/), "0");
    await userEvent.type(screen.getByLabelText(/Supporting proof/), "mandate.pdf");
    await userEvent.click(screen.getByRole("button", { name: "Submit evidence and complete" }));
    expect(await screen.findByText("Enter a monthly instalment above zero.")).toBeInTheDocument();
    expect(screen.queryByText(/Verified and completed\b/)).not.toBeInTheDocument();
  });

  it("a successful submission is described as automatic: no verifier step", async () => {
    server.use(signedInAs("Employee"), ...serve(ws({}, { client_owner: emp(21, "Rhea RM") })),
      http.post("*/api/v1/sourcing/prospects/5/evidence/", () => HttpResponse.json({
        prospect_id: 5, status: "COMPLETED", stage: "VERIFIED", already_completed: false,
        client: { type: "crm", id: 3, code: "C-0003", name: "Meera Shah" }, credit: { state: "CREDITED", amount: "5000", quarter_start: "2026-10-01" },
      })));
    renderApp("/business-leads/5/work");
    expect(await screen.findByText(/No one else needs to approve it/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/SIP folio/), "FOL-1");
    await userEvent.type(screen.getByLabelText(/First instalment cleared on/), "2026-12-01");
    await userEvent.type(screen.getByLabelText(/Monthly instalment/), "5000");
    await userEvent.type(screen.getByLabelText(/Supporting proof/), "mandate.pdf");
    await userEvent.click(screen.getByRole("button", { name: "Submit evidence and complete" }));
    expect(await screen.findByText(/Verified and completed. Client C-0003/)).toBeInTheDocument();
    expect(screen.queryByText(/pending verification/i)).not.toBeInTheDocument();
  });

  it("the source employee sees a read-only page (no forms, no evidence, no RM board)", async () => {
    const abilities = { ...ABIL, can_work: false, can_select_rm: false, can_submit_evidence: false, can_manage_followups: false, read_only: true };
    server.use(signedInAs("Relationship Manager"), ...serve(ws({ abilities })));
    renderApp("/business-leads/5/work");
    expect(await screen.findByText(/Read-only/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Log call" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Submit evidence/ })).not.toBeInTheDocument();
    expect(screen.queryByTestId("prospect-card")).not.toBeInTheDocument();
  });

  it("flags overdue follow-ups", async () => {
    const followups = [{ id: 1, due_at: "2026-11-01T05:00:00Z", note: "Call back", status: "PENDING" as const, status_label: "Pending",
      assigned_employee: emp(9, "Olive Ops"), overdue: true, reschedule_reason: "", outcome: "", closed_at: null, rescheduled_from: null }];
    server.use(signedInAs("Employee"), ...serve(ws({ followups })));
    renderApp("/business-leads/5/work");
    const alert = await screen.findByRole("alert", { name: "" }).catch(() => null);
    expect(await screen.findByText(/1 follow-up is overdue/)).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Follow-ups" })).getByText("Overdue")).toBeInTheDocument();
    void alert;
  });

  it("Loan evidence posts the product fields and the confirmed amount", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(signedInAs("Employee"), ...serve(ws({}, { product: "LOAN", product_label: "Loan", client_owner: null,
      processing_department: { code: "LOAN", name: "Loan" } })),
      http.post("*/api/v1/sourcing/prospects/5/evidence/", async ({ request }) => {
        posted.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ prospect_id: 5, status: "COMPLETED", stage: "VERIFIED", already_completed: false,
          client: { type: "loan", id: 1, code: "LN-00001", name: "Meera Shah" }, credit: null });
      }));
    renderApp("/business-leads/5/work");
    expect(screen.queryByTestId("prospect-card")).not.toBeInTheDocument(); // Loan needs no RM
    await userEvent.type(await screen.findByLabelText(/Loan \/ disbursement reference/), "HL-1");
    await userEvent.type(screen.getByLabelText(/Disbursement date/), "2026-12-01");
    await userEvent.type(screen.getByLabelText(/Disbursed amount/), "2500000");
    await userEvent.type(screen.getByLabelText(/Loan product/), "Home loan");
    await userEvent.type(screen.getByLabelText(/Supporting proof/), "sanction.pdf");
    await userEvent.click(screen.getByRole("button", { name: "Submit evidence and complete" }));
    await waitFor(() => expect(posted).toHaveLength(1));
    expect(posted[0]).toMatchObject({ reference: "HL-1", event_date: "2026-12-01", amount: "2500000", category: "Home loan", proof_ref: "sanction.pdf" });
    expect(await screen.findByText(/Client LN-00001/)).toBeInTheDocument();
  });

  it("Insurance evidence needs the issued-policy confirmation before anything is sent", async () => {
    const posted: unknown[] = [];
    server.use(signedInAs("Employee"), ...serve(ws({}, { product: "INSURANCE", product_label: "Insurance", processing_department: { code: "INS", name: "Insurance" } })),
      http.get("*/api/v1/insurance/companies/", () => HttpResponse.json([{ id: 4, name: "Star Health", is_active: true }])),
      http.post("*/api/v1/sourcing/prospects/5/evidence/", async ({ request }) => { posted.push(await request.json()); return HttpResponse.json({}); }));
    renderApp("/business-leads/5/work");
    await userEvent.type(await screen.findByLabelText(/Policy number/), "P-1");
    await userEvent.click(screen.getByRole("button", { name: "Submit evidence and complete" }));
    expect(await screen.findByText("Confirm that the policy has been issued.")).toBeInTheDocument();
    expect(posted).toHaveLength(0);
  });
});

describe("Operations evidence form is compact (Dec 2026)", () => {
  it("keeps every mandatory field, lays related fields in a two-column grid and keeps the submit rules", async () => {
    server.use(signedInAs("Employee"), ...serve(ws({}, { client_owner: emp(21, "Rhea RM") })));
    renderApp("/business-leads/5/work");
    const folio = await screen.findByLabelText(/SIP folio/);
    for (const label of [/SIP folio/, /First instalment cleared on/, /Monthly instalment/, /Folio number/, /Scheme \/ fund house/, /Supporting proof/, /CRM transaction number/]) {
      expect(screen.getByLabelText(label)).toBeInTheDocument();
    }
    // the fields share ONE grid container instead of a long vertical stack
    const grid = folio.closest(".MuiFormControl-root")!.parentElement!;
    expect(getComputedStyle(grid).display).toBe("grid");
    // a mandatory field is still enforced before anything is sent
    await userEvent.click(screen.getByRole("button", { name: "Submit evidence and complete" }));
    expect(await screen.findByText(/Add the supporting proof reference/)).toBeInTheDocument();
  });
});
