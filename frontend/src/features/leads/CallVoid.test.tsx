/** Item I (23 Oct 2026): the RM marks a call they logged as a duplicate of an earlier call they
 * logged. Nothing is deleted: the call stays in the history, struck through and labelled. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { LeadCallHistory, MyLead } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const call = (id: number, minute: number, by = "You", extra: Partial<LeadCallHistory> = {}): LeadCallHistory => ({
  id, called_at: `2026-11-03T05:${String(minute).padStart(2, "0")}:00Z`, logged_at: `2026-11-03T05:${String(minute).padStart(2, "0")}:30Z`,
  outcome: "NO_ANSWER", outcome_label: "No answer", notes: "", next_followup_at: null, logged_by: by,
  voided: false, duplicate_of: null, void_reason: "", voided_at: null, ...extra,
});
const LEAD = (history: LeadCallHistory[]): MyLead => ({ insurance_type: null, insurance_type_details: "", id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "",
  city: "Jaipur", product_interest: "", stage: "ASSIGNED", assigned_at: "2026-11-03T04:00:00Z", call_history: history, next_followup_at: null });

describe("Duplicate call correction (item I)", () => {
  it("voids a duplicate with a reason and shows it as not counted", async () => {
    let detail = LEAD([call(2, 1), call(1, 0)]);
    let sent: { path: string; body: unknown } | null = null;
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(detail)),
      http.post("*/api/v1/my-leads/7/calls/:callId/void/", async ({ request, params }) => {
        sent = { path: String(params.callId), body: await request.json() };
        const voided = call(2, 1, "You", { voided: true, duplicate_of: 1, void_reason: "Entered the same call twice", voided_at: "2026-11-03T06:00:00Z" });
        detail = LEAD([voided, call(1, 0)]);
        return HttpResponse.json(voided, { status: 201 });
      }),
    );
    renderApp("/my-leads/7");
    const list = await screen.findByRole("list", { name: "Call history" });
    // Only the later call can be voided (the earliest has nothing earlier to duplicate).
    const buttons = within(list).getAllByRole("button", { name: "Mark as duplicate" });
    expect(buttons).toHaveLength(1);
    await userEvent.click(buttons[0]);
    const dialog = await screen.findByRole("dialog");
    const save = within(dialog).getByRole("button", { name: "Mark duplicate" });
    expect(save).toBeDisabled();  // reason too short
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Entered the same call twice");
    await userEvent.click(save);
    await waitFor(() => expect(sent).toEqual({ path: "2", body: { duplicate_of: 1, reason: "Entered the same call twice" } }));
    expect(await screen.findByText("Duplicate — not counted")).toBeInTheDocument();
    expect(screen.getByText(/Marked duplicate: Entered the same call twice/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark as duplicate" })).not.toBeInTheDocument();
  });

  it("never offers to void another RM's call", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(LEAD([call(2, 1, "Previous RM"), call(1, 0, "Previous RM")]))),
    );
    renderApp("/my-leads/7");
    await screen.findByRole("list", { name: "Call history" });
    expect(screen.queryByRole("button", { name: "Mark as duplicate" })).not.toBeInTheDocument();
  });

  it("shows a locked-month refusal from the server", async () => {
    server.use(
      signedInAs("Relationship Manager"),
      http.get("*/api/v1/my-leads/7/", () => HttpResponse.json(LEAD([call(2, 1), call(1, 0)]))),
      http.post("*/api/v1/my-leads/7/calls/2/void/", () => HttpResponse.json(
        { code: "kra_month_locked", message: "This month's KRA is under review or finalized.", fields: {} }, { status: 409 })),
    );
    renderApp("/my-leads/7");
    await userEvent.click(await screen.findByRole("button", { name: "Mark as duplicate" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/Reason/), "Entered the same call twice");
    await userEvent.click(within(dialog).getByRole("button", { name: "Mark duplicate" }));
    expect(await within(dialog).findByText("This month's KRA is under review or finalized.")).toBeInTheDocument();
  });
});
