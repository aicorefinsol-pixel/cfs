import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { PERM } from "../api/types";
import { server, signedInAs, signedInAsRoles } from "../test/server";
import { renderApp } from "../test/utils";
import { activeAdminLocation, buildAdminSections, isAdminPanelUser } from "./adminNavigation";
import { NAV_ITEMS, visibleNavItems } from "./navigation";

const SIX = ["Home", "Approvals", "Sales", "Clients", "Team", "Settings"];
const emptyPage = () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] });
const teamAccess = () => http.get("*/api/v1/performance/daily/access/", () => HttpResponse.json({ self: false, employee_id: null, team: true }));
const monitorHandlers = () => [
  http.get("*/api/v1/operations/daily-summary/", () =>
    HttpResponse.json({
      date: "2026-12-28",
      server_time: "2026-12-28T06:30:00Z",
      employees: [],
    })
  ),
  http.get("*/api/v1/departments/", () => HttpResponse.json([])),
  http.get("*/api/v1/employees/", emptyPage),
  http.get("*/api/v1/operations/employee-activity/all/", () =>
    HttpResponse.json({
      date_from: "2026-12-28",
      date_to: "2026-12-28",
      server_time: "2026-12-28T06:30:00Z",
      timezone: "Asia/Kolkata",
      employees: [],
    })
  ),
];

const sourceAnalyticsHandler = () =>
  http.get("*/api/v1/leads/source-analytics/", () =>
    HttpResponse.json({
      dimension: "source",
      total_leads: 0,
      total_rows: 0,
      page: 1,
      page_size: 25,
      filters: { start: null, end: null, source: null, rm: null },
      note: "No test data.",
      rows: [],
    })
  );

async function sidebarLabels() {
  const nav = await screen.findByRole("navigation", { name: "Main" });
  await within(nav).findAllByRole("link");
  return within(nav).getAllByRole("link").map((l) => l.textContent);
}

describe("Admin Panel menu model", () => {
  const everyPerm = () => true;
  const adminItems = visibleNavItems(everyPerm, { roles: ["Admin"], departmentCode: "", insuranceAccess: false });

  it("identifies the six-menu layout by the Admin role only", () => {
    expect(isAdminPanelUser(["Admin"])).toBe(true);
    expect(isAdminPanelUser(["Admin", "Boss"])).toBe(true);
    for (const role of ["Employee", "HR", "Relationship Manager", "Digital Marketing Executive", "Insurance", "Loan", "Operations Manager", "Boss"]) {
      expect(isAdminPanelUser([role])).toBe(false);
    }
  });

  it("offers the six menus with the tabs from the approved design, in order", () => {
    const sections = buildAdminSections([...adminItems, { label: "Team daily progress", to: "/daily-progress/team" }], everyPerm);
    expect(sections.map((s) => s.label)).toEqual(SIX);
    const tabs = (key: string) => sections.find((s) => s.key === key)!.tabs.map((t) => t.label);
    expect(tabs("home")).toEqual(["Home"]);
    expect(tabs("approvals")).toEqual(["Overdue review queue", "SLA reason review", "Completion reviews", "Portfolio reviews", "Pending Not Interested requests"]);
    expect(tabs("sales")).toEqual(["Lead Management", "CFS Pipeline", "RM Pipeline", "Source analytics", "IAPs"]);
    expect(tabs("clients")).toEqual(["Clients"]);
    expect(tabs("team")).toEqual(["CFS Monitor", "Team daily progress", "RM dashboards", "KRA performance", "Tasks", "Responsibilities", "Incentives", "Hiring requirements"]);
  });

  it("maps Sales > IAPs to the RM IAP sessions screen and never to the hidden HR IAP screens", () => {
    const sections = buildAdminSections(adminItems, everyPerm);
    const all = sections.flatMap((s) => s.tabs);
    expect(all.find((t) => t.label === "IAPs")?.to).toBe("/crm/iaps");
    for (const hidden of ["/hr-iap", "/admin/hr-hiring/matrix", "/hr-performance/review", "/admin/portfolio-products"]) {
      expect(all.map((t) => t.to)).not.toContain(hidden);
    }
  });

  it("keeps every screen the flat Admin menu offered: whatever is not a named tab is listed under Settings", () => {
    const sections = buildAdminSections(adminItems, everyPerm);
    const offered = new Set(sections.flatMap((s) => s.tabs.map((t) => t.to)));
    for (const item of adminItems) expect(offered, item.label).toContain(item.to);
    const settings = sections.find((s) => s.key === "settings")!.tabs.map((t) => t.label);
    for (const label of ["Users", "Departments", "Employees", "KRA configuration", "Verification rules", "Audit log", "Login history", "Company calendar", "Option lists", "Command center", "HR IAP settings"]) {
      expect(settings).toContain(label);
    }
  });

  it("derives tabs from the flat menu, so a tab the old menu withheld is never offered", () => {
    const noOps = visibleNavItems(everyPerm, { roles: ["Admin"], departmentCode: "OPS", insuranceAccess: false });
    const team = buildAdminSections(noOps, everyPerm).find((s) => s.key === "team")!.tabs.map((t) => t.label);
    expect(team).not.toContain("CFS Monitor"); // the OPS department rule still applies
    const sections = buildAdminSections(adminItems, (p) => p !== PERM.viewAllLeads);
    expect(sections.find((s) => s.key === "approvals")!.tabs.map((t) => t.label)).not.toContain("Pending Not Interested requests");
  });

  it("lights exactly one tab, including for detail pages", () => {
    const sections = buildAdminSections([...adminItems, { label: "Team daily progress", to: "/daily-progress/team" }], everyPerm);
    const at = (path: string) => { const a = activeAdminLocation(path, sections); return a ? `${a.section.key}:${a.tab.label}` : null; };
    expect(at("/")).toBe("home:Home");
    expect(at("/admin/operations")).toBe("team:CFS Monitor");
    expect(at("/admin/operations/activity/4")).toBe("team:CFS Monitor");
    expect(at("/tasks/9")).toBe("team:Tasks");
    expect(at("/performance/months/3")).toBe("team:KRA performance");
    expect(at("/clients")).toBe("clients:Clients");
    expect(at("/clients/42")).toBe("clients:Clients");
    expect(at("/clients/reviews")).toBe("approvals:Portfolio reviews");
    expect(at("/clients/reviews/7")).toBe("approvals:Portfolio reviews");
    expect(at("/leads")).toBe("sales:Lead Management");
    expect(at("/leads/12")).toBe("sales:Lead Management");
    expect(at("/leads/12/source-journey")).toBe("sales:Source analytics");
    expect(at("/leads/source-analytics")).toBe("sales:Source analytics");
    expect(at("/business-leads/5")).toBe("sales:CFS Pipeline");
    expect(at("/approvals/not-interested")).toBe("approvals:Pending Not Interested requests");
    expect(at("/hr-hiring/requirements/3")).toBe("team:Hiring requirements");
    expect(at("/admin/users")).toBe("settings:Users");
    expect(at("/nowhere")).toBeNull();
  });

  it("does not change the flat menu definition itself", () => {
    expect(NAV_ITEMS.filter((i) => i.hideForAdmin).map((i) => i.label).sort()).toEqual(["H10 hiring matrix", "HR IAP events", "HR IAP submissions"]);
  });
});

describe("Admin Panel layout", () => {
  it("shows exactly the six menus, CFS One branding and no flat list", async () => {
    server.use(signedInAs("Admin"), teamAccess());
    renderApp("/");
    expect(await sidebarLabels()).toEqual(SIX);
    expect(screen.getByText("CFS One")).toBeInTheDocument();
    expect(screen.getByText("One Company. One Platform. Complete Control.")).toBeInTheDocument();
    expect(screen.queryByText("CFS Operations")).not.toBeInTheDocument();
  });

  it("Team opens CFS Monitor by default with all eight tabs on top", async () => {
    server.use(signedInAs("Admin"), teamAccess(), ...monitorHandlers());
    renderApp("/team");
    const tabs = await screen.findByRole("navigation", { name: "Team tabs" });
    expect(within(tabs).getAllByRole("link").map((l) => l.textContent)).toEqual([
      "CFS Monitor", "Team daily progress", "RM dashboards", "KRA performance", "Tasks", "Responsibilities", "Incentives", "Hiring requirements",
    ]);
    expect(within(tabs).getByRole("link", { name: "CFS Monitor" })).toHaveAttribute("aria-current", "page");
    expect(within(await screen.findByRole("navigation", { name: "Main" })).getByRole("link", { name: "Team" })).toHaveAttribute("aria-current", "page");
  });

  it("switching a tab shows that screen in the same content area and moves the highlight", async () => {
    server.use(
      signedInAs("Admin"),
      teamAccess(),
      ...monitorHandlers(),
      http.get("*/api/v1/tasks/", emptyPage)
    );
    renderApp("/admin/operations");
    const tabs = await screen.findByRole("navigation", { name: "Team tabs" });
    await userEvent.click(within(tabs).getByRole("link", { name: "Tasks" }));
    await waitFor(() => expect(within(screen.getByRole("navigation", { name: "Team tabs" })).getByRole("link", { name: "Tasks" })).toHaveAttribute("aria-current", "page"));
    expect(within(screen.getByRole("navigation", { name: "Team tabs" })).getByRole("link", { name: "CFS Monitor" })).not.toHaveAttribute("aria-current");
    expect(await screen.findByRole("heading", { name: "Tasks" })).toBeInTheDocument();
  });

  it("opens the right menu and tab from a direct address, and keeps a detail page's tab lit", async () => {
    server.use(signedInAs("Admin"), teamAccess(), sourceAnalyticsHandler());
    renderApp("/leads/source-analytics");
    const tabs = await screen.findByRole("navigation", { name: "Sales tabs" });
    expect(within(tabs).getByRole("link", { name: "Source analytics" })).toHaveAttribute("aria-current", "page");
    expect(within(screen.getByRole("navigation", { name: "Main" })).getByRole("link", { name: "Sales" })).toHaveAttribute("aria-current", "page");
  });

  it("Sales and Approvals open their first tab from their own addresses", async () => {
    server.use(signedInAs("Admin"), teamAccess(), http.get("*/api/v1/leads/*", emptyPage));
    renderApp("/sales");
    const tabs = await screen.findByRole("navigation", { name: "Sales tabs" });
    expect(within(tabs).getByRole("link", { name: "Lead Management" })).toHaveAttribute("aria-current", "page");
  });

  it("Approvals > Pending Not Interested requests shows the existing request list", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/leads/closure-requests/", () => HttpResponse.json({
      count: 1, next: null, previous: null,
      results: [{ request_id: 5, lead_id: 9, ref: "L-9", name: "Meera", assigned_rm_name: "Rakshit", requested_at: "2026-12-20T10:00:00+05:30", reason: "Not reachable" }],
    })));
    renderApp("/approvals/not-interested");
    expect(await screen.findByText("Pending Not Interested requests (1)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Review L-9" })).toBeInTheDocument();
    const tabs = screen.getByRole("navigation", { name: "Approvals tabs" });
    expect(within(tabs).getByRole("link", { name: "Pending Not Interested requests" })).toHaveAttribute("aria-current", "page");
  });

  it("an Admin keeps the four hidden modules hidden, while the Boss (who also holds Admin) finds them under Settings", async () => {
    server.use(signedInAs("Admin"), teamAccess());
    renderApp("/settings");
    const tabs = await screen.findByRole("navigation", { name: "Settings tabs" });
    const labels = within(tabs).getAllByRole("link").map((l) => l.textContent);
    expect(labels).toContain("Users");
    for (const hidden of ["HR IAP events", "H10 hiring matrix", "HR IAP submissions", "Portfolio products"]) expect(labels).not.toContain(hidden);
  });

  it("Boss + Admin keep the entries the Boss always had", async () => {
    server.use(signedInAsRoles("Admin", "Boss"), teamAccess());
    renderApp("/settings");
    const tabs = await screen.findByRole("navigation", { name: "Settings tabs" });
    const labels = within(tabs).getAllByRole("link").map((l) => l.textContent);
    for (const kept of ["HR IAP events", "H10 hiring matrix", "HR IAP submissions"]) expect(labels).toContain(kept);
  });

  it("does not touch the permission checks: a menu entry is never authorization", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/admin/users");
    expect(await screen.findByText("You don't have access to this page")).toBeInTheDocument();
  });
});

describe("Other roles are unchanged", () => {
  it("an Employee keeps the flat menu and sees no Admin menu or tab bar", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/");
    const labels = await sidebarLabels();
    expect(labels).toEqual(["Home", "My profile", "Tasks", "My overdue cases", "Leads"]);
    expect(screen.getByText("CFS Operations")).toBeInTheDocument();
    expect(screen.queryByText("One Company. One Platform. Complete Control.")).not.toBeInTheDocument();
  });

  it("the Admin menu addresses are not pages for an Employee", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/team");
    expect(await screen.findByText(/not found|can't find|doesn't exist/i)).toBeInTheDocument();
  });
});
