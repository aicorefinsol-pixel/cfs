import MenuIcon from "@mui/icons-material/Menu";
import {
  AppBar,
  Box,
  Button,
  Divider,
  Drawer,
  IconButton,
  List,
  ListItemButton,
  ListItemText,
  Toolbar,
  Typography,
  useMediaQuery,
} from "@mui/material";
import { useTheme } from "@mui/material/styles";
import { useMemo, useState } from "react";
import { Link as RouterLink, Outlet, useLocation, useNavigate } from "react-router-dom";

import { useUnreadLeads } from "../features/leadInbox/leadInbox";
import { LeadInboxRealtimeRefresh } from "../features/leadInbox/realtimeRefresh";
import { UnreadBadge } from "../features/leadInbox/UnreadBadge";
import { NotificationBell } from "../features/notifications/NotificationBell";
import { OverdueRealtimeRefresh } from "../features/overdue/realtimeRefresh";
import { RedemptionRealtimeRefresh } from "../features/redemptions/realtimeRefresh";
import { AdminScreenBoundary, AdminSidebarNav, AdminTabBar, ADMIN_TAGLINE, ADMIN_UI } from "./AdminShell";
import { buildAdminSections, isAdminPanelUser, type AdminSection } from "./adminNavigation";
import { useAuth } from "./AuthProvider";
import { activeNavPath, type NavItem } from "./navigation";
import { tokens } from "./theme";
import { useNavItems } from "./useNavItems";

const DRAWER_WIDTH = 232;

/** The employee / RM lead entries that carry the unread count. */
const LEAD_PATHS = ["/rm-workspace", "/business-leads"];

function NavList({ items, onNavigate }: { items: NavItem[]; onNavigate?: () => void }) {
  const { pathname } = useLocation();
  // Exactly one item is current: the most specific match (see activeNavPath).
  const current = activeNavPath(pathname, items);
  const unread = useUnreadLeads();

  return (
    <List component="nav" aria-label="Main" sx={{ px: 1, pb: 2 }}>
      {items.map((item) => (
        <ListItemButton
          key={item.to}
          component={RouterLink}
          to={item.to}
          selected={item.to === current}
          aria-current={item.to === current ? "page" : undefined}
          onClick={onNavigate}
          sx={{
            borderRadius: 1,
            mb: 0.5,
            color: "rgba(255,255,255,0.85)",
            borderLeft: "3px solid transparent",
            "&.Mui-selected, &.Mui-selected:hover": {
              color: "#FFFFFF",
              bgcolor: "rgba(255,255,255,0.10)",
              borderLeftColor: tokens.rose,
            },
            "&:hover": {
              bgcolor: "rgba(255,255,255,0.08)",
              color: "#FFFFFF",
            },
          }}
        >
          <ListItemText
            primary={item.label}
            primaryTypographyProps={{ fontWeight: 500 }}
          />
          {LEAD_PATHS.includes(item.to) && <UnreadBadge count={unread.total} />}
        </ListItemButton>
      ))}
    </List>
  );
}

function DrawerContent({
  items,
  adminSections,
  onNavigate,
}: {
  items: NavItem[];
  /** Set for an Admin: the six-menu layout replaces the flat list (CFS One branding). */
  adminSections: AdminSection[] | null;
  onNavigate?: () => void;
}) {
  const { pathname } = useLocation();
  return (
    <Box
      sx={{
        minHeight: "100%",
        height: "100%",
        bgcolor: tokens.inkDeep,
        color: "#FFFFFF",
        boxSizing: "border-box",
        display: "flex",
        flexDirection: "column",
      }}
    >
      <Box sx={{ px: 2.5, py: 2.5, flexShrink: 0 }}>
        <Typography
          component="p"
          sx={{ fontWeight: 600, fontSize: "1.0625rem" }}
        >
          {adminSections ? "CFS One" : "CFS Operations"}
        </Typography>

        <Typography
          component="p"
          sx={{
            fontSize: "0.8125rem",
            color: "rgba(255,255,255,0.7)",
          }}
        >
          {adminSections ? ADMIN_TAGLINE : "Core Financial Services"}
        </Typography>
      </Box>

      <Divider
        sx={{
          borderColor: "rgba(255,255,255,0.12)",
          mb: 1,
        }}
      />

      <Box sx={{ flex: 1, bgcolor: tokens.inkDeep }}>
        {adminSections ? <AdminSidebarNav sections={adminSections} pathname={pathname} onNavigate={onNavigate} /> : <NavList items={items} onNavigate={onNavigate} />}
      </Box>
    </Box>
  );
}

export function AppLayout() {
  const theme = useTheme();
  const isDesktop = useMediaQuery(theme.breakpoints.up("md"));
  const [open, setOpen] = useState(false);
  const { user, logout, hasPerm } = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  // One computation of the person's entries feeds both layouts (the access requests behind it are shared by query key).
  const items = useNavItems();
  const adminPanel = isAdminPanelUser(user?.roles ?? []);
  const adminSections = useMemo(() => (adminPanel ? buildAdminSections(items, hasPerm) : null), [adminPanel, items, hasPerm]);

  async function handleSignOut() {
    await logout();
    navigate("/login", { replace: true });
  }

  return (
    <Box sx={{ display: "flex", minHeight: "100vh" }}>
      <OverdueRealtimeRefresh />
      <RedemptionRealtimeRefresh />
      <LeadInboxRealtimeRefresh />

      <Drawer
        variant={isDesktop ? "permanent" : "temporary"}
        open={isDesktop || open}
        onClose={() => setOpen(false)}
        sx={{
          width: isDesktop ? DRAWER_WIDTH : 0,
          flexShrink: 0,
          "& .MuiDrawer-paper": {
            width: DRAWER_WIDTH,
            border: 0,
            height: "100vh",
            minHeight: "100vh",
            overflowY: "auto",
            overflowX: "hidden",
            boxSizing: "border-box",
            bgcolor: tokens.inkDeep,
            color: "#FFFFFF",
          },
        }}
      >
        <DrawerContent items={items} adminSections={adminSections} onNavigate={() => setOpen(false)} />
      </Drawer>

      <Box sx={{ flexGrow: 1, minWidth: 0 }}>
        <AppBar
          position="sticky"
          sx={{ borderBottom: `1px solid ${tokens.line}` }}
        >
          <Toolbar sx={{ gap: 2 }}>
            {!isDesktop && (
              <IconButton
                edge="start"
                aria-label="Open navigation"
                onClick={() => setOpen(true)}
              >
                <MenuIcon />
              </IconButton>
            )}

            <Box sx={{ flexGrow: 1 }} />

            <NotificationBell />

            <Typography variant="body2" color="text.secondary" noWrap>
              {user?.full_name || user?.email}
            </Typography>

            <Button
              variant="outlined"
              size="small"
              onClick={handleSignOut}
            >
              Sign out
            </Button>
          </Toolbar>
        </AppBar>

        <Box
          component="main"
          sx={adminSections
            ? { p: { xs: 2, md: 4 }, maxWidth: 1440, minHeight: "calc(100vh - 64px)", bgcolor: ADMIN_UI.canvas }
            : { p: { xs: 2, md: 4 }, maxWidth: 1200 }}
        >
          {adminSections ? (
            <>
              <AdminTabBar sections={adminSections} pathname={pathname} />
              <AdminScreenBoundary resetKey={pathname}><Outlet /></AdminScreenBoundary>
            </>
          ) : <Outlet />}
        </Box>
      </Box>
    </Box>
  );
}