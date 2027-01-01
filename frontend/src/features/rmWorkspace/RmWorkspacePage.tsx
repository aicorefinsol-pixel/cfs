/** RM WORKSPACE: one place for the two lead models an RM works. DM Assigned leads (marketing enquiries assigned by Lead
 * Management) and Business Leads (the unified sourcing leads) keep their own models, APIs, rules and detail pages;
 * only the screen and the follow-up read are joined. No lead is ever converted between the two by dragging. */
import { Box, Fade, Stack, Tab, Tabs, Typography } from "@mui/material";
import { useRef } from "react";
import { useSearchParams } from "react-router-dom";

import { useUnreadLeads } from "../leadInbox/leadInbox";
import { UnreadBadge } from "../leadInbox/UnreadBadge";
import { BusinessLeadsPage } from "../leadHub/BusinessLeadsPage";
import { MyLeadsPage } from "../leads/MyLeadsPages";
import { CombinedFollowUps } from "./CombinedFollowUps";

export type WorkspaceTab = "dm" | "business";
const TABS: { value: WorkspaceTab; label: string }[] = [
  { value: "dm", label: "DM Assigned Leads" },
  { value: "business", label: "Leads" },
];
const STORE = "rm-workspace-tab";
const SWIPE_PX = 60;

function remembered(): WorkspaceTab {
  try { return sessionStorage.getItem(STORE) === "business" ? "business" : "dm"; } catch { return "dm"; }
}

export function RmWorkspacePage() {
  const [params, setParams] = useSearchParams();
  const asked = params.get("tab");
  const tab: WorkspaceTab = asked === "business" || asked === "dm" ? asked : remembered();
  const unread = useUnreadLeads();
  const touch = useRef<{ x: number; y: number } | null>(null);

  const choose = (next: WorkspaceTab) => {
    if (next === tab) return;
    try { sessionStorage.setItem(STORE, next); } catch { /* storage is a convenience only */ }
    // Only `tab` changes. The Business sub-tab and filters (view, product, status, stage) stay in the URL so coming back restores them.
    setParams((prev) => { const n = new URLSearchParams(prev); n.set("tab", next); return n; }, { replace: true });
  };
  const onTouchStart = (e: React.TouchEvent) => {
    // A swipe that starts on a table is a horizontal scroll of that table, not a tab change.
    touch.current = (e.target as HTMLElement).closest("table, [role=tablist]") ? null : { x: e.touches[0].clientX, y: e.touches[0].clientY };
  };
  const onTouchEnd = (e: React.TouchEvent) => {
    const s = touch.current; touch.current = null;
    if (!s) return;
    const dx = e.changedTouches[0].clientX - s.x, dy = e.changedTouches[0].clientY - s.y;
    if (Math.abs(dx) < SWIPE_PX || Math.abs(dx) < Math.abs(dy) * 1.5) return;
    choose(dx < 0 ? "business" : "dm");
  };

  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">Leads</Typography>
        <Typography color="text.secondary">Your follow-ups, DM Assigned leads and Leads in one place.</Typography>
      </Box>
      <CombinedFollowUps />
      <Tabs value={tab} onChange={(_, v: WorkspaceTab) => choose(v)} aria-label="Leads views" variant="fullWidth">
        {TABS.map((t) => <Tab key={t.value} value={t.value} label={<span>{t.label}<UnreadBadge count={unread[t.value]} /></span>} id={`rmw-tab-${t.value}`} aria-controls="rmw-panel" />)}
      </Tabs>
      <Box id="rmw-panel" role="tabpanel" aria-labelledby={`rmw-tab-${tab}`} onTouchStart={onTouchStart} onTouchEnd={onTouchEnd} sx={{ touchAction: "pan-y" }}>
        <Fade in key={tab} timeout={250}>
          <Box>{tab === "dm" ? <MyLeadsPage embedded /> : <BusinessLeadsPage embedded />}</Box>
        </Fade>
      </Box>
    </Stack>
  );
}
