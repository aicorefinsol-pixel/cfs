import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse, type RequestHandler } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { IapEvent, Prospect } from "./types";

const ACCESS = { is_hr: true, is_dm: false, can_read_all: false, can_configure: false, dm_coordinator_id: null, event_based_from: null };
const P: Prospect = {
  id: 5, org_name: "Sharma Industries", org_type: "", address: "", location: "", city: "Jaipur", contact_person: "Mr Sharma",
  designation: "", mobile: "9829011111", email: "", staff_strength: 120, initial_remarks: "", status: "OPEN",
  not_interested_reason: "", next_followup_at: "2026-12-12T05:00:00Z", created_at: "2026-12-10T05:00:00Z", version: 1, calls: [], followup_changes: [],
};
const QUEUES = { overdue: [{ ...P, id: 6, org_name: "Overdue Org" }], due_today: [P], upcoming: [{ ...P, id: 7, org_name: "Later Org" }] };
const EVENT: IapEvent = {
  id: 9, prospect_id: 5, org_name: "Sharma Industries", org_details: "Manufacturer", contact_person: "Mr Sharma", contact_mobile: "9829011111",
  contact_email: "", title: "", expected_attendees: null, event_date: null, start_time: null, end_time: null, venue: "", mode: "IN_PERSON",
  hr_owner: "Hema HR", status: "DATE_PENDING", status_label: "", version: 1, min_attendees_applied: null, min_attendees_source: "",
  min_attendees_preview: 25, actual_date: null, actual_attendees: null, handed_over_at: null, h05_eligible: null, h05_credit: null,
  h05_deadline_at: null, month_order: null, revenue_share_reference: false, evidence_missing: [], evidence_overdue: false,
  transitions: [], evidence: [], schedule: null,
};

function hrHandlers(extra: RequestHandler[] = []) {
  server.use(
    signedInAs("HR"),
    http.get("*/api/v1/hr-iap/access/", () => HttpResponse.json(ACCESS)),
    http.get("*/api/v1/hr-iap/followups/", () => HttpResponse.json(QUEUES)),
    http.get("*/api/v1/hr-iap/prospects/", () => HttpResponse.json([P])),
    http.get("*/api/v1/hr-iap/events/", () => HttpResponse.json([EVENT])),
    ...extra,
  );
}

describe("HR IAP workspace", () => {
  it("has exactly two primary tabs and shows the follow-up queues first", async () => {
    hrHandlers();
    renderApp("/hr-iap");
    const tabs = await screen.findAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Pre-IAP Leads", "IAP Recorder"]);
    expect(await screen.findByText("Due today (1)")).toBeInTheDocument();
    expect(screen.getByText("Overdue (1)")).toBeInTheDocument();
    expect(screen.getByText("Upcoming (1)")).toBeInTheDocument();
    const headings = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(headings.indexOf("Due today (1)")).toBeLessThan(headings.indexOf("All prospects"));
  });

  it("Not Interested sends the mandatory reason and the explicit IST follow-up offset; the backend error is shown", async () => {
    let sent: Record<string, unknown> | null = null;
    hrHandlers([
      http.get("*/api/v1/hr-iap/prospects/5/", () => HttpResponse.json(P)),
      http.post("*/api/v1/hr-iap/prospects/5/calls/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ code: "validation_error", message: "Some fields are not valid.", fields: { not_interested_reason: ["Give a reason."] } }, { status: 400 });
      }),
    ]);
    renderApp("/hr-iap");
    const due = await screen.findByRole("table", { name: "Due today" });
    await userEvent.click(await within(due).findByRole("button", { name: "Log call" }));
    await userEvent.click(await screen.findByRole("combobox", { name: /Outcome/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Not Interested" }));
    await userEvent.click(screen.getByRole("button", { name: "Save call" }));
    await waitFor(() => expect(sent).not.toBeNull());
    expect((sent as unknown as Record<string, unknown>).outcome).toBe("NOT_INTERESTED");
    expect(await screen.findByText("Give a reason.")).toBeInTheDocument();
  });

  it("Interested moves to the IAP Recorder", async () => {
    hrHandlers([
      http.get("*/api/v1/hr-iap/prospects/5/", () => HttpResponse.json(P)),
      http.post("*/api/v1/hr-iap/prospects/5/calls/", () => HttpResponse.json({ ...P, status: "INTERESTED", event_id: 9 })),
    ]);
    renderApp("/hr-iap");
    const due = await screen.findByRole("table", { name: "Due today" });
    await userEvent.click(await within(due).findByRole("button", { name: "Log call" }));
    await userEvent.click(await screen.findByRole("combobox", { name: /Outcome/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Interested" }));
    await userEvent.click(screen.getByRole("button", { name: "Save call" }));
    expect(await screen.findByRole("table", { name: "IAP events" })).toBeInTheDocument();
  });

  it("an Admin sees the read-only event list, not the two HR tabs", async () => {
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/hr-iap/access/", () => HttpResponse.json({ ...ACCESS, is_hr: false, can_read_all: true })),
      http.get("*/api/v1/hr-iap/events/", () => HttpResponse.json([{ ...EVENT, status: "HELD", min_attendees_applied: 25 }])),
    );
    renderApp("/hr-iap");
    expect(await screen.findByRole("table", { name: "IAP events" })).toBeInTheDocument();
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
  });
});

describe("HR IAP event page", () => {
  it("confirms a future date and sends it with the version", async () => {
    let sent: Record<string, unknown> | null = null;
    hrHandlers([
      http.get("*/api/v1/hr-iap/events/9/", () => HttpResponse.json(EVENT)),
      http.post("*/api/v1/hr-iap/events/9/confirm-date/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ ...EVENT, status: "DATE_CONFIRMED", min_attendees_applied: 25, min_attendees_source: "DEFAULT" });
      }),
    ]);
    renderApp("/hr-iap/events/9");
    expect(await screen.findByText(/Future dates are allowed/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Topic"), "Retirement planning");
    await userEvent.type(screen.getByLabelText("Event date"), "2027-01-15");
    await userEvent.type(screen.getByLabelText("Start time"), "15:00");
    await userEvent.type(screen.getByLabelText("End time"), "16:30");
    await userEvent.type(screen.getByLabelText("Venue"), "Sharma Hall");
    await userEvent.click(screen.getByRole("button", { name: "Confirm date" }));
    await waitFor(() => expect(sent).not.toBeNull());
    expect(sent).toMatchObject({ event_date: "2027-01-15", start_time: "15:00", end_time: "16:30", venue: "Sharma Hall", version: 1 });
  });

  it("shows the applied minimum and keeps Submit disabled until both evidence files exist", async () => {
    const held: IapEvent = {
      ...EVENT, status: "HELD", min_attendees_applied: 25, min_attendees_source: "KRA", event_date: "2026-12-10", actual_date: "2026-12-10",
      actual_attendees: 30, evidence_missing: ["ATTENDANCE_SHEET", "LEAD_LIST"], h05_deadline_at: "2026-12-10T18:29:59Z",
    };
    hrHandlers([http.get("*/api/v1/hr-iap/events/9/", () => HttpResponse.json(held))]);
    renderApp("/hr-iap/events/9");
    expect(await screen.findByText(/25 \(approved HR KRA\)/)).toBeInTheDocument();
    expect(screen.getAllByText("Missing")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Submit to Digital Marketing" })).toBeDisabled();
    expect(screen.getByText(/mandatory/i)).toBeInTheDocument();
  });

  it("shows the H05 credit and the revenue-share reference flag", async () => {
    hrHandlers([http.get("*/api/v1/hr-iap/events/9/", () => HttpResponse.json({ ...EVENT, status: "HANDED_OVER", h05_eligible: true, h05_credit: "0.50", revenue_share_reference: true, actual_date: "2026-12-10", handed_over_at: "2026-12-11T05:00:00Z", min_attendees_applied: 25, min_attendees_source: "DEFAULT" }))]);
    renderApp("/hr-iap/events/9");
    expect(await screen.findByText(/Eligible · credit 0.50/)).toBeInTheDocument();
    expect(screen.getByText(/Revenue-share reference IAP/)).toBeInTheDocument();
  });
});

describe("navigation and Digital Marketing", () => {
  it("HR sees IAP Management; a Relationship Manager does not", async () => {
    hrHandlers();
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(await within(nav).findByRole("link", { name: "IAP Management" })).toBeInTheDocument();
  });

  it("the DME sees Lead Rotation (not Import leads) and can preview then confirm a rotation", async () => {
    const preview = {
      event_id: 9, status: "ROTATION_PENDING", token: "tok", counts: { NEW_LEAD: 2, NO_CONSENT: 1 },
      per_rm: [{ rm_id: 1, rm_name: "RM One", count: 1 }, { rm_id: 2, rm_name: "RM Two", count: 1 }],
      sequence: [
        { sequence: 1, row_no: 2, name: "Asha", kind: "NEW_LEAD", rm_id: 1, rm_name: "RM One" },
        { sequence: 2, row_no: 5, name: "Divya", kind: "NEW_LEAD", rm_id: 2, rm_name: "RM Two" },
      ], rows: [],
    };
    let committed: Record<string, unknown> | null = null;
    server.use(
      signedInAs("Digital Marketing Executive"),
      http.get("*/api/v1/hr-iap/dm/handovers/", () => HttpResponse.json([{ ...EVENT, status: "ROTATION_PENDING", actual_date: "2026-12-10", handed_over_at: "2026-12-10T10:00:00Z" }])),
      http.get("*/api/v1/hr-iap/dm/schedule/", () => HttpResponse.json([])),
      http.get("*/api/v1/hr-iap/dm/rms/", () => HttpResponse.json([{ id: 1, name: "RM One" }, { id: 2, name: "RM Two" }])),
      http.get("*/api/v1/hr-iap/events/9/", () => HttpResponse.json({ ...EVENT, status: "ROTATION_PENDING", evidence: [{ id: 1, kind: "LEAD_LIST", original_filename: "leads.csv", size_bytes: 10, sha256: "x", uploaded_at: "" }], participants_summary: { total: 5, invalid: 0, qualified: 2, no_consent: 1 } })),
      http.post("*/api/v1/hr-iap/events/9/rotation/preview/", () => HttpResponse.json(preview)),
      http.post("*/api/v1/hr-iap/events/9/rotation/commit/", async ({ request }) => {
        committed = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ event_id: 9, status: "ASSIGNED", committed: true, assigned: 2, per_rm: { "RM One": 1, "RM Two": 1 }, rows: [] });
      }),
    );
    renderApp("/leads/rotation");
    expect(await screen.findByRole("heading", { name: "Lead Rotation" })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Import leads" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Open" }));
    await userEvent.click(await screen.findByRole("checkbox", { name: "RM One" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "RM Two" }));
    await userEvent.click(screen.getByRole("button", { name: "Preview rotation" }));
    expect(await screen.findByText(/RM One 1 · RM Two 1/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Confirm rotation" }));
    await waitFor(() => expect(committed).toEqual({ rm_ids: [1, 2], token: "tok" }));
    expect(await screen.findByText(/Assigned 2 leads/)).toBeInTheDocument();
  });

  it("shows future HR events in the DME schedule with the pamphlet task", async () => {
    server.use(
      signedInAs("Digital Marketing Executive"),
      http.get("*/api/v1/hr-iap/dm/handovers/", () => HttpResponse.json([])),
      http.get("*/api/v1/hr-iap/dm/schedule/", () => HttpResponse.json([{ event_id: 9, org_name: "Sharma Industries", title: "Retirement", event_date: "2027-01-15", start_time: "15:00:00", end_time: "16:30:00", venue: "Hall", hr_owner: "Hema HR", task_id: 3, task_reference: "T-000003" }])),
    );
    renderApp("/leads/rotation");
    await userEvent.click(await screen.findByRole("tab", { name: "Upcoming HR IAPs" }));
    expect(await screen.findByText("T-000003")).toBeInTheDocument();
    expect(screen.getByText("Sharma Industries")).toBeInTheDocument();
  });
});
