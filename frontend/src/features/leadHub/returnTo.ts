/** Where "Back" goes from a lead page. A lead opened from the RM Workspace remembers the exact workspace URL (tab, Business sub-tab,
 * product, status, stage) in router location state, so Back restores it. Only in-app list pages are accepted, and each kind of lead page
 * accepts only its own two: anything else (another site, a protocol-relative URL, another module, a lead's own page) is ignored and the
 * page's default list is used, so a crafted link or state can never redirect the user away. */
import { useLocation } from "react-router-dom";

import { useOptionalAuth } from "../../app/AuthProvider";

/** "business" = Business leads pages (return to /business-leads); "dm" = DM Assigned lead page (return to /my-leads). */
export type LeadKind = "business" | "dm";
const KINDS: Record<LeadKind, { fallback: string; fallbackLabel: string; allowed: string[] }> = {
  business: { fallback: "/business-leads", fallbackLabel: "← CFS Pipeline", allowed: ["/rm-workspace", "/business-leads"] },
  dm: { fallback: "/my-leads", fallbackLabel: "← My leads", allowed: ["/rm-workspace", "/my-leads"] },
};
export const DEFAULT_RETURN = KINDS.business.fallback;

/** Returns the path when it is a safe in-app return target for this kind of page, otherwise null. */
export function safeReturnTo(value: unknown, kind: LeadKind = "business"): string | null {
  if (typeof value !== "string" || value.length > 2000) return null;
  if (!value.startsWith("/") || value.startsWith("//") || /[\\\s]/.test(value) || value.includes("://")) return null;
  const path = value.split(/[?#]/, 1)[0];
  return KINDS[kind].allowed.some((a) => path === a || path === `${a}/`) ? value : null;
}

export interface ReturnTarget {
  /** Where Back goes. */
  to: string;
  /** The button text. */
  label: string;
  /** Router state to put on every link that stays inside the lead (detail <-> work, journey links, child requests). */
  state: { returnTo: string } | undefined;
}

export function useReturnTarget(kind: LeadKind = "business"): ReturnTarget {
  const returnTo = safeReturnTo((useLocation().state as { returnTo?: unknown } | null)?.returnTo, kind);
  const user = useOptionalAuth()?.user;
  // 21 Dec 2026: employee accounts call this list "Leads"; only Admin accounts keep "CFS Pipeline" (label only).
  const k = kind === "business" && !user?.roles?.includes("Admin") ? { ...KINDS[kind], fallbackLabel: "← Leads" } : KINDS[kind];
  if (!returnTo) return { to: k.fallback, label: k.fallbackLabel, state: undefined };
  return { to: returnTo, label: returnTo.startsWith("/rm-workspace") ? "← RM Workspace" : k.fallbackLabel, state: { returnTo } };
}

/** The state to give a link that leaves the RM Workspace for a lead: the workspace as it is right now. */
export const returnStateFrom = (loc: { pathname: string; search: string }) => ({ returnTo: `${loc.pathname}${loc.search}` });
