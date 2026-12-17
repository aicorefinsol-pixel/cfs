import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { InsuranceClient } from "./clientPolicyApi";
import { CLIENT, CLIENT_HISTORY, baseHandlers, capture, err, page, policyWith, type Captured } from "./clientPolicy.fixtures";

const UNASSIGNED: InsuranceClient = { ...CLIENT, id: 15, name: "Meera Joshi", responsible_employee: null, version: 2 };
const TEAM = [
  { id: 5, full_name: "Neha INS", is_active: true },
  { id: 6, full_name: "Ravi INS", is_active: true },
];

function handlers(manager: boolean, seen: Captured[] = []) {
  const record = capture(seen);
  // MSW answers with the FIRST matching handler: this test's own handlers (the manager's team list,
  // the access answer) must come before the shared base ones, which offer a one-person list.
  return [
    http.get("*/api/v1/insurance/access/", () => HttpResponse.json({ granted: true, renewal_manager: manager })),
    http.get("*/api/v1/insurance/responsible-options/", () => HttpResponse.json(manager ? TEAM : [TEAM[0]])),
    http.get("*/api/v1/insurance/clients/", () => HttpResponse.json(page([CLIENT]))),
    http.get("*/api/v1/insurance/unassigned-clients/", async (info) => { await record(info); return HttpResponse.json(page([UNASSIGNED])); }),
    http.get("*/api/v1/insurance/clients/15/", () => HttpResponse.json(UNASSIGNED)),
    http.get("*/api/v1/insurance/clients/15/history/", () => HttpResponse.json(CLIENT_HISTORY)),
    http.get("*/api/v1/insurance/clients/9/", () => HttpResponse.json(CLIENT)),
    http.get("*/api/v1/insurance/clients/9/history/", () => HttpResponse.json(CLIENT_HISTORY)),
    http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([policyWith()]))),
    ...baseHandlers(),
  ];
}

async function pickEmployee(name: string) {
  const dialog = await screen.findByRole("dialog");
  await userEvent.click(within(dialog).getByRole("combobox", { name: /^Employee/ }));
  await userEvent.click(await screen.findByRole("option", { name }));
  await userEvent.click(within(dialog).getByRole("button", { name: "Assign" }));
  return dialog;
}

describe("Insurance Manager: unassigned clients queue", () => {
  it("shows the queue tab to a manager and searches it on the server", async () => {
    const seen: Captured[] = [];
    server.use(...handlers(true, seen));
    renderApp("/insurance/clients");
    await userEvent.click(await screen.findByRole("tab", { name: "Unassigned clients" }));
    const table = await screen.findByRole("table", { name: "Unassigned insurance clients" });
    expect(await within(table).findByText("Meera Joshi")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search name or mobile"), "meer");
    await waitFor(() => expect(seen.some((s) => s.url.searchParams.get("q") === "meer")).toBe(true));
  });

  it("offers no queue and makes no queue request to an ordinary Insurance user", async () => {
    const seen: Captured[] = [];
    server.use(...handlers(false, seen));
    renderApp("/insurance/clients");
    expect(await screen.findByRole("table", { name: "Insurance clients" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Unassigned clients" })).toBeNull();
    expect(seen).toHaveLength(0);
  });
});

describe("Insurance Manager: assign to employee", () => {
  it("assigns an unassigned client and stays on a well-formed page", async () => {
    const seen: Captured[] = [];
    server.use(...handlers(true), http.post("*/api/v1/insurance/clients/15/assign/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ ...UNASSIGNED, responsible_employee: TEAM[1], version: 3 });
    }));
    renderApp("/insurance/clients/15");
    await userEvent.click(await screen.findByRole("button", { name: "Assign to employee" }));
    await pickEmployee("Ravi INS");
    expect(await screen.findByText(/Assigned to Ravi INS/)).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 2, responsible_employee: 6 });
    expect(screen.getByRole("heading", { name: "Meera Joshi" })).toBeInTheDocument();
  });

  it.each([
    [400, "validation_error", { responsible_employee: ["Choose an active Insurance employee."] }, "Choose an active Insurance employee."],
    [409, "invalid_state", {}, "Already assigned to this employee."],
  ])("shows the %s answer in the dialog", async (status, code, fields, message) => {
    server.use(...handlers(true), http.post("*/api/v1/insurance/clients/15/assign/", () => err(status, code, message, fields)));
    renderApp("/insurance/clients/15");
    await userEvent.click(await screen.findByRole("button", { name: "Assign to employee" }));
    const dialog = await pickEmployee("Neha INS");
    expect(await within(dialog).findByText(message)).toBeInTheDocument();
  });

  it("explains a 404 without crashing", async () => {
    server.use(...handlers(true), http.post("*/api/v1/insurance/clients/15/assign/", () => err(404, "not_found", "Not found.")));
    renderApp("/insurance/clients/15");
    await userEvent.click(await screen.findByRole("button", { name: "Assign to employee" }));
    const dialog = await pickEmployee("Neha INS");
    expect(await within(dialog).findByText(/no longer available to you/)).toBeInTheDocument();
  });

  it("does not offer Assign to an ordinary Insurance user", async () => {
    server.use(...handlers(false));
    renderApp("/insurance/clients/9");
    expect(await screen.findByRole("button", { name: "Edit client" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Assign to employee" })).toBeNull();
  });
});

describe("CRM link controls refresh after a change, without a reload", () => {
  const CAPS = { view_crm_links: true, hand_over_responsibility: true };
  const SHOW = "Show CRM links (Insurance verifiers)";

  /** The record's detail as the server answers it before and after the write. The second answer
   * is held back until the test releases it. */
  function changingRecord(id: number, before: InsuranceClient, after: InsuranceClient, path: string) {
    const state = { written: false, reread: 0, release: () => undefined as void };
    const gate = new Promise<void>((resolve) => { state.release = () => resolve(); });
    server.use(
      http.get(`*/api/v1/insurance/clients/${id}/`, async () => {
        if (!state.written) return HttpResponse.json(before);
        state.reread += 1;
        await gate;
        return HttpResponse.json({ ...after, capabilities: CAPS });
      }),
      http.post(`*/api/v1/insurance/clients/${id}/${path}/`, () => {
        state.written = true;
        return HttpResponse.json(after); // a write's answer carries no capabilities
      }),
      ...handlers(true),
    );
    return state;
  }

  it("after an ownership assignment", async () => {
    const state = changingRecord(15, UNASSIGNED, { ...UNASSIGNED, responsible_employee: TEAM[1], version: 3 }, "assign");
    renderApp("/insurance/clients/15");
    await userEvent.click(await screen.findByRole("button", { name: "Assign to employee" }));
    expect(screen.queryByRole("button", { name: SHOW })).toBeNull();
    await pickEmployee("Ravi INS");
    await waitFor(() => expect(state.reread).toBeGreaterThan(0));
    expect(screen.queryByRole("button", { name: SHOW })).toBeNull(); // nothing is assumed
    state.release();
    expect(await screen.findByRole("button", { name: SHOW })).toBeInTheDocument();
  });

  it("after a record is reactivated", async () => {
    const state = changingRecord(9, { ...CLIENT, is_active: false }, { ...CLIENT, is_active: true, version: 3 }, "active");
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Reactivate" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Reactivate" }));
    await waitFor(() => expect(state.reread).toBeGreaterThan(0));
    expect(screen.queryByRole("button", { name: SHOW })).toBeNull();
    state.release();
    expect(await screen.findByRole("button", { name: SHOW })).toBeInTheDocument();
  });
});

describe("Responsible employee defaults to self", () => {
  it("a non-manager's new client form shows a read-only field and sends no responsible_employee", async () => {
    const seen: Captured[] = [];
    server.use(...handlers(false), http.post("*/api/v1/insurance/clients/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json(CLIENT, { status: 201 });
    }));
    renderApp("/insurance/clients");
    await userEvent.click(await screen.findByRole("button", { name: "New client" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Responsible employee")).toBeDisabled();
    expect(within(dialog).queryByRole("combobox", { name: /Responsible employee/ })).toBeNull();
    await userEvent.type(within(dialog).getByLabelText(/^Client name/), "Asha Rao");
    await userEvent.type(within(dialog).getByLabelText(/^Mobile/), "9876543210");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create client" }));
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(seen[0].body).not.toHaveProperty("responsible_employee");
  });

  it("a manager can pick another employee and it is sent", async () => {
    const seen: Captured[] = [];
    server.use(...handlers(true), http.post("*/api/v1/insurance/clients/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json(CLIENT, { status: 201 });
    }));
    renderApp("/insurance/clients");
    await userEvent.click(await screen.findByRole("button", { name: "New client" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/^Client name/), "Asha Rao");
    await userEvent.type(within(dialog).getByLabelText(/^Mobile/), "9876543210");
    await userEvent.click(within(dialog).getByRole("combobox", { name: /Responsible employee/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Ravi INS" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Create client" }));
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(seen[0].body).toMatchObject({ responsible_employee: 6 });
  });
});
