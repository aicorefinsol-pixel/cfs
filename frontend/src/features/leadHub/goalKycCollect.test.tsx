import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { LeadBlock, RmDocumentRequestView } from "./leadHubApi";

const emp = (id: number, n: string) => ({ id, full_name: n });
const block = (over: Partial<LeadBlock> = {}): LeadBlock => ({
  lead_no: "LD-000005", workflow: "RM_FIRST", origin: "EMPLOYEE", assigned_rm: emp(8, "Rhea RM"), existing_client: null, parent: null, requests: [],
  slas: [], abilities: {}, work_credits: [], role_of_viewer: "rm", journey: null, proposals: [], ...over,
});
const ws = (lead: LeadBlock) => ({ id: 5, version: 4, lead, info: { stage: "CONTACTED", status: "IN_PROGRESS", name: "Meera Shah" }, business_transactions: [], insurance_record: null, credit: null });
const serve = (lead: LeadBlock) => [
  http.get("*/api/v1/sourcing/prospects/5/workspace/", () => HttpResponse.json(ws(lead))),
  http.get("*/api/v1/sourcing/prospects/5/events/", () => HttpResponse.json([])),
];
const PP = { goal_planning: false, goal_planning_at: null, goal_planning_note: "", selected_product: null, options: ["SIP", "LUMPSUM", "LOAN", "INSURANCE"] };

describe("RM Purpose / Product: Goal Planning and mandatory product selection", () => {
  it("shows Goal Planning, posts it with the lead version and stays on the stage", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(signedInAs("Relationship Manager"), ...serve(block({ abilities: { can_goal_plan: true, can_select_product: true }, purpose_product: PP })),
      http.post("*/api/v1/lead-management/5/rm/goal-planning/", async ({ request }) => { posted.push((await request.json()) as Record<string, unknown>); return HttpResponse.json({ ok: true }); }));
    renderApp("/business-leads/5");
    const form = await screen.findByRole("form", { name: "Goal Planning" });
    await userEvent.type(within(form).getByLabelText("Goal Planning note"), "Retirement");
    await userEvent.click(within(form).getByRole("button", { name: "Save Goal Planning" }));
    await waitFor(() => expect(posted).toEqual([{ version: 4, note: "Retirement" }]));
    expect(screen.queryByRole("form", { name: "Propose a product" })).not.toBeInTheDocument();  // no automatic move to the next stage
  });

  it("blocks the next stage until a product is selected after Goal Planning", async () => {
    server.use(signedInAs("Relationship Manager"), ...serve(block({
      abilities: { can_goal_plan: true, can_select_product: true, can_propose: true }, purpose_product: { ...PP, goal_planning: true, goal_planning_at: "2026-12-12T05:00:00Z" } })));
    renderApp("/business-leads/5");
    expect(await screen.findByText(/Next stage is blocked: select a product/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Propose a product" })).not.toBeInTheDocument();
  });

  it("offers all four products and unblocks the proposal once one is selected", async () => {
    const posted: Record<string, unknown>[] = [];
    const lead = block({ abilities: { can_goal_plan: true, can_select_product: true }, purpose_product: { ...PP, goal_planning: true, goal_planning_at: "2026-12-12T05:00:00Z" } });
    server.use(signedInAs("Relationship Manager"), ...serve(lead),
      http.post("*/api/v1/lead-management/5/rm/select-product/", async ({ request }) => { posted.push((await request.json()) as Record<string, unknown>); return HttpResponse.json({ ok: true }); }));
    renderApp("/business-leads/5");
    const form = await screen.findByRole("form", { name: "Select the product" });
    await userEvent.click(within(form).getByRole("combobox", { name: /Product/ }));
    expect((await screen.findAllByRole("option")).map((o) => o.textContent)).toEqual(["SIP", "LUMPSUM", "LOAN", "INSURANCE"]);
    await userEvent.click(screen.getByRole("option", { name: "LOAN" }));
    await userEvent.click(within(form).getByRole("button", { name: "Save product" }));
    await waitFor(() => expect(posted).toEqual([{ version: 4, product: "LOAN" }]));
  });

  it("shows the selected product and, once proposed, the existing proposal form is the only way on", async () => {
    server.use(signedInAs("Relationship Manager"), ...serve(block({
      abilities: { can_propose: true }, purpose_product: { ...PP, goal_planning: true, goal_planning_at: "2026-12-12T05:00:00Z", selected_product: "SIP" } })));
    renderApp("/business-leads/5");
    expect(await screen.findByText(/Product: SIP/)).toBeInTheDocument();
    expect(await screen.findByRole("form", { name: "Propose a product" })).toBeInTheDocument();
    expect(screen.queryByText(/Next stage is blocked/)).not.toBeInTheDocument();
  });
});

const req = (over: Partial<RmDocumentRequestView> = {}): RmDocumentRequestView => ({
  id: 1, status: "ACTIVE", task_id: 9, task_reference: "T-000009", task_status: "PENDING", completed: false, rm: emp(8, "Rhea RM"),
  requested_by: "Omkar Ops", requested_at: "2026-12-12T05:00:00Z", required_documents: "PAN card", files: [], ...over,
});
const ops = (over: Partial<LeadBlock> = {}) => block({ workflow: "OPS_REQUEST", role_of_viewer: "processor", parent: { id: 4, lead_no: "LD-000004" }, ...over });

describe("Operations: KYC status and Collect From RM", () => {
  it("asks KYC YES/NO first and posts the answer", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(signedInAs("Employee"), ...serve(ops({ abilities: { can_record_kyc: true }, kyc_status: null })),
      http.post("*/api/v1/lead-management/5/ops/kyc/", async ({ request }) => { posted.push((await request.json()) as Record<string, unknown>); return HttpResponse.json({ ok: true }); }));
    renderApp("/business-leads/5");
    const form = await screen.findByRole("form", { name: "KYC status" });
    expect(screen.queryByRole("form", { name: "Documents collected" })).not.toBeInTheDocument();
    await userEvent.click(within(form).getByRole("combobox", { name: /Is KYC already done/ }));
    expect((await screen.findAllByRole("option")).map((o) => o.textContent)).toEqual(["YES", "NO"]);
    await userEvent.click(screen.getByRole("option", { name: "YES" }));
    await userEvent.click(within(form).getByRole("button", { name: "Save KYC status" }));
    await waitFor(() => expect(posted).toEqual([{ version: 4, status: "YES" }]));
  });

  it("KYC YES: documents are skipped, so neither the documents form nor Collect From RM is offered", async () => {
    server.use(signedInAs("Employee"), ...serve(ops({ kyc_status: "YES", abilities: { can_onboard: true } })));
    renderApp("/business-leads/5");
    expect(await screen.findByText(/KYC status: YES \(document collection skipped\)/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Collect From RM" })).not.toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Documents collected" })).not.toBeInTheDocument();
    expect(screen.getByRole("form", { name: "Client onboarded" })).toBeInTheDocument();
  });

  it("KYC NO: Document Collection is mandatory and Collect From RM posts the required documents", async () => {
    const posted: Record<string, unknown>[] = [];
    server.use(signedInAs("Employee"), ...serve(ops({ kyc_status: "NO", abilities: { can_complete_documents: true, can_collect_from_rm: true } })),
      http.post("*/api/v1/lead-management/5/ops/collect-from-rm/", async ({ request }) => { posted.push((await request.json()) as Record<string, unknown>); return HttpResponse.json({ ok: true }); }));
    renderApp("/business-leads/5");
    expect(await screen.findByRole("form", { name: "Documents collected" })).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Collect From RM" });
    await userEvent.type(within(form).getByLabelText(/Documents the RM must collect/), "PAN card");
    await userEvent.click(within(form).getByRole("button", { name: "Collect From RM" }));
    await waitFor(() => expect(posted).toEqual([{ version: 4, required_documents: "PAN card" }]));
  });

  it("Operations sees the request status and the files the RM submitted", async () => {
    server.use(signedInAs("Employee"), ...serve(ops({ kyc_status: "NO", abilities: {}, rm_document_requests: [
      req({ completed: true, task_status: "COMPLETED", files: [{ id: 3, filename: "pan.pdf", size_bytes: 10, uploaded_at: "2026-12-12T07:00:00Z", uploaded_by: "Rhea RM" }] })] })));
    renderApp("/business-leads/5");
    const table = await screen.findByRole("table", { name: "Document requests to the RM" });
    expect(within(table).getByText("T-000009")).toBeInTheDocument();
    expect(within(table).getByText("Completed")).toBeInTheDocument();
    expect(within(table).getByRole("link", { name: "pan.pdf" })).toHaveAttribute("href", "/api/v1/lead-management/5/ops/rm-documents/3/download/");
  });

  it("shows an awaiting-RM request and no Collect From RM while one is active", async () => {
    server.use(signedInAs("Employee"), ...serve(ops({ kyc_status: "NO", abilities: { can_complete_documents: true, can_collect_from_rm: false }, rm_document_requests: [req()] })));
    renderApp("/business-leads/5");
    expect(await screen.findByText("Awaiting RM")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Collect From RM" })).not.toBeInTheDocument();
  });
});
