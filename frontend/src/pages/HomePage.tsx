import { Chip, Stack, Typography } from "@mui/material";

import { PERM } from "../api/types";
import { useAuth } from "../app/AuthProvider";
import { actionCenterEnabled } from "../app/flags";
import { ActionCenterCards } from "../features/actionCenter/ActionCenterCards";
import { UpcomingScheduleCard } from "../features/schedule/UpcomingScheduleCard";
import { RmDailySummary } from "../features/crm/RmDailySummary";
import { MyPerformance } from "../features/performance/MyPerformance";
import { MyDMSelfPerformance } from "../features/performance/MyDMSelfPerformance";
import { MyDailyTaskSummary } from "../features/dailyProgress/MyDailyTaskSummary";
import { istToday } from "../app/businessDate";

/** Home: a welcome, the signed-in roles and (Phase 7.4) my own KRA performance, for every role
 * whose login is linked to an employee record. RMs (crm.work_own_activities) also get their
 * daily summary (24 Oct 2026); every other role's Home is unchanged. N6 (27 Oct 2026): with the
 * VITE_ACTION_CENTER build flag on, RMs (leads.work_own_leads) also get the Action Center cards;
 * with it off (the default) Home renders and requests exactly what it did before. */
export function HomePage() {
  const { user, hasPerm } = useAuth();
  if (!user) return null;
  return (
    <Stack spacing={3}>
      <Typography variant="h2" component="h1">
        Welcome, {user.first_name || user.email}
      </Typography>
      <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap" }}>
        {user.roles.map((role) => (
          <Chip key={role} label={role} variant="outlined" />
        ))}
      </Stack>
      {hasPerm(PERM.workOwnActivities) && <RmDailySummary />}
      {hasPerm(PERM.workOwnActivities) && <UpcomingScheduleCard />}
      {actionCenterEnabled() && hasPerm(PERM.workOwnLeads) && <ActionCenterCards />}
      {user.roles.includes("Digital Marketing Executive") && (
        <MyDailyTaskSummary date={istToday()} title="My today's performance" showLink />
      )}
      {user.roles.includes("Digital Marketing Executive") ? (
        <MyDMSelfPerformance />
      ) : (
        <MyPerformance />
      )}
    </Stack>
  );
}
