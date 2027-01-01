import { Alert, Box, Button, List, ListItemButton, ListItemText, Stack, Typography } from "@mui/material";
import { Component, type ErrorInfo, type ReactNode } from "react";
import { Link as RouterLink } from "react-router-dom";

import { useUnreadLeads } from "../features/leadInbox/leadInbox";
import { UnreadBadge } from "../features/leadInbox/UnreadBadge";
import { activeAdminLocation, type AdminSection } from "./adminNavigation";
import { tokens } from "./theme";

/** Admin Panel colours (25 Dec 2026): dark navy sidebar, blue active states, light blue content area. */
export const ADMIN_UI = {
  blue: "#1D5FD0",
  blueSoft: "#E8F0FD",
  blueLine: "#C9D8F4",
  canvas: "#F3F7FD",
};

/** The CFS Pipeline screens carry the unread lead count (on their tab and on the menu that holds it). */
const isLeadTab = (to: string) => to === "/business-leads" || to === "/rm-workspace";

export const ADMIN_TAGLINE = "One Company. One Platform. Complete Control.";

/** Sidebar: exactly the menus the person is offered (six at most); the active menu lists its tabs underneath. */
export function AdminSidebarNav({ sections, pathname, onNavigate }: { sections: readonly AdminSection[]; pathname: string; onNavigate?: () => void }) {
  const active = activeAdminLocation(pathname, sections);
  const unread = useUnreadLeads().total;
  return (
    <List component="nav" aria-label="Main" sx={{ px: 1, pb: 2 }}>
      {sections.map((section) => {
        const selected = active?.section.key === section.key;
        return (
          <Box key={section.key}>
            <ListItemButton
              component={RouterLink}
              to={section.to}
              selected={selected}
              aria-current={selected ? "page" : undefined}
              onClick={onNavigate}
              sx={{
                borderRadius: 1.5, mb: 0.5, color: "rgba(255,255,255,0.85)",
                "&.Mui-selected, &.Mui-selected:hover": { color: "#FFFFFF", bgcolor: ADMIN_UI.blue },
                "&:hover": { bgcolor: "rgba(255,255,255,0.08)", color: "#FFFFFF" },
              }}
            >
              <ListItemText primary={section.label} slotProps={{ primary: { sx: { fontWeight: 500 } } }} />
              {section.tabs.some((t) => isLeadTab(t.to)) && <UnreadBadge count={unread} />}
            </ListItemButton>
            {selected && section.tabs.length > 1 && (
              <List component="div" disablePadding aria-label={`${section.label} screens`} sx={{ pl: 1.5, pb: 1 }}>
                {section.tabs.map((tab) => (
                  <ListItemButton
                    key={tab.to}
                    component={RouterLink}
                    to={tab.to}
                    dense
                    onClick={onNavigate}
                    aria-label={`${tab.label} (sidebar)${isLeadTab(tab.to) && unread > 0 ? `, ${unread} unread` : ""}`}
                    sx={{
                      borderRadius: 1, py: 0.25, color: active?.tab.to === tab.to ? "#FFFFFF" : "rgba(255,255,255,0.6)",
                      "&:hover": { bgcolor: "rgba(255,255,255,0.08)", color: "#FFFFFF" },
                    }}
                  >
                    <ListItemText primary={tab.label} slotProps={{ primary: { sx: { fontSize: "0.8125rem", fontWeight: active?.tab.to === tab.to ? 600 : 400 } } }} />
                    {isLeadTab(tab.to) && <UnreadBadge count={unread} />}
                  </ListItemButton>
                ))}
              </List>
            )}
          </Box>
        );
      })}
    </List>
  );
}

/**
 * The tab row above the screen. Every tab is a real link to the screen's own URL (client-side navigation, so there is
 * no page reload; Back, Forward, refresh and direct links work). Shown for menus with more than one tab.
 */
export function AdminTabBar({ sections, pathname }: { sections: readonly AdminSection[]; pathname: string }) {
  const active = activeAdminLocation(pathname, sections);
  const unread = useUnreadLeads().total;
  if (!active || active.section.tabs.length < 2) return null;
  return (
    <Box sx={{ mb: 3 }}>
      <Typography component="p" sx={{ fontSize: "1.75rem", fontWeight: 600, color: tokens.text, mb: 1.5 }}>{active.section.label}</Typography>
      <Stack component="nav" aria-label={`${active.section.label} tabs`} direction="row" useFlexGap sx={{ flexWrap: "wrap", gap: 1 }}>
        {active.section.tabs.map((tab) => {
          const selected = active.tab.to === tab.to;
          return (
            <Button
              key={tab.to}
              component={RouterLink}
              to={tab.to}
              size="small"
              variant={selected ? "contained" : "outlined"}
              aria-current={selected ? "page" : undefined}
              sx={{
                borderRadius: 999, px: 2, py: 0.75, whiteSpace: "nowrap",
                ...(selected
                  ? { bgcolor: ADMIN_UI.blue, color: "#FFFFFF", "&:hover": { bgcolor: "#174FB0" } }
                  : { bgcolor: "#FFFFFF", color: tokens.text, borderColor: ADMIN_UI.blueLine, "&:hover": { bgcolor: ADMIN_UI.blueSoft, borderColor: ADMIN_UI.blue } }),
              }}
            >
              {tab.label}
              {isLeadTab(tab.to) && <UnreadBadge count={unread} />}
            </Button>
          );
        })}
      </Stack>
    </Box>
  );
}

interface BoundaryProps { resetKey: string; children: ReactNode }
interface BoundaryState { error: Error | null }

/** A screen that throws shows an error with a retry instead of a blank page; the next navigation clears it. */
export class AdminScreenBoundary extends Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = { error: null };
  static getDerivedStateFromError(error: Error): BoundaryState { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error("Admin screen failed", error, info.componentStack); }
  componentDidUpdate(prev: BoundaryProps) { if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null }); }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={() => this.setState({ error: null })}>Try again</Button>}>
        This screen could not be shown. Your data is unchanged. Try again, or open another tab.
      </Alert>
    );
  }
}
