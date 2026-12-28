import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { RoleName } from "../api/types";
import { server, signedInAs, signedInAsRoles } from "../test/server";
import { renderApp } from "../test/utils";

const EXPECTED: Record<RoleName, string[]> = {
  Employee: ["Home", "My profile", "Tasks", "My overdue cases"],

  "Operations Manager": [
    "Home",
    "My profile",
    "Tasks",
    "My overdue cases",
    "Overdue review queue",
    "Responsibilities",
    "Schedules",
    "Employees",
    "CFS Monitor",
    "Completion reviews",
  ],

  HR: [
    "Home",
    "My profile",
    "Tasks",
    "My overdue cases",
    "Overdue review queue",
    "Responsibilities",
    "Schedules",
    "Employees",
    "KRA performance",
    "KRA configuration",
    "Audit log",
    "Login history",
    "Company calendar", // Dec 2026: HR maintains the Company Calendar
    "Completion reviews",
    "IAP verification", // N5 (27 Oct 2026): HR verifies RM IAP session evidence (accounts 0015)
    "IAP Management", // HR IAP events: Pre-IAP Leads + IAP Recorder (HR only)
    "Hiring Workspace", // HR Hiring (H10): HR works the requirements assigned to them
    "SLA reason review", // HR sees only their own overdue reasons
    "My IAP submissions", // HR Performance H05-H07: HR reports the IAPs they led (role-based, own data only)
  ],

  Admin: [
    "Home",
    "My profile",
    "Tasks",
    "My overdue cases",
    "Overdue review queue",
    "Responsibilities",
    "Schedules",
    "Employees",
    "KRA performance",
    "KRA configuration",
    "Departments",
    "Users",
    "Verification rules", // P2 (27 Oct 2026): Admin configures who verifies which business
    "Audit log",
    "Login history",
    "Company calendar",
    "Option lists",
    "CFS Monitor",
    "Command center",
    "Lead Management",
    "Completion reviews",
    "Clients",
    "Portfolio reviews",
    "RM Pipeline",
    "Source analytics", // Dec 2026: Admin reads the lead-source funnel
    "IAPs",
    // Dec 2026: "HR IAP events", "H10 hiring matrix" and "HR IAP submissions" are hidden from the Admin menu (hide only; the Boss keeps them).
    "HR IAP settings", // DM coordinator and event-based period
    "Hiring requirements", // HR Hiring (H10): Admin creates and manages requirements
    "SLA reason review", // consolidated overdue-reason review centre
    "RM dashboards",
    "Incentives",
  ],

  // The two lead roles are held on top of Employee (Tasks, My overdue cases) and add read-only
  // access to their own current Responsibilities. Neither sees Schedules.
  "Digital Marketing Executive": [
    "Home",
    "My profile",
    "Tasks",
    "My overdue cases",
    "Responsibilities",
    "Lead Management",
    "Lead Rotation", // DME: the former "Import leads" item (general import kept inside it)
    "Source analytics", // Dec 2026: the DM reads the source funnel and journeys
  ],

  "Relationship Manager": [
    "Home",
    "My profile",
    "Tasks",
    "My overdue cases",
    "Responsibilities",
    "Leads", // Dec 2026: the RM Workspace entry; replaces "My leads" and "CFS Pipeline" for an RM
    "Clients",
    "Review schedule", // 31 Oct 2026: the RM's own clients due / overdue for a portfolio review
    "My pipeline", // Dec 2026: lead pipeline, client opportunities, pending closure (replaces "RM Pipeline" for an RM)
    "IAPs",
    "My dashboard",
    "My schedule", // P3 (27 Oct 2026): RM self-service appointments
    "Incentives",
  ],

  // 18 Oct: Boss is held on top of Admin in practice. 30 Oct 2026: no portfolio-review authority.
  Boss: [
    "Home",
    "My profile",
    "My overdue cases",
    "KRA performance",
    "KRA configuration",
    "Audit log",
    "Login history",
    "Company calendar", // Dec 2026: read-only for Boss (HR maintains it)
    "Clients",
    "RM Pipeline",
    "IAPs",
    "HR IAP events",
    "HR IAP settings",
    "Hiring requirements",
    "H10 hiring matrix",
    "SLA reason review",
    "HR IAP submissions", // HR Performance H05-H07: the Boss reads submissions (never decides)
    "RM dashboards",
    "Incentives",
  ],

  "MIS Executive": [
    "Home",
    "My profile",
    "My overdue cases",
    "Clients",
    // P1 (27 Oct 2026): no role-wide verification any more; an MIS Executive filed under a
    // verifying department gets "Transaction verification" from its department capabilities.
    "RM Pipeline",
    "IAPs",
    "KPI actuals",
  ],

  // The Insurance role's own task / responsibility pages. The Insurance screens appear only when the
  // server reports insurance_access (the role), which makeMe() does not set.
  Insurance: ["Home", "My profile", "Tasks", "My overdue cases", "Responsibilities"],
  // The role alone opens nothing (Insurance access also needs the Insurance role).
  "Insurance Manager": ["Home", "My profile", "My overdue cases"],
  // The Loan role: own tasks and own responsibilities. "Business transactions" comes from the LOAN
  // department capability (see LoanRoleNavigation.test.tsx), never from the role.
  Loan: ["Home", "My profile", "Tasks", "My overdue cases", "Responsibilities"],
};

describe("Portfolio reviews are Admin-only", () => {
  it("shows the Admin the queue but never a Boss, even one who also holds Admin", async () => {
    server.use(signedInAsRoles("Admin", "Boss"));
    // 25 Dec 2026: in the Admin Panel the queue is an Approvals tab and "Command center" a Settings tab
    const approvals = renderApp("/approvals");
    const tabs = await screen.findByRole("navigation", { name: "Approvals tabs" });
    expect(within(tabs).getAllByRole("link").map((l) => l.textContent)).not.toContain("Portfolio reviews");
    approvals.unmount();
    renderApp("/settings");
    const settings = await screen.findByRole("navigation", { name: "Settings tabs" });
    expect(within(settings).getAllByRole("link").map((l) => l.textContent)).toContain("Command center"); // the Admin items are still there
  });

  it("sends a Boss who opens the queue address to the not-allowed page", async () => {
    server.use(signedInAsRoles("Admin", "Boss"));
    renderApp("/clients/reviews");
    expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
  });
});

const HELD_WITH_EMPLOYEE: RoleName[] = ["Digital Marketing Executive", "Relationship Manager"];

describe("Navigation per role (F3)", () => {
  for (const [role, items] of Object.entries(EXPECTED) as [RoleName, string[]][]) {
    it(`${role} sees ${items.join(", ")}`, async () => {
      server.use(HELD_WITH_EMPLOYEE.includes(role) ? signedInAsRoles("Employee", role) : signedInAs(role));
      renderApp("/");
      const nav = await screen.findByRole("navigation", { name: "Main" });
      const labels = within(nav).getAllByRole("link").map((link) => link.textContent);
      if (role === "Admin") {
        // 25 Dec 2026: an Admin has the six-menu Admin Panel. The screens the flat menu used to list (`items`, plus
        // "CFS Pipeline") must all still be reachable as tabs inside those menus: nothing was dropped or added.
        expect(labels).toEqual(["Home", "Approvals", "Sales", "Clients", "Team", "Settings"]);
        const reachable = new Set<string>(["Home", "Clients"]); // single-screen menus have no tab row
        for (const path of ["/approvals", "/sales", "/team", "/settings"]) {
          const view = renderApp(path);
          const tabs = await screen.findByRole("navigation", { name: /tabs$/ });
          within(tabs).getAllByRole("link").forEach((l) => reachable.add(l.textContent ?? ""));
          view.unmount();
        }
        reachable.delete("Pending Not Interested requests"); // the one tab that has no entry in the old flat menu
        expect([...reachable].sort()).toEqual([...items, "CFS Pipeline"].sort());
        return;
      }
      // 8 Dec 2026 (one Business Leads tab): every signed-in employee gets exactly one lead entry. Sent, Received, All,
      // reports and targets are tabs inside it; there is no separate sourcing, lead-reports or prospects menu.
      // Dec 2026: an RM (leads.work_own_leads) gets the RM Workspace instead of a separate Business leads entry.
      expect(labels).toEqual(role === "Relationship Manager" ? items : [...items, "Leads"]);
      if (HELD_WITH_EMPLOYEE.includes(role)) expect(labels).not.toContain("Schedules");
    });
  }
});

// Daily KRA progress: the server's access answer decides the entries (never a role name).
describe("Daily progress navigation", () => {
  const access = (body: { self: boolean; employee_id: number | null; team: boolean }) =>
    http.get("*/api/v1/performance/daily/access/", () => HttpResponse.json(body));
  const labelsOf = async () => {
    const nav = await screen.findByRole("navigation", { name: "Main" });
    return within(nav).getAllByRole("link").map((link) => link.textContent);
  };

  it("gives an ordinary employee only their own page", async () => {
    server.use(signedInAs("Relationship Manager"), access({ self: true, employee_id: 5, team: false }));
    renderApp("/");
    await screen.findByRole("link", { name: "Daily progress" });
    const labels = await labelsOf();
    expect(labels).toContain("Daily progress");
    expect(labels).not.toContain("Team daily progress");
  });

  it("gives HR their own page and the team page", async () => {
    server.use(signedInAs("HR"), access({ self: true, employee_id: 2, team: true }));
    renderApp("/");
    await screen.findByRole("link", { name: "Team daily progress" });
    const labels = await labelsOf();
    expect(labels).toContain("Daily progress");
    expect(labels).toContain("Team daily progress");
  });

  it("gives a Boss or Admin without an employee record the team page only", async () => {
    server.use(signedInAsRoles("Admin", "Boss"), access({ self: false, employee_id: null, team: true }));
    // 25 Dec 2026: "Team daily progress" is a Team tab; the own-day "Daily progress" entry is not offered (it would be under Settings)
    const team = renderApp("/team");
    const teamTabs = await screen.findByRole("navigation", { name: "Team tabs" });
    await within(teamTabs).findByRole("link", { name: "Team daily progress" });
    team.unmount();
    renderApp("/settings");
    const settingsTabs = await screen.findByRole("navigation", { name: "Settings tabs" });
    await within(settingsTabs).findAllByRole("link");
    expect(within(settingsTabs).queryByRole("link", { name: "Daily progress" })).toBeNull();
  });

  it("adds nothing when the server says there is nothing to open, or fails", async () => {
    server.use(signedInAs("Operations Manager"), http.get("*/api/v1/performance/daily/access/", () => HttpResponse.json({ code: "error", message: "x", fields: {} }, { status: 500 })));
    renderApp("/");
    const labels = await labelsOf();
    expect(labels).not.toContain("Daily progress");
    expect(labels).not.toContain("Team daily progress");
  });
});
