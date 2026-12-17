import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";
import { renderApp } from "../../test/utils";
import { CLIENT, baseHandlers, capture, page, policyWith, type Captured } from "./clientPolicy.fixtures";
import { fromIstInput, toIstInput, validateCall, type InsuranceClientCall } from "./ClientCallLog";

// 4 Nov 2026 (approved plan Part E): call history on the existing Insurance Client profile.

function call(overrides: Partial<InsuranceClientCall> = {}): InsuranceClientCall {
  return {
    id: 51, client: 9, called_at: "2026-11-10T05:30:00Z", called_by: 3, called_by_name: "Asha Verma",
    call_type: "OUTGOING", call_type_label: "Outgoing", contact_person: "Kavita Sharma", duration_minutes: 6,
    notes: "Discussed the health renewal.", outcome: "CONNECTED", outcome_label: "Connected",
    next_follow_up_on: "2026-11-12", version: 1, created_at: "2026-11-10T05:30:00Z", updated_at: "2026-11-10T05:30:00Z",
    updated_by_name: "Asha Verma", can_edit: true, can_correct_time: false, ...overrides,
  };
}

function profile(calls: InsuranceClientCall[], seen: Captured[] = []) {
  const record = capture(seen);
  // Specific handlers first: within one server.use call the first match wins.
  return [
    http.get("*/api/v1/insurance/clients/9/", () => HttpResponse.json(CLIENT)),
    http.get("*/api/v1/insurance/clients/9/history/", () => HttpResponse.json([])),
    http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([policyWith()]))),
    http.get("*/api/v1/insurance/clients/9/calls/", async (info) => { await record(info); return HttpResponse.json(page(calls)); }),
    ...baseHandlers(),
  ];
}

describe("Insurance client call history", () => {
  it("lists the calls newest first as the server sends them, with an Edit only where allowed", async () => {
    server.use(...profile([
      call({ id: 52, called_at: "2026-11-10T07:00:00Z", call_type: "INCOMING", call_type_label: "Incoming",
        outcome: "CALL_BACK_REQUESTED", outcome_label: "Call back requested", duration_minutes: null, next_follow_up_on: null,
        called_by_name: "Omar Other", contact_person: "Ravi Sharma", can_edit: false }),
      call(),
    ]));
    renderApp("/insurance/clients/9");
    const table = await screen.findByRole("table", { name: "Call history of Kavita Sharma" });
    expect(await within(table).findByText("Ravi Sharma")).toBeInTheDocument();
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Incoming");
    expect(rows[1]).toHaveTextContent("Call back requested");
    expect(rows[1]).toHaveTextContent("Omar Other");
    expect(rows[2]).toHaveTextContent("Outgoing");
    expect(rows[2]).toHaveTextContent("6 min");
    expect(rows[2]).toHaveTextContent("12 Nov 2026");
    expect(within(table).queryByRole("button", { name: "Edit call of Ravi Sharma" })).toBeNull();
    expect(within(table).getByRole("button", { name: "Edit call of Kavita Sharma" })).toBeInTheDocument();
  });

  it("adds a call log: the client is in the address, and called-by and time are left to the server", async () => {
    const seen: Captured[] = [];
    server.use(...profile([]));
    server.use(http.post("*/api/v1/insurance/clients/9/calls/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json(call(), { status: 201 });
    }));
    renderApp("/insurance/clients/9");
    expect(await screen.findByText(/No calls logged yet/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add call log" }));
    const dialog = await screen.findByRole("dialog", { name: "Add call log for Kavita Sharma" });
    expect(within(dialog).getByLabelText(/^Contact person/)).toHaveValue("Kavita Sharma");
    expect(within(dialog).queryByLabelText(/^Call date and time/)).toBeNull();
    await userEvent.click(within(dialog).getByRole("button", { name: "Save call log" }));
    expect(await within(dialog).findByText("Choose incoming or outgoing.")).toBeInTheDocument();
    expect(within(dialog).getByText("Enter the discussion notes.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);

    await userEvent.click(within(dialog).getByRole("combobox", { name: /^Call type/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Outgoing" }));
    await userEvent.type(within(dialog).getByLabelText(/^Duration/), "6");
    await userEvent.type(within(dialog).getByLabelText(/^Discussion notes/), "Discussed the health renewal.");
    await userEvent.click(within(dialog).getByRole("combobox", { name: /^Outcome/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Call back requested" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Save call log" }));
    expect(await screen.findByText("Call logged.")).toBeInTheDocument();
    expect(seen[0].url.pathname).toBe("/api/v1/insurance/clients/9/calls/");
    expect(seen[0].body).toEqual({
      call_type: "OUTGOING", contact_person: "Kavita Sharma", notes: "Discussed the health renewal.",
      outcome: "CALL_BACK_REQUESTED", duration_minutes: 6, next_follow_up_on: null,
    });
  });

  it("edits only the changed fields with the version; the creator cannot change the call time", async () => {
    const seen: Captured[] = [];
    server.use(...profile([call()]));
    server.use(http.patch("*/api/v1/insurance/clients/9/calls/51/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json(call({ version: 2, outcome: "BUSY", outcome_label: "Busy" }));
    }));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Edit call of Kavita Sharma" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit call log" });
    expect(within(dialog).queryByLabelText(/^Call date and time/)).toBeNull();
    expect(dialog).toHaveTextContent("Only an Insurance Manager can correct the call date and time.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("Nothing was changed.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("combobox", { name: /^Outcome/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Busy" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Call log updated.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 1, outcome: "BUSY" });
  });

  it("lets an Insurance Manager correct the call time (sent as IST) and shows a version conflict", async () => {
    const seen: Captured[] = [];
    server.use(...profile([call({ can_correct_time: true })]));
    server.use(http.patch("*/api/v1/insurance/clients/9/calls/51/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ code: "version_conflict", message: "Changed by someone else.", fields: {} }, { status: 409 });
    }));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Edit call of Kavita Sharma" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit call log" });
    const when = within(dialog).getByLabelText(/^Call date and time/);
    expect(when).toHaveValue("2026-11-10T11:00");
    await userEvent.clear(when);
    await userEvent.type(when, "2026-11-10T09:15");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText(/changed by someone else/)).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 1, called_at: "2026-11-10T09:15:00+05:30" });
  });

  it("shows server field errors next to the field", async () => {
    server.use(...profile([call()]));
    server.use(http.patch("*/api/v1/insurance/clients/9/calls/51/", () => HttpResponse.json(
      { code: "validation_error", message: "Some fields are not valid.",
        fields: { next_follow_up_on: ["The next follow-up cannot be before the call date."] } }, { status: 400 })));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Edit call of Kavita Sharma" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit call log" });
    await userEvent.type(within(dialog).getByLabelText(/^Discussion notes/), " More.");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("The next follow-up cannot be before the call date.")).toBeInTheDocument();
  });

  it("shows call log edits in Client history with readable values", async () => {
    server.use(...profile([]));
    server.use(http.get("*/api/v1/insurance/clients/9/history/", () => HttpResponse.json([{
      id: 7, event_type: "CALL_LOG_EDITED", actor_name: "Meera Manager", created_at: "2026-11-10T06:00:00Z",
      changes: { call_id: 51, fields: { outcome: { old: "CONNECTED", new: "CALL_BACK_REQUESTED" },
        called_at: { old: "2026-11-10T05:30:00+00:00", new: "2026-11-10T03:45:00+00:00" } } },
    }])));
    renderApp("/insurance/clients/9");
    const history = await screen.findByRole("list", { name: "Client history" });
    await waitFor(() => expect(within(history).getByText("Call log edited")).toBeInTheDocument());
    expect(within(history).getByText("Outcome: Connected → Call back requested")).toBeInTheDocument();
    expect(within(history).getByText(/^Call date and time: 10 Nov 2026, 11:00/)).toBeInTheDocument();
  });
});

describe("call log helpers", () => {
  it("converts between server timestamps and IST form values", () => {
    expect(toIstInput("2026-11-10T05:30:00Z")).toBe("2026-11-10T11:00");
    expect(toIstInput("2026-11-10T18:45:00Z")).toBe("2026-11-11T00:15");
    expect(fromIstInput("2026-11-10T09:15")).toBe("2026-11-10T09:15:00+05:30");
  });

  it("validates required fields and whole-minute durations", () => {
    const base = { called_at: "", call_type: "OUTGOING" as const, contact_person: "K", duration_minutes: "", notes: "n", outcome: "OTHER" as const, next_follow_up_on: "" };
    expect(validateCall(base, false)).toEqual({});
    expect(validateCall(base, true)).toHaveProperty("called_at");
    expect(validateCall({ ...base, duration_minutes: "2.5" }, false)).toHaveProperty("duration_minutes");
    expect(validateCall({ ...base, duration_minutes: "601" }, false)).toHaveProperty("duration_minutes");
    expect(validateCall({ ...base, contact_person: " " }, false)).toHaveProperty("contact_person");
  });
});
