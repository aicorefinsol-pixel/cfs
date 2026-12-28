import { Navigate } from "react-router-dom";

import { NotFoundPage } from "../pages/NotFoundPage";
import { buildAdminSections, isAdminPanelUser, type AdminSectionKey } from "./adminNavigation";
import { useAuth } from "./AuthProvider";
import { useNavItems } from "./useNavItems";

/**
 * /approvals, /sales, /team and /settings: a stable address for each Admin menu that opens its first tab (Team opens
 * CFS Monitor). Anyone who is not an Admin, or who is offered nothing in that menu, gets the ordinary not-found page.
 */
export function SectionRedirect({ section }: { section: Exclude<AdminSectionKey, "home" | "clients"> }) {
  const { user, hasPerm } = useAuth();
  const items = useNavItems();
  if (!isAdminPanelUser(user?.roles ?? [])) return <NotFoundPage />;
  const target = buildAdminSections(items, hasPerm).find((s) => s.key === section);
  return target ? <Navigate to={target.to} replace /> : <NotFoundPage />;
}
