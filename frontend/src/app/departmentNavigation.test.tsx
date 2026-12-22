import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { PERM } from "../api/types";
import { makeMe, server } from "../test/server";
import { renderApp } from "../test/utils";
import { HIDE_ADMIN_ONLY_TABS, NAV_ITEMS, hidesAdminOnlyTabs, visibleNavItems } from "./navigation";

// Dec 2026: the menu changes department by department. The pages, routes and permissions stay.
const everyPerm = (perm: string) => (Object.values(PERM) as string[]).includes(perm);
const labelsFor = (departmentCode: string | undefined, roles: string[] = ["Employee"], insuranceAccess = false) =>
  visibleNavItems(everyPerm, { roles, departmentCode, insuranceAccess }).map((item) => item.label);

const OPERATIONS_REMOVED = ["Overdue review queue", "Schedules", "Employees", "CFS Monitor", "Completion reviews", "Transaction verification"];
const HR_REMOVED = ["KRA configuration", "IAP verification", "My IAP submissions"];
const HR_ROLES = ["HR"];

/** The labels of `department` must equal the department-less menu with exactly `removed` taken out and `renamed` applied. */
function expectOnlyThese(department: string, roles: string[], removed: string[], renamed: Record<string, string> = {}, insuranceAccess = false) {
  const base = labelsFor(undefined, roles, insuranceAccess);
  const got = labelsFor(department, roles, insuranceAccess);
  const expected = base.filter((l) => !removed.includes(l)).map((l) => renamed[l] ?? l);
  expect(got).toEqual(expected);
  for (const label of removed) expect(base).toContain(label); // the entry exists elsewhere, so the removal is real
}

describe("Department-specific navigation (Dec 2026)", () => {
  it("Operations loses exactly six entries; its lead entry is named Leads", () => {
    expectOnlyThese("OPS", ["Employee"], OPERATIONS_REMOVED);
  });

  it("Insurance loses only Transaction verification; its lead entry is named Leads", () => {
    expectOnlyThese("INS", ["Insurance"], ["Transaction verification"], {}, true);
    expect(labelsFor("INS", ["Insurance"], true)).toEqual(expect.arrayContaining(["Insurance Work", "Insurance Clients", "Insurance Renewals", "Tasks", "Responsibilities"]));
  });

  it("Loan loses only Transaction verification (by department as well as by role); its lead entry is named Leads", () => {
    // "Loan clients" is department-scoped to LOAN (an existing entry), so it is compared apart.
    const base = labelsFor(undefined).filter((l) => l !== "Transaction verification");
    const loan = labelsFor("LOAN");
    expect(loan.filter((l) => l !== "Loan clients")).toEqual(base);
    expect(loan).toContain("Loan clients");
    expect(labelsFor("LOAN", ["Loan"])).not.toContain("Transaction verification");
    expect(labelsFor("LOAN", ["Loan"])).toContain("Loan clients");
  });

  it("RM only renames Review schedule to Review Portfolio Summary", () => {
    expectOnlyThese("RM", ["Relationship Manager", "Employee"], [], { "Review schedule": "Review Portfolio Summary" });
    const rm = labelsFor("RM", ["Relationship Manager", "Employee"]);
    expect(rm).toContain("Transaction verification"); // not an RM change
    expect(rm).not.toContain("Review schedule");
  });

  it("HR loses exactly Configuration, IAP verification and My IAP submissions,; its lead entry is named Leads", () => {
    expectOnlyThese("HR", HR_ROLES, HR_REMOVED);
    expect(labelsFor("HR", HR_ROLES)).toEqual(expect.arrayContaining(["IAP Management", "Hiring Workspace", "SLA reason review", "Company calendar"]));
  });

  it("the HR 'Configuration' entry is KRA configuration: the only menu entry with that word, and it is the one hidden", () => {
    expect(NAV_ITEMS.filter((item) => /configuration/i.test(item.label)).map((item) => item.label)).toEqual(["KRA configuration"]);
    expect(labelsFor(undefined, HR_ROLES)).toContain("KRA configuration");
    expect(labelsFor("HR", HR_ROLES)).not.toContain("KRA configuration");
    // the HR-department entries that stay: calendar, hiring, IAP management, reason review, KRA performance, audit log
    expect(labelsFor("HR", HR_ROLES)).toEqual(expect.arrayContaining(["KRA performance", "Audit log", "Company calendar", "Hiring Workspace", "IAP Management", "SLA reason review"]));
  });

  it("DM and any other department keep the full, unchanged menu", () => {
    const base = labelsFor(undefined);
    for (const department of ["DM", "SALES", "MIS", ""]) expect(labelsFor(department)).toEqual(base);
  });

  describe("Admin: the final rule is department-based, there is no global Admin exemption", () => {
    const ADMIN = ["Admin"];
    const full = () => labelsFor(undefined, ADMIN);
    // entries each department hides (only those an Admin is offered at all are compared)
    const without = (removed: string[]) => full().filter((label) => !removed.includes(label));
    const VERIFICATION = ["Transaction verification"];

    it("a Super Admin with no department sees the full menu, every restricted entry included", () => {
      for (const label of [...OPERATIONS_REMOVED, "KRA configuration", "IAP verification"]) expect(full()).toContain(label);
    });

    it("an Admin assigned to OPS follows the Operations restrictions", () => {
      const labels = labelsFor("OPS", ADMIN);
      for (const label of OPERATIONS_REMOVED) expect(labels).not.toContain(label);
      expect(labels).toEqual(without(OPERATIONS_REMOVED));
    });

    it("an Admin assigned to HR follows the HR restrictions", () => {
      const labels = labelsFor("HR", ADMIN);
      for (const label of ["KRA configuration", "IAP verification", "My IAP submissions"]) expect(labels).not.toContain(label);
      expect(labels).toEqual(without(HR_REMOVED));
      expect(labels).toContain("Schedules"); // only HR's own list applies, not Operations'
    });

    it("an Admin assigned to INS follows the Insurance restrictions", () => {
      const labels = labelsFor("INS", ADMIN);
      expect(labels).not.toContain("Transaction verification");
      expect(labels).toEqual(without(VERIFICATION));
      expect(labels).toContain("Schedules");
    });

    it("an Admin assigned to LOAN follows the Loan restrictions", () => {
      const labels = labelsFor("LOAN", ADMIN);
      expect(labels).not.toContain("Transaction verification");
      // the Loan department's own entry (existing behaviour) is added; nothing else differs from INS
      expect(labels.filter((label) => label !== "Loan clients")).toEqual(without(VERIFICATION));
      expect(labels).toContain("Loan clients");
      expect(labels).toContain("KRA configuration");
    });

    it("an Admin in a department with no restrictions (RM, DM) keeps every entry (RM only renames one)", () => {
      expect(labelsFor("DM", ADMIN)).toEqual(full());
      expect(labelsFor("RM", ADMIN).map((l) => (l === "Review Portfolio Summary" ? "Review schedule" : l))).toEqual(full());
    });
  });

  it("no department's menu has a duplicate entry", () => {
    for (const department of ["OPS", "INS", "LOAN", "RM", "HR", "DM"]) {
      const labels = labelsFor(department, department === "HR" ? HR_ROLES : ["Employee"]);
      expect(new Set(labels).size).toBe(labels.length);
    }
  });

  it("employee accounts see the page as Leads, Admin keeps CFS Pipeline (19 Dec 2026)", () => {
    const adminLabels = visibleNavItems((perm: string) => everyPerm(perm) && perm !== PERM.workOwnLeads, { roles: ["Admin"], departmentCode: "", insuranceAccess: false }).map((item) => item.label);
    expect(adminLabels).toContain("CFS Pipeline");
    const noRmLeads = (perm: string) => everyPerm(perm) && perm !== PERM.workOwnLeads;
    for (const department of ["OPS", "LOAN", "INS", "HR"]) {
      const labels = visibleNavItems(noRmLeads, { roles: department === "HR" ? HR_ROLES : ["Employee"], departmentCode: department, insuranceAccess: department === "INS" })
        .map((item) => item.label);
      expect(labels).toContain("Leads");
      expect(labels).not.toContain("CFS Pipeline");
    }
  });
});

// Dec 2026: four tabs are hidden from the Admin menu. Hide only: the entries stay in NAV_ITEMS, the Boss keeps them, and
// flipping HIDE_ADMIN_ONLY_TABS shows them to Admin again.
describe("Four tabs hidden from the Admin menu", () => {
  const HIDDEN = ["H10 hiring matrix", "HR IAP events", "HR IAP submissions"];
  const ADMIN = ["Admin"];

  it("the switch is on, and the entries still exist in the navigation table (nothing is deleted)", () => {
    expect(HIDE_ADMIN_ONLY_TABS).toBe(true);
    const flagged = NAV_ITEMS.filter((item) => item.hideForAdmin).map((item) => item.label);
    expect([...flagged].sort()).toEqual([...HIDDEN].sort());
    for (const label of HIDDEN) expect(NAV_ITEMS.map((item) => item.label)).toContain(label);
  });

  it("an Admin is not offered them, in any department, and keeps the neighbouring entries", () => {
    for (const department of [undefined, "OPS", "HR", "INS", "LOAN", "DM"]) {
      const labels = labelsFor(department, ADMIN);
      for (const label of HIDDEN) expect(labels).not.toContain(label);
      for (const kept of ["HR IAP settings", "Hiring requirements", "SLA reason review", "Audit log"]) expect(labels).toContain(kept);
    }
  });

  it("the Boss, who also holds the Admin role, keeps all three", () => {
    const labels = labelsFor(undefined, ["Admin", "Boss"]);
    for (const label of HIDDEN) expect(labels).toContain(label);
    expect(hidesAdminOnlyTabs(["Admin", "Boss"])).toBe(false);
    expect(hidesAdminOnlyTabs(["Admin"])).toBe(true);
  });

  it("other roles are unaffected: the roles that never saw these entries still do not, and nothing else moves", () => {
    for (const roles of [["HR"], ["Employee"], ["Relationship Manager", "Employee"]]) {
      const labels = labelsFor(undefined, roles);
      for (const label of HIDDEN) expect(labels.includes(label)).toBe(NAV_ITEMS.find((i) => i.label === label)?.anyRoles?.some((r) => roles.includes(r)) ?? false);
    }
  });
});

describe("Department-specific navigation, signed in through the app", () => {
  const meIn = (code: string, overrides = {}) => http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee", {
    department: { id: 1, code, name: code }, ...overrides,
  })));
  const menu = async () => within(await screen.findByRole("navigation", { name: "Main" })).getAllByRole("link").map((l) => l.textContent);

  it("an Operations member with department verification rights no longer sees Transaction verification, yet the page still opens", async () => {
    server.use(meIn("OPS", { department_capabilities: ["department.verify_transactions", "department.verify_kyc"], transaction_verify_buckets: ["LUMPSUM", "NONE", "SIP"] }),
      http.get("*/api/v1/crm/transactions/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })));
    const first = renderApp("/");
    expect(await menu()).toEqual(["Home", "My profile", "Tasks", "My overdue cases", "Clients", "Leads"]);
    first.unmount();
    renderApp("/crm/transactions");
    expect(await screen.findByRole("heading", { level: 1, name: /Business transactions/i })).toBeInTheDocument();
  });
});
