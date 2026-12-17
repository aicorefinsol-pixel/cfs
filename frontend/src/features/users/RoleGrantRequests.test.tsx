import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { User } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderWithProviders } from "../../test/utils";
import type { RoleGrantRequest } from "./roleGrantApi";
import { UserFormDialog } from "./UserFormDialog";
import { UsersPage } from "./UsersPage";

const BASE = "*/api/v1/users/role-grant-requests/";

const RAVI: User = {
  id: 7, email: "ravi@example.com", first_name: "Ravi", last_name: "Sharma", full_name: "Ravi Sharma",
  roles: ["Employee"], is_active: true, last_login: null, date_joined: "",
};

function makeRequest(overrides: Partial<RoleGrantRequest> = {}): RoleGrantRequest {
  return {
    id: 11,
    status: "PENDING",
    requested_role: "Insurance Manager",
    reason: "Covers renewals while the manager is away",
    target: { id: 7, full_name: "Ravi Sharma", email: "ravi@example.com", department: "Insurance" },
    requested_by: { id: 2, full_name: "Neha Admin" },
    created_at: "2026-11-10T10:00:00+05:30",
    decided_by: null,
    decided_at: null,
    decision_note: "",
    executed_by: null,
    executed_at: null,
    version: 1,
    history: [{ event: "REQUESTED", actor: { id: 2, full_name: "Neha Admin" }, at: "2026-11-10T10:00:00+05:30", note: "" }],
    can_approve: true,
    can_reject: true,
    can_execute: false,
    ...overrides,
  };
}

const page = (results: RoleGrantRequest[]) => ({ count: results.length, next: null, previous: null, results });

function usersList() {
  return http.get("*/api/v1/users/", () => HttpResponse.json({ count: 1, next: null, previous: null, results: [RAVI] }));
}

async function openRequestsTab() {
  await userEvent.click(await screen.findByRole("tab", { name: "Insurance Manager access requests" }));
}

describe("Insurance Manager access request dialog", () => {
  it("requires a reason and posts the user and reason", async () => {
    const bodies: unknown[] = [];
    server.use(
      signedInAs("Admin"),
      usersList(),
      http.post(BASE, async ({ request }) => {
        bodies.push(await request.json());
        return HttpResponse.json(makeRequest(), { status: 201 });
      }),
    );
    renderWithProviders(<UsersPage />);
    await userEvent.click(await screen.findByRole("button", { name: /Request Insurance Manager access for Ravi Sharma/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("ravi@example.com")).toBeInTheDocument();
    expect(within(dialog).getByText("Insurance Manager")).toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole("button", { name: "Submit request" }));
    expect(await within(dialog).findByText("Enter the business reason.")).toBeInTheDocument();
    expect(bodies).toHaveLength(0);

    await userEvent.type(within(dialog).getByLabelText("Business reason"), "Covers renewals");
    await userEvent.click(within(dialog).getByRole("button", { name: "Submit request" }));
    expect(await within(dialog).findByText(/Nothing is granted yet/)).toBeInTheDocument();
    expect(bodies).toEqual([{ user: 7, reason: "Covers renewals" }]);
  });

  it("shows an ineligible-target error from the server", async () => {
    server.use(
      signedInAs("Admin"),
      usersList(),
      http.post(BASE, () =>
        HttpResponse.json(
          { code: "ineligible_target", message: "This user already holds Insurance Manager.", fields: {} },
          { status: 400 },
        ),
      ),
    );
    renderWithProviders(<UsersPage />);
    await userEvent.click(await screen.findByRole("button", { name: /Request Insurance Manager access for Ravi Sharma/ }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Business reason"), "Needed");
    await userEvent.click(within(dialog).getByRole("button", { name: "Submit request" }));
    expect(await within(dialog).findByText("This user already holds Insurance Manager.")).toBeInTheDocument();
    expect(within(dialog).queryByText(/Nothing is granted yet/)).not.toBeInTheDocument();
  });
});

describe("Insurance Manager access requests list", () => {
  it("renders statuses and sends the status filter", async () => {
    const statuses: (string | null)[] = [];
    server.use(
      signedInAs("Admin"),
      usersList(),
      http.get(BASE, ({ request }) => {
        const status = new URL(request.url).searchParams.get("status");
        statuses.push(status);
        return HttpResponse.json(
          page([makeRequest({ status: status === "APPROVED" ? "APPROVED" : "PENDING" })]),
        );
      }),
    );
    renderWithProviders(<UsersPage />);
    await openRequestsTab();
    const table = await screen.findByRole("table", { name: "Insurance Manager access requests" });
    expect(await within(table).findByText("Ravi Sharma")).toBeInTheDocument();
    expect(within(table).getByText("Pending")).toBeInTheDocument();
    expect(within(table).getByText("Neha Admin")).toBeInTheDocument();
    expect(within(table).getByText("Covers renewals while the manager is away")).toBeInTheDocument();
    expect(statuses[0]).toBe("PENDING");

    await userEvent.click(screen.getByRole("combobox", { name: "Request status" }));
    await userEvent.click(await screen.findByRole("option", { name: "Approved - awaiting execution" }));
    await waitFor(() => expect(statuses).toContain("APPROVED"));
    expect(await screen.findAllByText("Approved - awaiting execution")).not.toHaveLength(0);
  });

  it("shows the full history in the details dialog", async () => {
    const detail = makeRequest({
      status: "EXECUTED",
      decided_by: { id: 3, full_name: "Omar Admin" },
      decided_at: "2026-11-11T10:00:00+05:30",
      decision_note: "Looks right",
      executed_by: { id: 3, full_name: "Omar Admin" },
      executed_at: "2026-11-12T10:00:00+05:30",
      can_approve: false, can_reject: false, can_execute: false,
      history: [
        { event: "REQUESTED", actor: { id: 2, full_name: "Neha Admin" }, at: "2026-11-10T10:00:00+05:30", note: "" },
        { event: "APPROVED", actor: { id: 3, full_name: "Omar Admin" }, at: "2026-11-11T10:00:00+05:30", note: "Looks right" },
        { event: "EXECUTED", actor: { id: 3, full_name: "Omar Admin" }, at: "2026-11-12T10:00:00+05:30", note: "" },
      ],
    });
    server.use(
      signedInAs("Admin"),
      usersList(),
      http.get(BASE, () => HttpResponse.json(page([detail]))),
      http.get(`${BASE}11/`, () => HttpResponse.json(detail)),
    );
    renderWithProviders(<UsersPage />);
    await openRequestsTab();
    await userEvent.click(await screen.findByRole("button", { name: "View request for Ravi Sharma" }));
    const dialog = await screen.findByRole("dialog");
    const history = await within(dialog).findByRole("list", { name: "Request history" });
    const items = within(history).getAllByRole("listitem");
    expect(items).toHaveLength(3);
    expect(items[0]).toHaveTextContent("Requested by Neha Admin");
    expect(items[1]).toHaveTextContent("Approved by Omar Admin");
    expect(items[1]).toHaveTextContent("Looks right");
    expect(items[2]).toHaveTextContent("Executed by Omar Admin");
    expect(within(dialog).getByText("Business reason")).toBeInTheDocument();
    expect(within(dialog).getByText("Covers renewals while the manager is away")).toBeInTheDocument();
  });
});

describe("Insurance Manager access decisions", () => {
  function serveDetail(detail: () => RoleGrantRequest) {
    server.use(
      signedInAs("Admin"),
      usersList(),
      http.get(BASE, () => HttpResponse.json(page([detail()]))),
      http.get(`${BASE}11/`, () => HttpResponse.json(detail())),
    );
  }

  async function openDetail() {
    renderWithProviders(<UsersPage />);
    await openRequestsTab();
    await userEvent.click(await screen.findByRole("button", { name: "View request for Ravi Sharma" }));
    return screen.findByRole("dialog");
  }

  it("lets an approver approve with an optional note", async () => {
    let current = makeRequest();
    const bodies: unknown[] = [];
    serveDetail(() => current);
    server.use(
      http.post(`${BASE}11/approve/`, async ({ request }) => {
        bodies.push(await request.json());
        current = makeRequest({ status: "APPROVED", can_approve: false, can_reject: false, can_execute: true, decision_note: "OK" });
        return HttpResponse.json(current);
      }),
    );
    const dialog = await openDetail();
    await userEvent.type(await within(dialog).findByLabelText("Decision note"), "OK");
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve" }));
    expect(await within(dialog).findByRole("button", { name: "Execute grant" })).toBeInTheDocument();
    expect(bodies).toEqual([{ note: "OK" }]);
    expect(within(dialog).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("requires a reason to reject", async () => {
    const bodies: unknown[] = [];
    let current = makeRequest();
    serveDetail(() => current);
    server.use(
      http.post(`${BASE}11/reject/`, async ({ request }) => {
        bodies.push(await request.json());
        current = makeRequest({ status: "REJECTED", can_approve: false, can_reject: false });
        return HttpResponse.json(current);
      }),
    );
    const dialog = await openDetail();
    const reject = await within(dialog).findByRole("button", { name: "Reject" });
    expect(reject).toBeDisabled();
    await userEvent.type(within(dialog).getByLabelText("Decision note"), "Not needed");
    expect(reject).toBeEnabled();
    await userEvent.click(reject);
    await waitFor(() => expect(bodies).toEqual([{ reason: "Not needed" }]));
    await waitFor(() => expect(within(dialog).queryByRole("button", { name: "Reject" })).not.toBeInTheDocument());
  });

  it("shows no decision buttons to the requester and explains why", async () => {
    serveDetail(() => makeRequest({ can_approve: false, can_reject: false }));
    const dialog = await openDetail();
    expect(await within(dialog).findByText("A different Admin must decide this request.")).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Execute grant" })).not.toBeInTheDocument();
  });

  it("executes only after a confirm step", async () => {
    let current = makeRequest({ status: "APPROVED", can_approve: false, can_reject: false, can_execute: true });
    let executed = 0;
    serveDetail(() => current);
    server.use(
      http.post(`${BASE}11/execute/`, () => {
        executed += 1;
        current = makeRequest({ status: "EXECUTED", can_approve: false, can_reject: false, can_execute: false });
        return HttpResponse.json(current);
      }),
    );
    const dialog = await openDetail();
    await userEvent.click(await within(dialog).findByRole("button", { name: "Execute grant" }));
    expect(await screen.findByText("Grant Insurance Manager to Ravi Sharma?")).toBeInTheDocument();
    expect(executed).toBe(0);
    await userEvent.click(screen.getByRole("button", { name: "Confirm grant" }));
    await waitFor(() => expect(executed).toBe(1));
    expect(await within(dialog).findByText("Insurance Manager has been granted.")).toBeInTheDocument();
  });

  it("reloads and says so when the request changed (409)", async () => {
    let current = makeRequest();
    serveDetail(() => current);
    server.use(
      http.post(`${BASE}11/approve/`, () => {
        current = makeRequest({ status: "REJECTED", can_approve: false, can_reject: false });
        return HttpResponse.json(
          { code: "stale_request", message: "Someone else decided this request.", fields: {} },
          { status: 409 },
        );
      }),
    );
    const dialog = await openDetail();
    await userEvent.click(await within(dialog).findByRole("button", { name: "Approve" }));
    expect(await within(dialog).findByText(/This request changed; reloaded/)).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument());
    expect(within(dialog).getByText("Rejected")).toBeInTheDocument();
  });
});

describe("Insurance Manager access gating", () => {
  it("shows no request UI and makes no request to a user without accounts.manage_users", async () => {
    let calls = 0;
    server.use(
      signedInAs("HR"),
      usersList(),
      http.get(BASE, () => {
        calls += 1;
        return HttpResponse.json(page([]));
      }),
      http.post(BASE, () => {
        calls += 1;
        return HttpResponse.json(makeRequest(), { status: 201 });
      }),
    );
    renderWithProviders(<UsersPage />);
    expect(await screen.findByText("ravi@example.com")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Insurance Manager access requests" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Request Insurance Manager access/ })).not.toBeInTheDocument();
    expect(calls).toBe(0);
  });
});

describe("User dialog and Insurance Manager", () => {
  it("does not offer Insurance Manager for adding and points to the request workflow", async () => {
    server.use(signedInAs("Admin"));
    renderWithProviders(<UserFormDialog open onClose={() => {}} />);
    expect(await screen.findByRole("checkbox", { name: "Employee" })).toBeInTheDocument();
    expect(screen.queryByRole("checkbox", { name: "Insurance Manager" })).not.toBeInTheDocument();
    expect(screen.getByText(/Request Insurance Manager access/)).toBeInTheDocument();
  });

  it("still shows Insurance Manager, removable, for a user who holds it", async () => {
    server.use(signedInAs("Admin"));
    renderWithProviders(<UserFormDialog open user={{ ...RAVI, roles: ["Employee", "Insurance Manager"] }} onClose={() => {}} />);
    const box = await screen.findByRole("checkbox", { name: "Insurance Manager" });
    expect(box).toBeChecked();
    expect(box).toBeEnabled();
  });
});
