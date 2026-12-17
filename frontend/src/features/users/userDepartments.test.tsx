/** User Management departments (27 Oct 2026): an Admin picks the department when adding a user
 * and moves a linked user to another department; the list shows and filters by it. The server
 * stores it on the employee record and derives access from it (the screen only sends the id). */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse, type JsonBodyType } from "msw";
import { describe, expect, it } from "vitest";

import type { User } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp, renderWithProviders } from "../../test/utils";
import { UserFormDialog } from "./UserFormDialog";

const INS = { id: 2, code: "INS", name: "Insurance" };
const LOAN = { id: 3, code: "LOAN", name: "Loans" };
const NEHA: User = {
  id: 9, email: "neha@example.com", first_name: "Neha", last_name: "Jain", full_name: "Neha Jain",
  roles: ["Employee"], is_active: true, last_login: null, date_joined: "", employee_id: 41, department: INS,
};

function capture(method: "post" | "patch", url: string, reply: (body: Record<string, unknown>) => JsonBodyType) {
  const bodies: Record<string, unknown>[] = [];
  server.use(signedInAs("Admin"), http[method](url, async ({ request }) => {
    const body = (await request.json()) as Record<string, unknown>;
    bodies.push(body);
    return HttpResponse.json(reply(body), { status: method === "post" ? 201 : 200 });
  }));
  return bodies;
}

async function pick(label: RegExp, option: string) {
  await userEvent.click(screen.getByRole("combobox", { name: label }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}

describe("Departments in User Management", () => {
  it("creates a user in the Insurance department", async () => {
    let closed = false;
    const bodies = capture("post", "*/api/v1/users/", (b) => ({ ...NEHA, email: b.email }));
    renderWithProviders(<UserFormDialog open onClose={() => { closed = true; }} />);
    await userEvent.type(screen.getByLabelText(/email/i), "neha@example.com");
    await userEvent.type(screen.getByLabelText(/first name/i), "Neha");
    await userEvent.type(screen.getByLabelText(/^password/i), "Ledger-Sandstone-2026");
    await pick(/department/i, "INS — Insurance");
    await userEvent.click(screen.getByRole("button", { name: "Add user" }));
    await waitFor(() => expect(closed).toBe(true));
    expect(bodies).toEqual([{ email: "neha@example.com", first_name: "Neha", last_name: "", roles: [],
      password: "Ledger-Sandstone-2026", department: 2 }]);
  });

  it("asks for a name before creating the employee record, and sends nothing", async () => {
    const bodies = capture("post", "*/api/v1/users/", (b) => b);
    renderWithProviders(<UserFormDialog open onClose={() => {}} />);
    await userEvent.type(screen.getByLabelText(/email/i), "noname@example.com");
    await userEvent.type(screen.getByLabelText(/^password/i), "Ledger-Sandstone-2026");
    await pick(/department/i, "LOAN — Loans");
    await userEvent.click(screen.getByRole("button", { name: "Add user" }));
    expect(await screen.findByText("Enter a name: the employee record needs one.")).toBeInTheDocument();
    expect(bodies).toEqual([]);
  });

  it("creates a user without a department exactly as before", async () => {
    const bodies = capture("post", "*/api/v1/users/", (b) => ({ ...NEHA, department: null, employee_id: null, email: b.email }));
    renderWithProviders(<UserFormDialog open onClose={() => {}} />);
    await userEvent.type(screen.getByLabelText(/email/i), "plain@example.com");
    await userEvent.type(screen.getByLabelText(/^password/i), "Ledger-Sandstone-2026");
    await userEvent.click(screen.getByRole("button", { name: "Add user" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).not.toHaveProperty("department");
  });

  it("moves a linked user from Insurance to Loans and sends only the change", async () => {
    let closed = false;
    const bodies = capture("patch", "*/api/v1/users/9/", () => ({ ...NEHA, department: LOAN }));
    renderWithProviders(<UserFormDialog open user={NEHA} onClose={() => { closed = true; }} />);
    await waitFor(() => expect(screen.getByRole("combobox", { name: /department/i })).toHaveTextContent("INS — Insurance"));
    await pick(/department/i, "LOAN — Loans");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(closed).toBe(true));
    expect(bodies).toEqual([{ first_name: "Neha", last_name: "Jain", roles: ["Employee"], is_active: true, department: 3 }]);
  });

  it("does not send the department when it did not change", async () => {
    const bodies = capture("patch", "*/api/v1/users/9/", () => NEHA);
    renderWithProviders(<UserFormDialog open user={NEHA} onClose={() => {}} />);
    await screen.findByText("INS — Insurance");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).not.toHaveProperty("department");
  });

  it("explains that an unlinked login has no department to change", async () => {
    server.use(signedInAs("Admin"));
    renderWithProviders(<UserFormDialog open user={{ ...NEHA, employee_id: null, department: null }} onClose={() => {}} />);
    expect(screen.getByRole("combobox", { name: /department/i })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByText(/No employee record is linked to this login/)).toBeInTheDocument();
  });

  it("does not offer a change of one's own department", async () => {
    server.use(signedInAs("Admin"));
    renderWithProviders(<UserFormDialog open user={{ ...NEHA, id: 1 }} onClose={() => {}} />);
    await waitFor(() => expect(screen.getByRole("combobox", { name: /department/i })).toHaveAttribute("aria-disabled", "true"));
    expect(screen.getByText(/cannot change your own department/)).toBeInTheDocument();
  });

  it("shows the department column and filters the list by department", async () => {
    const seen: (string | null)[] = [];
    server.use(signedInAs("Admin"), http.get("*/api/v1/users/", ({ request }) => {
      seen.push(new URL(request.url).searchParams.get("department"));
      return HttpResponse.json({ count: 1, next: null, previous: null, results: [NEHA] });
    }));
    renderApp("/admin/users");
    const table = await screen.findByRole("table");
    const row = (await within(table).findByText("neha@example.com")).closest("tr") as HTMLElement;
    expect(within(row).getByText("Insurance")).toBeInTheDocument();
    await pick(/^department/i, "Loans");
    await waitFor(() => expect(seen).toContain("LOAN"));
  });
});
