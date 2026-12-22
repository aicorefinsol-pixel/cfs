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
import { useState } from "react";
import { Link as RouterLink, Outlet, useLocation, useNavigate } from "react-router-dom";

import { NotificationBell } from "../features/notifications/NotificationBell";
import { OverdueRealtimeRefresh } from "../features/overdue/realtimeRefresh";
import { RedemptionRealtimeRefresh } from "../features/redemptions/realtimeRefresh";
import { useDailyAccess } from "../features/dailyProgress/api";
import { useRequestAccess } from "../features/leave/requestApi";
import { usePortfolioAccess } from "../features/portfolio/changesQueries";
import { useProductAccess } from "../features/portfolio/queries";
import { useRedemptionAccess } from "../features/redemptions/queries";
import { useAuth } from "./AuthProvider";
import { activeNavPath, hidesAdminOnlyTabs, visibleNavItems } from "./navigation";
import { tokens } from "./theme";

const DRAWER_WIDTH = 232;

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const { hasPerm, user } = useAuth();
  const { pathname } = useLocation();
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
  // Exactly one item is current: the most specific match (see activeNavPath).
  const current = activeNavPath(pathname, items);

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
        </ListItemButton>
      ))}
    </List>
  );
}

function DrawerContent({
  onNavigate,
}: {
  onNavigate?: () => void;
}) {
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
          CFS Operations
        </Typography>

        <Typography
          component="p"
          sx={{
            fontSize: "0.8125rem",
            color: "rgba(255,255,255,0.7)",
          }}
        >
          Core Financial Services
        </Typography>
      </Box>

      <Divider
        sx={{
          borderColor: "rgba(255,255,255,0.12)",
          mb: 1,
        }}
      />

      <Box sx={{ flex: 1, bgcolor: tokens.inkDeep }}>
        <NavList onNavigate={onNavigate} />
      </Box>
    </Box>
  );
}

export function AppLayout() {
  const theme = useTheme();
  const isDesktop = useMediaQuery(theme.breakpoints.up("md"));
  const [open, setOpen] = useState(false);
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  async function handleSignOut() {
    await logout();
    navigate("/login", { replace: true });
  }

  return (
    <Box sx={{ display: "flex", minHeight: "100vh" }}>
      <OverdueRealtimeRefresh />
      <RedemptionRealtimeRefresh />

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
        <DrawerContent onNavigate={() => setOpen(false)} />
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
          sx={{ p: { xs: 2, md: 4 }, maxWidth: 1200 }}
        >
          <Outlet />
        </Box>
      </Box>
    </Box>
  );
}