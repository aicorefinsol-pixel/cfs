import { PERM } from "../api/types";
import type { NavItem } from "./navigation";

/**
 * Admin Panel (25 Dec 2026): six menus, with the existing screens as tabs inside them.
 *
 * This file is navigation only. Every tab points at the route that already exists (so its URL is stable, a refresh and
 * Back/Forward keep working, and detail pages such as /tasks/9 keep highlighting their tab), and a tab is offered only
 * when the flat menu would have offered the same screen to the same person (permission, role, department and
 * server-access rules all come from `visibleNavItems` / `useNavItems`). Hiding a tab is never authorization: the route
 * guards and the server still decide.
 */

export type AdminSectionKey = "home" | "approvals" | "sales" | "clients" | "team" | "settings";

interface TabDef {
  label: string;
  /** Menu entries (their `to`) this tab shows. The first one the person is offered is used (an RM-style entry can replace another). */
  paths: string[];
  /** For a tab that has no entry in the flat menu: offered when the person holds this permission. */
  perm?: string;
  /** Extra URL shapes that belong to this tab (detail pages whose path is not under the tab's path). */
  match?: RegExp[];
}

interface SectionDef { key: Exclude<AdminSectionKey, "settings">; label: string; tabs: TabDef[] }

export const NOT_INTERESTED_PATH = "/approvals/not-interested";

const SECTIONS: SectionDef[] = [
  { key: "home", label: "Home", tabs: [{ label: "Home", paths: ["/"] }] },
  {
    key: "approvals", label: "Approvals", tabs: [
      { label: "Overdue review queue", paths: ["/overdue-cases/review"] },
      { label: "SLA reason review", paths: ["/reason-review"] },
      { label: "Completion reviews", paths: ["/completion-reviews"] },
      { label: "Portfolio reviews", paths: ["/clients/reviews"] },
      { label: "Pending Not Interested requests", paths: [NOT_INTERESTED_PATH], perm: PERM.viewAllLeads },
    ],
  },
  {
    key: "sales", label: "Sales", tabs: [
      { label: "Lead Management", paths: ["/leads"] },
      { label: "CFS Pipeline", paths: ["/business-leads", "/rm-workspace"] },
      { label: "RM Pipeline", paths: ["/crm/pipeline", "/crm/rm-pipeline"] },
      { label: "Source analytics", paths: ["/leads/source-analytics"], match: [/^\/leads\/\d+\/source-journey/] },
      // The RM-facing IAP sessions screen (/crm/iaps). The hidden HR IAP events / HR IAP submissions screens are not here.
      { label: "IAPs", paths: ["/crm/iaps"] },
    ],
  },
  { key: "clients", label: "Clients", tabs: [{ label: "Clients", paths: ["/clients"] }] },
  {
    key: "team", label: "Team", tabs: [
      { label: "CFS Monitor", paths: ["/admin/operations"] },
      { label: "Team daily progress", paths: ["/daily-progress/team"] },
      { label: "RM dashboards", paths: ["/crm/rm-dashboards"] },
      { label: "KRA performance", paths: ["/performance/months"] },
      { label: "Tasks", paths: ["/tasks"] },
      { label: "Responsibilities", paths: ["/responsibilities"] },
      { label: "Incentives", paths: ["/incentives"] },
      { label: "Hiring requirements", paths: ["/hr-hiring"] },
    ],
  },
];

export interface AdminTab { label: string; to: string; prefixes: string[]; match: RegExp[] }
export interface AdminSection { key: AdminSectionKey; label: string; to: string; tabs: AdminTab[] }

/** The six-menu layout is for an Admin (a Boss also holds the Admin role). Everyone else keeps the flat menu unchanged. */
export function isAdminPanelUser(roles: readonly string[]): boolean {
  return roles.includes("Admin");
}

const claimed = new Set(SECTIONS.flatMap((s) => s.tabs.flatMap((t) => t.paths)));

/**
 * The menus and tabs this person is offered. `items` is the flat menu they would have had (see useNavItems).
 * Screens the flat Admin menu offered that are not one of the five named menus' tabs (Users, Departments, Employees,
 * KRA configuration, leave setup, Audit log, Option lists, Command center, ...) are listed under Settings, in their
 * original order, so no existing screen loses its entry.
 */
export function buildAdminSections(items: readonly NavItem[], hasPerm: (perm: string) => boolean): AdminSection[] {
  const byPath = new Map<string, NavItem>();
  for (const item of items) if (!byPath.has(item.to)) byPath.set(item.to, item);

  const sections: AdminSection[] = [];
  for (const def of SECTIONS) {
    const tabs: AdminTab[] = [];
    for (const tab of def.tabs) {
      let item: NavItem | undefined;
      let to: string | undefined;
      if (tab.perm) {
        if (hasPerm(tab.perm)) to = tab.paths[0];
      } else {
        const found = tab.paths.map((p) => byPath.get(p)).find((x) => x !== undefined);
        item = found;
        to = found?.to;
      }
      if (!to) continue;
      tabs.push({ label: tab.label, to, prefixes: [to, ...(item?.activeFor ?? [])], match: tab.match ?? [] });
    }
    if (tabs.length > 0) sections.push({ key: def.key, label: def.label, to: tabs[0].to, tabs });
  }

  const settings: AdminTab[] = [];
  for (const item of items) {
    if (claimed.has(item.to) || settings.some((t) => t.to === item.to)) continue;
    settings.push({ label: item.label, to: item.to, prefixes: [item.to, ...(item.activeFor ?? [])], match: [] });
  }
  if (settings.length > 0) sections.push({ key: "settings", label: "Settings", to: settings[0].to, tabs: settings });
  return sections;
}

const trimSlash = (path: string) => (path.length > 1 ? path.replace(/\/+$/, "") : path);

/** The one most specific tab for a URL (a detail page such as /tasks/9 keeps its tab lit), or null. */
export function activeAdminLocation(pathname: string, sections: readonly AdminSection[]): { section: AdminSection; tab: AdminTab } | null {
  const path = trimSlash(pathname);
  let best: { section: AdminSection; tab: AdminTab } | null = null;
  let bestScore = -1;
  for (const section of sections) {
    for (const tab of section.tabs) {
      let score = tab.match.some((re) => re.test(path)) ? 10_000 : -1;
      for (const prefix of tab.prefixes) {
        // "/" lights only the home page itself, never a deeper path
        const hit = prefix === "/" ? path === "/" : path === prefix || path.startsWith(`${prefix}/`);
        // a detail page reached from the tab (activeFor) outranks a plain prefix of a shorter tab
        if (hit) score = Math.max(score, prefix === tab.to ? prefix.length : 5_000 + prefix.length);
      }
      if (score > bestScore) { best = { section, tab }; bestScore = score; }
    }
  }
  return best;
}
