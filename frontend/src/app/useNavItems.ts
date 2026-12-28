import { useDailyAccess } from "../features/dailyProgress/api";
import { useRequestAccess } from "../features/leave/requestApi";
import { usePortfolioAccess } from "../features/portfolio/changesQueries";
import { useProductAccess } from "../features/portfolio/queries";
import { useRedemptionAccess } from "../features/redemptions/queries";
import { useAuth } from "./AuthProvider";
import { hidesAdminOnlyTabs, visibleNavItems, type NavItem } from "./navigation";

/**
 * The signed-in user's navigation entries, exactly as the flat menu has always listed them (permission, role,
 * department and server-access rules all applied). The Admin six-menu layout reads from this same list, so a tab is
 * offered only when the old menu would have offered the same screen.
 */
export function useNavItems(): NavItem[] {
  const { hasPerm, user } = useAuth();
  // Redemptions (Package 7): shown only when the server says this person can raise or handle them
  // (a 404 means the module is off, so there is no entry).
  const redemptions = useRedemptionAccess();
  // Leave requests (phase 4): the server's access answer decides, never a role name (404 = module off).
  const leaveRequests = useRequestAccess();
  // Portfolio Product Master (Nov 2026): the server's access answer decides, never /me's permission
  // list - a Boss inherits the Admin permissions but the server answers can_manage = false (404 =
  // the baseline flag is off).
  // Only an Admin or a Boss can ever be told yes or no here, so nobody else makes the request
  // (KYC verifiers, RMs and ordinary employees send no Portfolio request at all). The role is a
  // query optimisation only: the server's answer is the whole decision, and a Boss gets "no".
  const roles = user?.roles ?? [];
  const productAccess = useProductAccess(roles.includes("Admin") || roles.includes("Boss"));
  // Portfolio Package 3: the access answer decides every new entry (404 = feature off: nothing is added).
  const portfolioChanges = usePortfolioAccess();
  const items = visibleNavItems(hasPerm, {
    roles,
    insuranceAccess: user?.insurance_access === true,
    departmentCode: user?.department?.code,
  });
  // Daily KRA progress: the server's access answer decides (own day: anyone with an employee record;
  // team: HR / Admin / Boss readers). A failed answer adds nothing.
  const dailyAccess = useDailyAccess().data;
  if (dailyAccess?.self) items.push({ label: "Daily progress", to: "/daily-progress" });
  if (dailyAccess?.team) items.push({ label: "Team daily progress", to: "/daily-progress/team" });
  const lr = leaveRequests.data;
  if (lr?.can_submit) items.push({ label: "My leave", to: "/leave/my-leave" });
  if (lr && (lr.can_review || lr.can_view_all || lr.can_view_escalations || lr.can_configure_reminders || lr.can_revoke)) {
    items.push({ label: "Leave review", to: "/leave/review" });
  }
  // Dec 2026: hidden from the Admin menu only (the page, its route and its APIs stay; see HIDE_ADMIN_ONLY_TABS).
  if (productAccess.data?.can_manage === true && !hidesAdminOnlyTabs(roles)) {
    items.push({ label: "Portfolio products", to: "/admin/portfolio-products" });
  }
  const pc = portfolioChanges.data;
  if (pc?.enabled && (pc.can_execute || pc.can_independent_review)) {
    items.push({ label: "Portfolio changes", to: "/portfolio-changes" });
    items.push({ label: "Independent reviews", to: "/portfolio-independent-reviews" });
  }
  if (pc?.enabled && pc.can_handle_escalations) items.push({ label: "Portfolio escalations", to: "/portfolio-escalations" });
  if (pc?.enabled && pc.can_decide_cancellations) items.push({ label: "Cancellation requests", to: "/portfolio-cancellations" });
  if (redemptions.data && (redemptions.data.can_view)) {
    items.push({ label: "Redemptions", to: "/redemptions" });
    items.push({ label: "Portfolio updates", to: "/portfolio-updates" });
  }
  return items;
}
