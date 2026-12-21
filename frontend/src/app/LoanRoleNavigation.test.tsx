import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { UserFormDialog } from "../features/users/UserFormDialog";
import { makeActivity, makeTask } from "../features/tasks/testData";
import { makeMe, server, signedInAs } from "../test/server";
import { renderApp, renderWithProviders } from "../test/utils";

// 6 Nov 2026 (accounts 0025_loan_role): the single "Loan" role. A Loan employee is normally filed
// in the LOAN department, which adds the existing LOAN verifier capability. The Loan clients menu
// is department-scoped (or Admin), matching backend can_view_loan_clients; it is not granted by role alone.
const LOAN_DEPT = { id: 5, code: "LOAN", name: "Loans" };
// accounts 0025 (own tasks, own responsibilities) + 0026 (create and assign tasks; owner decision).
const LOAN_ROLE_PERMS = ["recurring.view_own_responsibilities", "tasks.assign", "tasks.create_task", "tasks.view_own_tasks"];
const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
// The own-employee record the My overdue cases page reads.
const ownEmployee = () => http.get("*/api/v1/employees/me/", () => HttpResponse.json({ id: 42, full_name: "Rahul Verma" }));

function loanEmployee({ role = true, department = true } = {}) {
  return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Loan", {
    roles: (role ? ["Loan"] : []) as never,
    permissions: role ? LOAN_ROLE_PERMS : [],
    department_capabilities: department ? ["department.verify_transactions"] : [],
    transaction_verify_buckets: department ? ["LOAN"] : [],
    department: department ? LOAN_DEPT : undefined,
  })));
}

async function menuLabels() {
  const nav = await screen.findByRole("navigation", { name: "Main" });
  return within(nav).getAllByRole("link").map((link) => link.textContent);
}

describe("Loan role and department navigation", () => {
  it("a Loan employee in the LOAN department sees exactly these tabs, in this order", async () => {
    server.use(loanEmployee(), ownEmployee(), http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page([]))));
    renderApp("/");
    expect(await menuLabels()).toEqual(
      ["Home", "My profile", "Tasks", "My overdue cases", "Responsibilities", "Leads", "Loan clients"]);
    const nav = screen.getByRole("navigation", { name: "Main" });
    for (const [name, href] of [["Home", "/"], ["My profile", "/profile"], ["Tasks", "/tasks"],
      ["My overdue cases", "/overdue-cases"], ["Responsibilities", "/responsibilities"], ["Loan clients", "/loan-clients"]]) {
      expect(within(nav).getByRole("link", { name })).toHaveAttribute("href", href);
    }
  });

  it("the role alone (not filed in LOAN) has no Transaction verification: that stays department-bound", async () => {
    server.use(loanEmployee({ department: false }));
    renderApp("/");
    // The "Leads" label is department-based (OPS, LOAN, INS, HR), so the role alone keeps "CFS Leads" (as in navigation.test).
    expect(await menuLabels()).toEqual(["Home", "My profile", "Tasks", "My overdue cases", "Responsibilities", "CFS Leads"]);
  });

  it("a LOAN-department member WITHOUT the Loan role gets no Tasks or Responsibilities (the role is the only grant)", async () => {
    server.use(loanEmployee({ role: false }));
    renderApp("/");
    // Dec 2026: Transaction verification is removed from the LOAN department menu (the page and permission stay).
    expect(await menuLabels()).toEqual(["Home", "My profile", "My overdue cases", "Leads", "Loan clients"]);
  });

  it("there is no separate Cases tab or page: 'Cases' is the existing My overdue cases page", async () => {
    server.use(loanEmployee());
    renderApp("/");
    const labels = await menuLabels();
    expect(labels.filter((l) => /cases/i.test(l ?? ""))).toEqual(["My overdue cases"]);
    const view = renderApp("/cases");
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
    view.unmount();
  });

  // Combined roles: other roles keep adding THEIR tabs; Loan itself adds nothing beyond its set.
  function combined(extraRole: string, extraPerms: string[]) {
    return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Loan", {
      roles: ["Loan", extraRole] as never,
      permissions: [...new Set([...LOAN_ROLE_PERMS, ...extraPerms])].sort(),
      department: LOAN_DEPT, department_capabilities: ["department.verify_transactions"], transaction_verify_buckets: ["LOAN"],
    })));
  }

  it("Loan + Employee shows the same tabs as Loan alone (Employee adds nothing new)", async () => {
    server.use(combined("Employee", ["tasks.assign", "tasks.create_task"]));
    renderApp("/");
    expect(await menuLabels()).toEqual(
      ["Home", "My profile", "Tasks", "My overdue cases", "Responsibilities", "Leads", "Loan clients"]);
  });

  it("Loan + Operations Manager also shows the Operations Manager's tabs (from that role, not Loan)", async () => {
    server.use(combined("Operations Manager", ["org.view_team_employees", "tasks.create_task", "tasks.view_team_tasks",
      "tasks.manage_team_tasks", "tasks.assign", "recurring.manage_team_responsibilities", "overdue.review_team_cases"]));
    renderApp("/");
    const labels = await menuLabels();
    for (const extra of ["Overdue review queue", "Schedules", "Employees", "Operations monitor", "Completion reviews"]) {
      expect(labels).toContain(extra);
    }
  });
});

describe("Loan role: the existing pages open", () => {
  it("Tasks: received and scheduled tasks, with New task (create and assign)", async () => {
    server.use(loanEmployee(),
      http.get("*/api/v1/tasks/daily-activities/", () => HttpResponse.json({
        date: "2026-11-06", server_time: "2026-11-06T05:30:00Z",
        activities: [makeActivity({ task_id: 41, responsibility: { id: 9, code: "DISBURSAL_MIS", name: "Disbursal MIS" } })],
      })),
      http.get("*/api/v1/tasks/", () => HttpResponse.json(page([makeTask({ id: 8, title: "Check disbursal documents", department: LOAN_DEPT })]))));
    renderApp("/tasks");
    expect(await screen.findByRole("heading", { name: "Tasks", level: 1 })).toBeInTheDocument();
    const daily = await screen.findByRole("table", { name: "Daily / scheduled responsibilities" });
    expect(await within(daily).findByText("Disbursal MIS")).toBeInTheDocument();
    const assigned = screen.getByRole("table", { name: "Assigned tasks" });
    expect(await within(assigned).findByText("Check disbursal documents")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New task" })).toBeInTheDocument(); // tasks.create_task (0026)
  });

  it("Responsibilities: only their own, read only", async () => {
    const own = { id: 9, code: "DISBURSAL_MIS", name: "Disbursal MIS", description: "", priority: "MEDIUM", is_active: true,
      department: LOAN_DEPT, category: { id: 3, code: "OPERATIONS", name: "Operations" }, my_effective_from: "2026-11-01" };
    server.use(loanEmployee(), http.get("*/api/v1/responsibilities/", () => HttpResponse.json([own])));
    renderApp("/responsibilities");
    expect(await screen.findByRole("heading", { name: "Responsibilities", level: 1 })).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Disbursal MIS")).toBeInTheDocument();
    for (const name of ["Add responsibility", "Edit", "Change owner", "Add schedule", "Deactivate"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
  });

  it("hides Transaction verification from Loan navigation while keeping its existing route available", async () => {
    server.use(loanEmployee(), ownEmployee(), http.get("*/api/v1/overdue-cases/", () => HttpResponse.json(page([]))),
      http.get("*/api/v1/crm/transactions/", () => HttpResponse.json(page([]))));
    const first = renderApp("/overdue-cases");
    expect(await screen.findByRole("heading", { name: "My overdue cases", level: 1 })).toBeInTheDocument();
    const menu = await menuLabels(); // read while the page (and its menu) is still rendered
    expect(menu).not.toContain("Transaction verification");
    first.unmount();
    renderApp("/crm/transactions");
    expect(await screen.findByRole("heading", { level: 1, name: /Business transactions/i })).toBeInTheDocument();
  });

  it.each(["/employees", "/schedules", "/overdue-cases/review", "/clients", "/admin/users", "/insurance/clients"])(
    "%s is refused with the existing access-denied page", async (path) => {
      server.use(loanEmployee());
      renderApp(path);
      expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
    });
});

describe("Loan role: assignable in User Management", () => {
  it("an Admin sees exactly one Loan role checkbox and can tick it", async () => {
    server.use(signedInAs("Admin"));
    renderWithProviders(<UserFormDialog open onClose={() => {}} />);
    const boxes = await screen.findAllByRole("checkbox", { name: "Loan" });
    expect(boxes).toHaveLength(1);
    await userEvent.click(boxes[0]);
    expect(boxes[0]).toBeChecked();
    for (const absent of ["Loan Employee", "Loan Manager", "Loan Verifier", "Loan Admin"]) {
      expect(screen.queryByRole("checkbox", { name: absent })).toBeNull();
    }
  });
});
