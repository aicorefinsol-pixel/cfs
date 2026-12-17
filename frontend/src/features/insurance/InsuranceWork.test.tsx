/** Insurance work screens. The server enforces eligibility, independence and access; these tests
 * pin that the screen asks for the right proof, sends the right request and shows nothing the
 * server did not return. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { makeMe, server, signedInAs } from "../../test/server";
import { renderApp, renderWithProviders } from "../../test/utils";
import { CLIENT, page } from "./clientPolicy.fixtures";
import { clientPolicyKeys } from "./clientPolicyQueries";
import { IdentityLinkSection } from "./IdentityLink";
import { InsuranceWorkOversight } from "./InsuranceWorkOversight";
import type { Candidate, CrmLink, OversightRow, WorkDetail, WorkRow } from "./workApi";

const insuranceUser = () => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Insurance", {
  insurance_access: true })));

const ROW: WorkRow = { id: 7, kind: "NEW_BUSINESS", kind_label: "New business", status: "ASSIGNED", status_label: "Assigned",
  product: "Health insurance", submitted_at: "2026-12-01T05:00:00Z", waiting_days: 1, next_action: "Verify identity",
  version: 3, client_code: "CFS-00001", client_name: "Asha Verma", rm_name: "Ravi RM" };

const SAME_MOBILE: Candidate = { id: 21, name: "Family Member", mobile: "98765 43210", email: "",
  created_at: "2026-10-01T05:00:00Z", matched_on: ["mobile"], already_verified: false, identity_changed: false };
const EDITED: Candidate = { ...SAME_MOBILE, identity_changed: true,
  matched_on: ["verified before its name or mobile changed"] };
const NAME_ONLY: Candidate = { ...SAME_MOBILE, id: 22, name: "Asha Verma", mobile: "90000 00000", matched_on: ["name"] };

const DETAIL: WorkDetail = { ...ROW, crm: { client_code: "CFS-00001", name: "Asha Verma", mobile: "98765 43210",
  email: "", rm_name: "Ravi RM", transaction: 11, transaction_date: "2026-12-01", amount: "24000.00",
  frequency: "ANNUAL", reference: "POL-1", description: "" },
  can_decide: true, blocked_reason: null, legacy_record: null, candidates: [], links: [], history: [] };

const LINK: CrmLink = { id: 5, work_item: 7, insurance_client: null, insurance_client_name: null, client_code: "CFS-00001",
  crm_transaction: 11, method: "EXISTING_RECORD", method_label: "Existing record", status: "ACTIVE", evidence_ref: "ID 7",
  note: "", can_revoke: true, verified_by_name: "Meera", verified_at: "2026-12-01T06:00:00Z", revoked_by_name: null,
  revoked_at: null, revoke_reason: "" };

async function openItem(detail: WorkDetail, sent: { path: string; body: unknown }[] = []) {
  server.use(insuranceUser(),
    http.get("*/api/v1/insurance/work/", () => HttpResponse.json(page([ROW]))),
    http.get("*/api/v1/insurance/work/7/", () => HttpResponse.json(detail)),
    http.post("*/api/v1/insurance/work/7/:action/", async ({ request, params }) => {
      sent.push({ path: String(params.action), body: await request.json() });
      return HttpResponse.json({ ...ROW, version: 4 });
    }));
  const { queryClient } = renderApp("/insurance/work");
  await userEvent.click(await screen.findByRole("button", { name: "Open item 7" }));
  const dialog = await screen.findByRole("dialog", { name: "Insurance work #7" });
  await within(dialog).findByText("POL-1");
  return { ...within(dialog), queryClient };
}

describe("Reviewer queue", () => {
  it("is in the Insurance menu and lists assigned work", async () => {
    server.use(insuranceUser(), http.get("*/api/v1/insurance/work/", () => HttpResponse.json(page([ROW]))));
    renderApp("/insurance/work");
    expect(await screen.findByRole("heading", { level: 1, name: "Insurance work" })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Insurance Work" })).toHaveAttribute("href", "/insurance/work");
    const table = await screen.findByRole("table", { name: "Insurance work" });
    expect(await within(table).findByText("CFS-00001 Asha Verma")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Blocked for record access" })).toBeNull();
  });

  it("is closed to a user without Insurance access", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/insurance/work");
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Insurance work" })).toBeNull());
    expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
  });

  it("shows the server's one blocked answer and no data", async () => {
    server.use(insuranceUser(), http.get("*/api/v1/insurance/work/", () => HttpResponse.json(
      { code: "operation_unavailable", message: "This action is not available.", fields: {} }, { status: 403 })));
    renderApp("/insurance/work");
    expect(await screen.findByText("This action is not available.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Open item/ })).toBeNull();
  });
});

describe("Reviewer decisions", () => {
  it("creates a new record with no reason when only the name matches", async () => {
    const sent: { path: string; body: unknown }[] = [];
    const dialog = await openItem({ ...DETAIL, candidates: [NAME_ONLY] }, sent);
    await userEvent.click(dialog.getByRole("radio", { name: /None of these, or identity cannot be proven/ }));
    await userEvent.click(dialog.getByRole("button", { name: "Create new record" }));
    await waitFor(() => expect(sent).toEqual([{ path: "create-record", body: { version: 3, note: "" } }]));
  });

  it("asks why a same-mobile suggestion is not this person before creating", async () => {
    const dialog = await openItem({ ...DETAIL, candidates: [SAME_MOBILE] });
    await userEvent.click(dialog.getByRole("radio", { name: /None of these/ }));
    const create = dialog.getByRole("button", { name: "Create new record" });
    expect(create).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Why none of the suggestions \(required\)/), "Family member");
    expect(create).toBeEnabled();
  });

  it("links an existing record only with the confirmation and its evidence; nothing is preselected", async () => {
    const sent: { path: string; body: unknown }[] = [];
    const dialog = await openItem({ ...DETAIL, candidates: [SAME_MOBILE] }, sent);
    for (const radio of dialog.getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(dialog.queryByRole("button", { name: "Verify and link existing record" })).toBeNull();
    await userEvent.click(dialog.getByRole("radio", { name: /Family Member/ }));
    const verify = dialog.getByRole("button", { name: "Verify and link existing record" });
    expect(verify).toBeDisabled();
    await userEvent.click(dialog.getByRole("checkbox", { name: /the same person/ }));
    expect(verify).toBeDisabled();
    await userEvent.type(dialog.getByLabelText("Identity evidence reference"), "ID file 7");
    await userEvent.click(verify);
    await waitFor(() => expect(sent).toEqual([{ path: "verify-record",
      body: { version: 3, insurance_client: 21, same_person_confirmed: true, evidence_ref: "ID file 7", note: "" } }]));
  });

  it("applies an earlier verification without asking for evidence again", async () => {
    const sent: { path: string; body: unknown }[] = [];
    const dialog = await openItem({ ...DETAIL, candidates: [{ ...SAME_MOBILE, already_verified: true }] }, sent);
    await userEvent.click(dialog.getByRole("radio", { name: /Family Member/ }));
    expect(dialog.queryByRole("checkbox")).toBeNull();
    await userEvent.click(dialog.getByRole("button", { name: "Apply the verified relationship" }));
    await waitFor(() => expect(sent).toEqual([{ path: "apply-verified", body: { version: 3, insurance_client: 21 } }]));
  });

  it("asks for proof again when the record's identity changed since it was verified", async () => {
    const sent: { path: string; body: unknown }[] = [];
    const dialog = await openItem({ ...DETAIL, candidates: [EDITED] }, sent);
    await userEvent.click(dialog.getByRole("radio", { name: /Family Member/ }));
    expect(dialog.getByText(/changed since it was verified/)).toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: "Apply the verified relationship" })).toBeNull();
    const verify = dialog.getByRole("button", { name: "Verify and link existing record" });
    expect(verify).toBeDisabled();
    await userEvent.click(dialog.getByRole("checkbox", { name: /the same person/ }));
    expect(verify).toBeDisabled();
    await userEvent.type(dialog.getByLabelText("Identity evidence reference"), "ID file 8");
    await userEvent.click(verify);
    await waitFor(() => expect(sent).toEqual([{ path: "verify-record",
      body: { version: 3, insurance_client: 21, same_person_confirmed: true, evidence_ref: "ID file 8", note: "" } }]));
  });

  it("shows the server's busy-business conflict and reports no success", async () => {
    const busy = "This business is being changed by someone else right now. Nothing was changed; reload and try again.";
    const dialog = await openItem({ ...DETAIL, candidates: [{ ...SAME_MOBILE, already_verified: true }] });
    server.use(http.post("*/api/v1/insurance/work/7/apply-verified/", () =>
      HttpResponse.json({ code: "invalid_state", message: busy, fields: {} }, { status: 409 })));
    await userEvent.click(dialog.getByRole("radio", { name: /Family Member/ }));
    await userEvent.click(dialog.getByRole("button", { name: "Apply the verified relationship" }));
    expect(await dialog.findByText(busy)).toBeInTheDocument();
    expect(screen.queryByText("Completed.")).toBeNull();
  });

  it("marks cached record details stale once a link is confirmed", async () => {
    const dialog = await openItem({ ...DETAIL, candidates: [{ ...SAME_MOBILE, already_verified: true }] });
    const key = clientPolicyKeys.client(21);
    dialog.queryClient.setQueryData(key, CLIENT);
    expect(dialog.queryClient.getQueryState(key)?.isInvalidated).toBe(false);
    await userEvent.click(dialog.getByRole("radio", { name: /Family Member/ }));
    await userEvent.click(dialog.getByRole("button", { name: "Apply the verified relationship" }));
    await waitFor(() => expect(dialog.queryClient.getQueryState(key)?.isInvalidated).toBe(true));
  });

  it("also needs a reason to set an edited, earlier-verified record aside", async () => {
    const dialog = await openItem({ ...DETAIL, candidates: [EDITED] });
    await userEvent.click(dialog.getByRole("radio", { name: /None of these/ }));
    expect(dialog.getByRole("button", { name: "Create new record" })).toBeDisabled();
  });

  it("offers the person responsible for the record no verification, only the return", async () => {
    const why = "You currently service an Insurance record this decision is about.";
    const dialog = await openItem({ ...DETAIL, can_decide: false, blocked_reason: why });
    expect(dialog.getByText(`${why} Return this item.`)).toBeInTheDocument();
    expect(dialog.queryByRole("region", { name: "Decide" })).toBeNull();
    expect(dialog.queryByRole("button", { name: /Verify/ })).toBeNull();
    expect(dialog.getByRole("button", { name: "Return item" })).toBeInTheDocument();
  });

  it("returns an item with a reason and offers no decision when blocked", async () => {
    const sent: { path: string; body: unknown }[] = [];
    const dialog = await openItem({ ...DETAIL, can_decide: false,
      blocked_reason: "This item can no longer be decided by you." }, sent);
    expect(dialog.queryByRole("region", { name: "Decide" })).toBeNull();
    expect(dialog.queryByRole("radio")).toBeNull();
    const give = dialog.getByRole("button", { name: "Return item" });
    expect(give).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason to return the item/), "No access");
    await userEvent.click(give);
    await waitFor(() => expect(sent).toEqual([{ path: "return", body: { version: 3, reason: "No access" } }]));
  });
});

describe("Earlier links", () => {
  const LEGACY: WorkDetail = { ...DETAIL, kind: "LEGACY_REVIEW", kind_label: "Earlier link review",
    legacy_record: { ...SAME_MOBILE, matched_on: ["mobile"] } };

  it("needs proof to verify the earlier link", async () => {
    const sent: { path: string; body: unknown }[] = [];
    const dialog = await openItem(LEGACY, sent);
    const verify = dialog.getByRole("button", { name: "Verify this link" });
    expect(verify).toBeDisabled();
    await userEvent.click(dialog.getByRole("checkbox", { name: /the same person/ }));
    await userEvent.type(dialog.getByLabelText("Identity evidence reference"), "ID 9");
    await userEvent.click(verify);
    await waitFor(() => expect(sent.map((s) => s.path)).toEqual(["confirm-legacy"]));
  });

  it("asks for proof again when the earlier verification no longer applies", async () => {
    const dialog = await openItem({ ...LEGACY, legacy_record: EDITED });
    expect(dialog.getByText(/or that business was reversed\): verify the identity again/)).toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: "Apply the verified relationship" })).toBeNull();
    expect(dialog.getByRole("button", { name: "Verify this link" })).toBeDisabled();
  });

  it("rejects it only with a reason", async () => {
    const sent: { path: string; body: unknown }[] = [];
    const dialog = await openItem(LEGACY, sent);
    const reject = dialog.getByRole("button", { name: "Reject earlier link" });
    expect(reject).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason to reject the link/), "Another person");
    await userEvent.click(reject);
    await waitFor(() => expect(sent).toEqual([{ path: "reject-legacy", body: { version: 3, reason: "Another person" } }]));
  });
});

describe("Link history, revocation and hand-over", () => {
  const CAPABLE = { ...CLIENT, capabilities: { view_crm_links: true, hand_over_responsibility: true } };

  it("fetches nothing until asked and never names a record outside the reader's access", async () => {
    let asked = 0;
    const sent: unknown[] = [];
    server.use(
      http.get("*/api/v1/insurance/clients/9/crm-links/", () => { asked += 1; return HttpResponse.json([LINK]); }),
      http.post("*/api/v1/insurance/crm-links/5/revoke/", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json(ROW);
      }));
    renderWithProviders(<IdentityLinkSection client={CAPABLE} />);
    expect(asked).toBe(0);
    await userEvent.click(screen.getByRole("button", { name: "Show CRM links (Insurance verifiers)" }));
    expect(await screen.findByText(/a record outside your access/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Revoke" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Revoke this CRM link" }));
    const confirm = dialog.getByRole("button", { name: "Revoke link" });
    expect(confirm).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason/), "Wrong person");
    await userEvent.click(confirm);
    await waitFor(() => expect(sent).toEqual([{ reason: "Wrong person" }]));
  });

  it("shows only the server's refusal to someone who may not read links or hand over", async () => {
    const no = () => HttpResponse.json(
      { code: "operation_unavailable", message: "This action is not available.", fields: {} }, { status: 403 });
    server.use(http.get("*/api/v1/insurance/clients/9/crm-links/", no),
      http.get("*/api/v1/insurance/clients/9/handover/", no));
    renderWithProviders(<IdentityLinkSection client={CAPABLE} />);
    await userEvent.click(screen.getByRole("button", { name: "Show CRM links (Insurance verifiers)" }));
    expect(await screen.findByText("This action is not available.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Hand over responsibility (CRM-created record)" }));
    expect(await screen.findAllByText("This action is not available.")).toHaveLength(2);
  });
});

describe("Access-blocked work", () => {
  const REQUEST = { work_item: 7, waiting_days: 3, records: [{ id: 21, name: "Family Member", owner_name: "Owner One",
    version: 4, reviewers: [{ id: 31, full_name: "Meera Verifier" }] }] };

  it("shows only the number and owner of a record outside the manager's reach", async () => {
    server.use(insuranceUser(), http.get("*/api/v1/insurance/work/access-requests/", () =>
      HttpResponse.json(page([{ ...REQUEST, records: [{ ...REQUEST.records[0], name: null }] }]))));
    renderApp("/insurance/work");
    const section = within(await screen.findByRole("region", { name: "Blocked for record access" }));
    expect(section.getByText(/needs access to record #21 \(responsible: Owner One\)/)).toBeInTheDocument();
    expect(section.queryByRole("link")).toBeNull();
    expect(section.getByRole("button", { name: "Give access for item 7" })).toBeDisabled();
  });

  it("lets a manager give a verifier access with a reason, without changing responsibility", async () => {
    const sent: unknown[] = [];
    server.use(insuranceUser(),
      http.get("*/api/v1/insurance/work/access-requests/", () => HttpResponse.json(page([REQUEST]))),
      http.post("*/api/v1/insurance/work/access-requests/7/grant/", async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ id: 7, status: "ASSIGNED", status_label: "Assigned", attention: "" });
      }));
    renderApp("/insurance/work");
    const section = within(await screen.findByRole("region", { name: "Blocked for record access" }));
    expect(section.getByText(/wait for record access you can give/)).toBeInTheDocument();
    expect(section.getByText(/responsibility for the record does not change/)).toBeInTheDocument();
    expect(section.queryByRole("button", { name: /Transfer responsibility/ })).toBeNull();
    const transfer = section.getByRole("button", { name: "Give access for item 7" });
    expect(transfer).toBeDisabled();
    await userEvent.click(section.getByRole("combobox", { name: "Verifier to give access" }));
    await userEvent.click(await screen.findByRole("option", { name: "Meera Verifier" }));
    expect(transfer).toBeDisabled();
    await userEvent.type(section.getByLabelText("Reason"), "Compare identity");
    await userEvent.click(transfer);
    await waitFor(() => expect(sent).toEqual([{ insurance_client: 21, client_version: 4, reviewer: 31,
      reason: "Compare identity" }]));
  });

  it("says the item stays blocked when no verifier is available", async () => {
    server.use(insuranceUser(), http.get("*/api/v1/insurance/work/access-requests/", () =>
      HttpResponse.json(page([{ ...REQUEST, records: [{ ...REQUEST.records[0], reviewers: [] }] }]))));
    renderApp("/insurance/work");
    expect(await screen.findByText(/The item stays blocked/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Give access/ })).toBeNull();
  });
});

describe("Management oversight", () => {
  const BLOCKED_ROW: OversightRow = { ...ROW, id: 8, status: "PENDING", status_label: "Pending",
    attention: "ACCESS_REQUIRED", assignee_name: null, access_resolution: "NOBODY_CAN_RESOLVE" };

  it("shows blocked work without any client information and lets the system reassign", async () => {
    let reassigned = 0;
    const CLIENT_FIELDS = ["client_code", "client_name", "rm_name"];
    const noClient = Object.fromEntries(Object.entries(BLOCKED_ROW).filter(([field]) => !CLIENT_FIELDS.includes(field)));
    server.use(http.get("*/api/v1/insurance/work-oversight/", () => HttpResponse.json(page([noClient]))),
      http.post("*/api/v1/insurance/work-oversight/8/reassign/", () => { reassigned += 1; return HttpResponse.json(noClient); }));
    renderWithProviders(<InsuranceWorkOversight />);
    expect(await screen.findByText("Blocked: no authorized person can give access")).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Waiting Insurance work" });
    expect(within(table).getAllByRole("columnheader").map((c) => c.textContent))
      .toEqual(["Item", "Work", "Product", "Waiting", "Status", "Reviewer", "Attention", ""]);
    await userEvent.click(screen.getByRole("button", { name: "Reassign item 8" }));
    await waitFor(() => expect(reassigned).toBe(1));
  });
});

describe("Insurance notifications", () => {
  it.each([
    ["INS_WORK", "Insurance work"],
    ["INS_WORK_FLAG", "Verification rules"],
  ])("%s opens the %s page", async (kind, heading) => {
    const admin = kind === "INS_WORK_FLAG";
    server.use(admin ? signedInAs("Admin") : insuranceUser(),
      http.get("*/api/v1/notifications/unread-count/", () => HttpResponse.json({ unread: 1 })),
      http.get("*/api/v1/notifications/", () => HttpResponse.json(page([{ id: 1, kind, title: "Insurance summary",
        body: "1 item", task: null, task_reference: null, created_at: "2026-12-01T05:00:00Z", read_at: null,
        email_status: "NOT_SENT" }]))),
      http.post("*/api/v1/notifications/1/read/", () => HttpResponse.json({})),
      http.get("*/api/v1/verification-rules/", () => HttpResponse.json([])),
      http.get("*/api/v1/verification-rules/history/", () => HttpResponse.json([])));
    renderApp("/profile");
    await userEvent.click(await screen.findByRole("button", { name: "Notifications, 1 unread" }));
    await userEvent.click(await screen.findByRole("menuitem", { name: /Insurance summary/ }));
    expect(await screen.findByRole("heading", { level: 1, name: heading })).toBeInTheDocument();
  });
});
