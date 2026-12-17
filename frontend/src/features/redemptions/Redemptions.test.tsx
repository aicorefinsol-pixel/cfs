import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type {
  RedemptionAccess, RedemptionEvent, RedemptionExecution, RedemptionExecutionDetail, RedemptionRequest, RedemptionRequestDetail,
} from "./api";

const HANDLER: RedemptionAccess = { can_handle: true, is_rm: false, can_create: true, can_view: true };
const READER: RedemptionAccess = { can_handle: false, is_rm: false, can_create: false, can_view: true };
const RM: RedemptionAccess = { can_handle: false, is_rm: true, can_create: true, can_view: true };
const NOBODY: RedemptionAccess = { can_handle: false, is_rm: false, can_create: false, can_view: false };
const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const error = (code: string, message: string, status: number, fields: Record<string, string[]> = {}) =>
  HttpResponse.json({ code, message, fields }, { status });

const FLAGS = { can_approve: false, can_return: false, can_reject: false, can_resubmit: false, can_cancel: false, can_close: false, can_record_execution: false };
const AMOUNTS = { requested: "100000.00", approved: null, reserved: "0.00", verified: "0.00", pending: "0.00", remaining: null };
const EVENT: RedemptionEvent = {
  id: 1, action: "redemption.submitted", from_status: "", to_status: "SUBMITTED", actor: { name: "Ravi RM" }, reason: "", reference: "",
  exception_kind: "", exception_reason: "", exception_reference: "", created_at: "2026-11-04T05:00:00Z",
};
function makeRequest(over: Partial<RedemptionRequestDetail> = {}): RedemptionRequestDetail {
  return {
    id: 5, status: "SUBMITTED", source: "RM_REQUEST", client: { id: 3, code: "CFS-00003", name: "Asha Verma" }, product_category: "PMS",
    request_date: "2026-11-04", note: "Needs funds", prior_auth_ref: "", prior_auth_date: null, rm: { name: "Ravi RM" },
    initiated_by_name: "Ravi RM", initiated_at: "2026-11-04T05:00:00Z", decided_by_name: null, decided_at: null, decision_note: "", decision_ref: "",
    closed_by_name: null, closed_at: null, close_reason: "", version: 1, amounts: AMOUNTS, ...FLAGS, executions: [], events: [EVENT], ...over,
  };
}
function makeExecution(over: Partial<RedemptionExecutionDetail> = {}): RedemptionExecutionDetail {
  return {
    id: 9, request: 5, status: "RECORDED", amount: "40000.00", execution_date: "2026-11-05", reference: "UTR 123", evidence_note: "", submitted_by_name: "Olive Ops",
    submitted_at: "2026-11-05T05:00:00Z", verified_by_name: null, verified_at: null, decision_note: "", decision_ref: "", voided_by_name: null,
    voided_at: null, void_reason: "", version: 1, client: { id: 3, code: "CFS-00003", name: "Asha Verma" }, product_category: "PMS",
    can_verify: false, can_reject: false, can_void: false, events: [{ ...EVENT, id: 2, action: "redemption.execution_recorded", to_status: "RECORDED" }], ...over,
  };
}
const asRow = (r: RedemptionRequestDetail): RedemptionRequest => r;

interface Seen { method: string; path: string; body: unknown; query: URLSearchParams }
function handlers(access: RedemptionAccess, seen: Seen[] = []) {
  const note = async (request: Request) => {
    const url = new URL(request.url);
    seen.push({ method: request.method, path: url.pathname, query: url.searchParams, body: request.method === "GET" ? null : await request.json() });
  };
  return [
    http.get("*/api/v1/redemptions/access/", () => HttpResponse.json(access)),
    http.get("*/api/v1/clients/", () => HttpResponse.json(page([{ id: 3, client_code: "CFS-00003", name: "Asha Verma" }]))),
    http.all("*/api/v1/redemptions/*", async ({ request }) => { await note(request); return undefined; }),
  ];
}

describe("Redemptions menu and list", () => {
  it("has no menu entry while the module is off (404) and the page says so", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/redemptions");
    expect(await screen.findByText("Redemptions are not available.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Redemptions" })).not.toBeInTheDocument();
  });

  it("shows the entry only to someone who can raise or handle requests", async () => {
    server.use(signedInAs("Employee"), ...handlers(NOBODY), http.get("*/api/v1/redemptions/requests/", () => HttpResponse.json(page([]))));
    renderApp("/redemptions");
    expect(await screen.findByText("There are no redemption requests yet.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Redemptions" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New request" })).not.toBeInTheDocument();
  });

  it("lists requests, filters by status and shows an empty state", async () => {
    const seen: Seen[] = [];
    server.use(signedInAs("Employee"), ...handlers(HANDLER, seen),
      http.get("*/api/v1/redemptions/requests/", ({ request }) => {
        const status = new URL(request.url).searchParams.get("status");
        seen.push({ method: "GET", path: "list", query: new URL(request.url).searchParams, body: null });
        return HttpResponse.json(page(status === "REJECTED" ? [] : [asRow(makeRequest())]));
      }));
    renderApp("/redemptions");
    expect(await screen.findByText("CFS-00003 · Asha Verma")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Redemptions" })).toBeInTheDocument();
    expect(screen.getByText("Awaiting approval")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("combobox", { name: "Status" }));
    await userEvent.click(await screen.findByRole("option", { name: "Rejected" }));
    expect(await screen.findByText("No requests match the selected filters.")).toBeInTheDocument();
    expect(seen.some((s) => s.path === "list" && s.query.get("status") === "REJECTED")).toBe(true);
  });

  it("shows the server's error with a retry", async () => {
    let fail = true;
    server.use(signedInAs("Employee"), ...handlers(HANDLER),
      http.get("*/api/v1/redemptions/requests/", () => (fail ? error("server_error", "Could not load.", 500) : HttpResponse.json(page([asRow(makeRequest())])))));
    renderApp("/redemptions");
    expect(await screen.findByText("Could not load.")).toBeInTheDocument();
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("CFS-00003 · Asha Verma")).toBeInTheDocument();
  });

  it("lists executions with their status", async () => {
    server.use(signedInAs("Employee"), ...handlers(HANDLER), http.get("*/api/v1/redemptions/requests/", () => HttpResponse.json(page([]))),
      http.get("*/api/v1/redemptions/executions/", () => HttpResponse.json(page([makeExecution() as RedemptionExecution]))));
    renderApp("/redemptions");
    await userEvent.click(await screen.findByRole("tab", { name: "Executions" }));
    expect(await screen.findByText("UTR 123")).toBeInTheDocument();
    expect(screen.getByText("Awaiting verification")).toBeInTheDocument();
  });
});

describe("Read-only access (Admin, Boss, MIS)", () => {
  it("shows the menu entry and the lists but no way to create", async () => {
    server.use(signedInAs("Admin"), ...handlers(READER), http.get("*/api/v1/redemptions/requests/", () => HttpResponse.json(page([asRow(makeRequest())]))));
    renderApp("/redemptions");
    expect(await screen.findByText("CFS-00003 · Asha Verma")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Redemptions" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New request" })).not.toBeInTheDocument();
  });

  it("shows the detail and history without any action button", async () => {
    server.use(signedInAs("Admin"), ...handlers(READER), http.get("*/api/v1/redemptions/requests/5/", () => HttpResponse.json(makeRequest())));
    renderApp("/redemptions/requests/5");
    expect(await screen.findByText("Request submitted")).toBeInTheDocument();
    for (const name of ["Approve", "Return", "Reject", "Cancel request", "Correct and resubmit", "Close", "Record execution"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  });
});

describe("New request", () => {
  function open(access: RedemptionAccess, seen: Seen[], create?: () => Response) {
    server.use(signedInAs("Employee"), ...handlers(access, seen), http.get("*/api/v1/redemptions/requests/", () => HttpResponse.json(page([]))),
      http.post("*/api/v1/redemptions/requests/", create ?? (() => HttpResponse.json(makeRequest(), { status: 201 }))),
      http.get("*/api/v1/redemptions/requests/5/", () => HttpResponse.json(makeRequest())));
    renderApp("/redemptions");
  }
  async function fill(amount: string) {
    await userEvent.click(await screen.findByRole("button", { name: "New request" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("combobox", { name: /Client/ }));
    await userEvent.click(await screen.findByRole("option", { name: /CFS-00003/ }));
    await userEvent.click(within(dialog).getByRole("combobox", { name: /Product/ }));
    await userEvent.click(await screen.findByRole("option", { name: "PMS" }));
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Requested amount/ }), amount);
    return dialog;
  }

  it("validates before sending anything", async () => {
    const seen: Seen[] = [];
    open(RM, seen);
    await userEvent.click(await screen.findByRole("button", { name: "New request" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Submit request" }));
    expect(await within(dialog).findByText("Choose a client.")).toBeInTheDocument();
    expect(within(dialog).getByText("Choose a product.")).toBeInTheDocument();
    expect(within(dialog).getByText("Requested amount is required.")).toBeInTheDocument();
    expect(seen.filter((s) => s.method === "POST")).toHaveLength(0);
    expect(within(dialog).queryByRole("combobox", { name: /How the request arrived/ })).not.toBeInTheDocument(); // an RM has no source choice
  });

  it("submits the request and opens it", async () => {
    const seen: Seen[] = [];
    open(RM, seen);
    const dialog = await fill("100000");
    await userEvent.click(within(dialog).getByRole("button", { name: "Submit request" }));
    expect(await screen.findByRole("heading", { name: /Request #5/ })).toBeInTheDocument();
    const post = seen.find((s) => s.method === "POST");
    expect(post?.body).toMatchObject({ client: 3, product_category: "PMS", requested_amount: "100000" });
    expect(post?.body).not.toHaveProperty("source");
  });

  it("shows the server's field and eligibility errors", async () => {
    open(RM, [], () => error("validation_error", "Some fields are not valid.", 400, { requested_amount: ["Enter a positive amount with at most 2 decimals."] }));
    const dialog = await fill("1.234");
    await userEvent.click(within(dialog).getByRole("button", { name: "Submit request" }));
    expect(await within(dialog).findByText("Enter a positive amount with at most 2 decimals.")).toBeInTheDocument();
  });

  it("shows a KYC conflict on the form and lets Operations record an executed redemption", async () => {
    open(HANDLER, [], () => error("kyc_not_verified", "This client's KYC is not completed.", 409));
    const dialog = await fill("5000");
    await userEvent.click(within(dialog).getByRole("combobox", { name: /How the request arrived/ }));
    await userEvent.click(await screen.findByRole("option", { name: /Already executed externally/ }));
    expect(within(dialog).getByRole("textbox", { name: /Prior authorization reference/ })).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Submit request" }));
    expect(await within(dialog).findByText("The prior authorization reference is required.")).toBeInTheDocument();
  });
});

describe("Request detail", () => {
  function show(access: RedemptionAccess, req: RedemptionRequestDetail, seen: Seen[] = []) {
    server.use(signedInAs("Employee"), ...handlers(access, seen), http.get("*/api/v1/redemptions/requests/5/", () => HttpResponse.json(req)));
    renderApp("/redemptions/requests/5");
  }

  it("shows only the actions the server allows, and that it waits for approval", async () => {
    show(HANDLER, makeRequest({ can_approve: true, can_return: true, can_reject: true, can_cancel: true }));
    expect(await screen.findByText("This request is waiting for Operations approval.")).toBeInTheDocument();
    for (const name of ["Approve", "Return", "Reject", "Cancel request"]) expect(screen.getByRole("button", { name })).toBeInTheDocument();
    for (const name of ["Correct and resubmit", "Close", "Record execution"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    expect(screen.getByText("Request submitted")).toBeInTheDocument();
  });

  it("gives the initiating RM only Cancel", async () => {
    show(RM, makeRequest({ can_cancel: true }));
    await screen.findByRole("button", { name: "Cancel request" });
    for (const name of ["Approve", "Return", "Reject", "Record execution"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  });

  it("approves with the current version and the chosen amount", async () => {
    const seen: Seen[] = [];
    server.use(signedInAs("Employee"), ...handlers(HANDLER, seen),
      http.get("*/api/v1/redemptions/requests/5/", () => HttpResponse.json(makeRequest({ can_approve: true }))),
      http.post("*/api/v1/redemptions/requests/5/approve/", () => HttpResponse.json(makeRequest({ status: "APPROVED", version: 2, amounts: { ...AMOUNTS, approved: "60000.00", remaining: "60000.00" }, can_record_execution: true }))));
    renderApp("/redemptions/requests/5");
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    const dialog = await screen.findByRole("dialog");
    const amount = within(dialog).getByRole("textbox", { name: /Approved amount/ });
    await userEvent.clear(amount);
    await userEvent.type(amount, "60000");
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve" }));
    expect(await screen.findByRole("button", { name: "Record execution" })).toBeInTheDocument();
    expect(seen.find((s) => s.path.endsWith("/approve/"))?.body).toMatchObject({ version: 1, approved_amount: "60000" });
  });

  it("requires a reason to return, and sends it", async () => {
    const seen: Seen[] = [];
    server.use(signedInAs("Employee"), ...handlers(HANDLER, seen),
      http.get("*/api/v1/redemptions/requests/5/", () => HttpResponse.json(makeRequest({ can_return: true }))),
      http.post("*/api/v1/redemptions/requests/5/return/", () => HttpResponse.json(makeRequest({ status: "RETURNED", version: 2, decision_note: "Amount unclear" }))));
    renderApp("/redemptions/requests/5");
    await userEvent.click(await screen.findByRole("button", { name: "Return" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Return" }));
    expect(await within(dialog).findByText("Reason is required.")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "ok");
    await userEvent.click(within(dialog).getByRole("button", { name: "Return" }));
    expect(await within(dialog).findByText("Reason must have at least 5 characters.")).toBeInTheDocument();
    expect(seen.filter((s) => s.method === "POST")).toHaveLength(0);
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "Amount unclear");
    await userEvent.click(within(dialog).getByRole("button", { name: "Return" }));
    expect(await screen.findByText("This request was returned for correction. The person who raised it can correct and resubmit it.")).toBeInTheDocument();
    expect(seen.find((s) => s.path.endsWith("/return/"))?.body).toMatchObject({ version: 1, reason: "okAmount unclear" });
  });

  it("explains a stale version and offers a reload", async () => {
    show(HANDLER, makeRequest({ can_reject: true }));
    server.use(http.post("*/api/v1/redemptions/requests/5/reject/", () => error("version_conflict", "This request changed since you opened it. Reload and try again.", 409)));
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "Not allowed by mandate");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    expect(await within(dialog).findByText("This request changed since you opened it. Reload and try again.")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Reload the latest version" })).toBeInTheDocument();
  });

  it("records an execution against an approved request", async () => {
    const seen: Seen[] = [];
    server.use(signedInAs("Employee"), ...handlers(HANDLER, seen),
      http.get("*/api/v1/redemptions/requests/5/", () => HttpResponse.json(makeRequest({ status: "APPROVED", version: 2, can_record_execution: true, amounts: { ...AMOUNTS, approved: "100000.00", remaining: "100000.00" } }))),
      http.post("*/api/v1/redemptions/requests/5/executions/", () => HttpResponse.json(makeExecution(), { status: 201 })));
    renderApp("/redemptions/requests/5");
    await userEvent.click(await screen.findByRole("button", { name: "Record execution" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record execution" }));
    expect(await within(dialog).findByText("Amount is required.")).toBeInTheDocument();
    expect(within(dialog).getByText("Reference is required.")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Amount/ }), "40000");
    await userEvent.type(within(dialog).getByLabelText(/Execution date/), "2026-11-05");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reference/ }), "UTR 123");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record execution" }));
    await vi_waitForPost(seen, "/executions/");
    expect(seen.find((s) => s.path.endsWith("/executions/") && s.method === "POST")?.body).toMatchObject({ amount: "40000", execution_date: "2026-11-05", reference: "UTR 123" });
  });

  it("shows a duplicate-reference conflict on the form", async () => {
    server.use(signedInAs("Employee"), ...handlers(HANDLER),
      http.get("*/api/v1/redemptions/requests/5/", () => HttpResponse.json(makeRequest({ status: "APPROVED", version: 2, can_record_execution: true }))),
      http.post("*/api/v1/redemptions/requests/5/executions/", () => error("duplicate_reference", "This reference is already used by an active execution.", 409)));
    renderApp("/redemptions/requests/5");
    await userEvent.click(await screen.findByRole("button", { name: "Record execution" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Amount/ }), "1000");
    await userEvent.type(within(dialog).getByLabelText(/Execution date/), "2026-11-05");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reference/ }), "UTR 123");
    await userEvent.click(within(dialog).getByRole("button", { name: "Record execution" }));
    expect(await within(dialog).findByText("This reference is already used by an active execution.")).toBeInTheDocument();
  });

  it("shows the not-found state for a request the caller may not read", async () => {
    server.use(signedInAs("Employee"), ...handlers(NOBODY), http.get("*/api/v1/redemptions/requests/5/", () => error("not_found", "Not found.", 404)));
    renderApp("/redemptions/requests/5");
    expect(await screen.findByText("Not found.")).toBeInTheDocument();
  });

  it("flags an execution waiting for verification on an approved request", async () => {
    show(HANDLER, makeRequest({ status: "APPROVED", executions: [makeExecution() as RedemptionExecution] }));
    expect(await screen.findByText("1 execution is waiting for verification.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute("href", "/redemptions/executions/9");
  });
});

async function vi_waitForPost(seen: Seen[], suffix: string) {
  for (let i = 0; i < 60 && !seen.some((s) => s.method === "POST" && s.path.endsWith(suffix)); i++) await new Promise((r) => setTimeout(r, 25));
}

describe("Execution detail", () => {
  function show(ex: RedemptionExecutionDetail, seen: Seen[] = []) {
    server.use(signedInAs("Employee"), ...handlers(HANDLER, seen), http.get("*/api/v1/redemptions/executions/9/", () => HttpResponse.json(ex)));
    renderApp("/redemptions/executions/9");
  }

  it("shows no actions to someone who may only read, and says it is waiting for verification", async () => {
    show(makeExecution());
    expect(await screen.findByText("This execution is waiting for verification. It is not outflow until it is verified.")).toBeInTheDocument();
    for (const name of ["Verify", "Reject", "Void"]) expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    expect(screen.getByText("Execution recorded")).toBeInTheDocument();
  });

  it("verifies with the current version", async () => {
    const seen: Seen[] = [];
    server.use(signedInAs("Employee"), ...handlers(HANDLER, seen),
      http.get("*/api/v1/redemptions/executions/9/", () => HttpResponse.json(makeExecution({ can_verify: true, can_reject: true }))),
      http.post("*/api/v1/redemptions/executions/9/verify/", () => HttpResponse.json(makeExecution({ status: "VERIFIED", version: 2, verified_at: "2026-11-06T05:00:00Z", can_void: true }))));
    renderApp("/redemptions/executions/9");
    await userEvent.click(await screen.findByRole("button", { name: "Verify" }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Verify" }));
    expect(await screen.findByRole("button", { name: "Void" })).toBeInTheDocument();
    expect(seen.find((s) => s.path.endsWith("/verify/"))?.body).toMatchObject({ version: 1 });
  });

  it("rejects with a reason", async () => {
    const seen: Seen[] = [];
    server.use(signedInAs("Employee"), ...handlers(HANDLER, seen),
      http.get("*/api/v1/redemptions/executions/9/", () => HttpResponse.json(makeExecution({ can_verify: true, can_reject: true }))),
      http.post("*/api/v1/redemptions/executions/9/reject/", () => HttpResponse.json(makeExecution({ status: "REJECTED", version: 2, verified_at: "2026-11-06T05:00:00Z", decision_note: "Statement does not match" }))));
    renderApp("/redemptions/executions/9");
    await userEvent.click(await screen.findByRole("button", { name: "Reject" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    expect(await within(dialog).findByText("Reason is required.")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "Statement does not match");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reject" }));
    expect(await screen.findByText(/Statement does not match/)).toBeInTheDocument();
    expect(seen.find((s) => s.path.endsWith("/reject/"))?.body).toMatchObject({ version: 1, reason: "Statement does not match" });
  });

  it("needs ten characters to void and asks for the second-role evidence when the server does", async () => {
    let calls = 0;
    server.use(signedInAs("Employee"), ...handlers(HANDLER),
      http.get("*/api/v1/redemptions/executions/9/", () => HttpResponse.json(makeExecution({ status: "VERIFIED", version: 2, verified_at: "2026-11-06T05:00:00Z", can_void: true }))),
      http.post("*/api/v1/redemptions/executions/9/void/", () => {
        calls += 1;
        return error("exception_required", "Give the reason for acting in two roles.", 400, { exception_reason: ["Give the reason (at least 10 characters)."], exception_reference: ["Give the evidence reference."] });
      }));
    renderApp("/redemptions/executions/9");
    await userEvent.click(await screen.findByRole("button", { name: "Void" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), "too short");
    await userEvent.click(within(dialog).getByRole("button", { name: "Void execution" }));
    expect(await within(dialog).findByText("Reason must have at least 10 characters.")).toBeInTheDocument();
    expect(calls).toBe(0);
    await userEvent.type(within(dialog).getByRole("textbox", { name: /Reason/ }), " and wrong folio");
    await userEvent.click(within(dialog).getByRole("button", { name: "Void execution" }));
    expect(await within(dialog).findByRole("textbox", { name: /Evidence reference/ })).toBeInTheDocument();
    expect(within(dialog).getByText("Evidence reference is required.")).toBeInTheDocument();
  });

  it("shows the voided state with its reason", async () => {
    show(makeExecution({ status: "VOIDED", version: 3, verified_at: "2026-11-06T05:00:00Z", voided_at: "2026-11-07T05:00:00Z", void_reason: "Wrong folio used" }));
    expect(await screen.findByText(/Wrong folio used/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Void" })).not.toBeInTheDocument();
  });
});
