/** N5 (27 Oct 2026): HR verifies or rejects (with a reason) the evidence of RM IAP sessions; the RM
 * sees the decision and files one correction of a rejected session. The server decides
 * everything (permissions, no self-decision, once only, R12 effect). */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CrmOptions, IapReviewSessionRow, IapRow } from "../api/types";
import { server, signedInAs } from "../test/server";
import { renderApp } from "../test/utils";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const SESSION: IapReviewSessionRow = { id: 11, held_on: "2026-10-20", attendee_count: 9, attendance_evidence_ref: "Sheet-20",
  lead_list_evidence_ref: "Leads-20", notes: "", filed_at: "2026-10-21T10:00:00Z", counts_for_kpi: true, decision: null,
  decision_reason: null, decided_at: null, corrects: null, corrected_by: null, iap: 4, company: "Jaipur Hospital", rm_name: "Ravi RM" };
const OPTIONS: CrmOptions = { product_categories: [], activity_kinds: [], meeting_modes: [], iap_types: [{ value: "OTHER", label: "Other" }],
  iap_steps: [{ value: "DELIVERED", label: "Session delivered" }], iap_min_attendees: 5 };
const IAP: IapRow = { id: 4, rm: 5, rm_name: "Ravi RM", company: "Jaipur Hospital", iap_type: "OTHER", address: "", staff_strength: 120,
  contact_name: "", contact_designation: "", contact_mobile: "", contact_email: "", current_step: "DELIVERED",
  first_contacted_on: null, next_followup_at: null, created_at: "2026-10-10T10:00:00Z", version: 3,
  sessions: [{ ...SESSION, counts_for_kpi: true, decision: "REJECTED", decision_reason: "Attendance sheet unsigned" }] };

function serveQueue(rows: IapReviewSessionRow[]) {
  const decisions: { id: string; body: unknown }[] = [];
  server.use(
    signedInAs("HR"),
    http.get("*/api/v1/crm/iap-sessions/review/", ({ request }) =>
      HttpResponse.json(page(new URL(request.url).searchParams.get("state") === "decided" ? [] : rows))),
    http.post("*/api/v1/crm/iap-sessions/:id/decide/", async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      decisions.push({ id: String(params.id), body });
      return HttpResponse.json({ ...SESSION, decision: body.decision, decision_reason: body.reason });
    }),
  );
  return decisions;
}

describe("IAP verification (HR, N5)", () => {
  it("is in HR's menu", async () => {
    serveQueue([]);
    renderApp("/crm/iap-review");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "IAP verification" })).toBeInTheDocument();
    expect(await screen.findByText("No IAP sessions are waiting for verification.")).toBeInTheDocument();
  });

  it("verifies a session", async () => {
    const decisions = serveQueue([SESSION]);
    renderApp("/crm/iap-review");
    const row = (await screen.findByText("Jaipur Hospital")).closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "Verify" }));
    await userEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Verify session" }));
    await waitFor(() => expect(decisions).toEqual([{ id: "11", body: { decision: "VERIFIED", reason: "" } }]));
  });

  it("needs a reason to reject a session", async () => {
    const decisions = serveQueue([SESSION]);
    renderApp("/crm/iap-review");
    const row = (await screen.findByText("Jaipur Hospital")).closest("tr") as HTMLElement;
    await userEvent.click(within(row).getByRole("button", { name: "Reject" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("button", { name: "Reject session" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason for rejecting/), "Attendance sheet unsigned");
    await userEvent.click(dialog.getByRole("button", { name: "Reject session" }));
    await waitFor(() => expect(decisions).toEqual([{ id: "11", body: { decision: "REJECTED", reason: "Attendance sheet unsigned" } }]));
  });

  it("keeps everyone without the permission out", async () => {
    server.use(signedInAs("Relationship Manager"));
    renderApp("/crm/iap-review");
    expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
  });
});

describe("IAP corrections (RM, N5)", () => {
  it("shows HR's rejection and files one correction of the rejected session", async () => {
    const posts: unknown[] = [];
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json(OPTIONS)),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([IAP]))),
      http.post("*/api/v1/crm/iaps/4/sessions/", async ({ request }) => {
        posts.push(await request.json());
        return HttpResponse.json({ ...SESSION, id: 12, corrects: 11 }, { status: 201 });
      }),
    );
    renderApp("/crm/iaps");
    expect(await screen.findByText(/rejected by HR: Attendance sheet unsigned/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "File correction" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/HR rejected this session/)).toBeInTheDocument();
    expect(dialog.getByLabelText(/Held on/)).toBeDisabled(); // a correction keeps the session date
    await userEvent.type(dialog.getByLabelText(/Attendance evidence/), "Signed sheet");
    await userEvent.type(dialog.getByLabelText(/Lead list evidence/), "Leads v2");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts).toEqual([{ held_on: "2026-10-20", attendee_count: 9, attendance_evidence_ref: "Signed sheet",
      lead_list_evidence_ref: "Leads v2", notes: "", corrects: 11 }]));
  });

  it("offers no correction once a session was corrected", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json(OPTIONS)),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([{ ...IAP, sessions: [{ ...IAP.sessions[0], corrected_by: 12 }] }]))),
    );
    renderApp("/crm/iaps");
    expect(await screen.findByText(/\(corrected\)/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "File correction" })).toBeNull();
  });
});

describe("Record session defaults the session date to the IST date", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it.each([
    ["just after IST midnight (the UTC date is still 11 Nov)", "2026-11-11T19:00:00Z"],
    ["during an ordinary IST day", "2026-11-12T06:00:00Z"],
  ])("%s", async (_, now) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(now));
    const posts: unknown[] = [];
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json(OPTIONS)),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([{ ...IAP, sessions: [] }]))),
      http.post("*/api/v1/crm/iaps/4/sessions/", async ({ request }) => {
        posts.push(await request.json());
        return HttpResponse.json({ ...SESSION, id: 13, held_on: "2026-11-12" }, { status: 201 });
      }),
    );
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("button", { name: "Record session" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByLabelText(/Held on/)).toHaveValue("2026-11-12");
    await userEvent.type(dialog.getByLabelText(/Attendees/), "9");
    await userEvent.type(dialog.getByLabelText(/Attendance evidence/), "Signed sheet");
    await userEvent.type(dialog.getByLabelText(/Lead list evidence/), "Leads");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts).toEqual([expect.objectContaining({ held_on: "2026-11-12", attendee_count: 9 })]));
  });
});
