/** Leave Management phase 1: leave policy and leave year configuration. Open to anyone holding a
 * leave configuration permission; write controls need the matching write permission and the
 * backend enforces every permission again. No employee request or balance screens live here. */
import { Box, Stack, Tab, Tabs, Typography } from "@mui/material";
import { useSearchParams } from "react-router-dom";

import { LeaveYearTab } from "./LeaveYearTab";
import { PoliciesTab } from "./PoliciesTab";

const TABS = [
  { key: "policies", label: "Policies" },
  { key: "year", label: "Leave year" },
] as const;
type TabKey = (typeof TABS)[number]["key"];

export function LeavePolicyPage() {
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab");
  const tab: TabKey = TABS.some((t) => t.key === requested) ? (requested as TabKey) : "policies";
  return (
    <Stack spacing={3}>
      <Typography variant="h2" component="h1">Leave policy</Typography>
      <Typography color="text.secondary">
        Configure each leave type's policy and the leave year as dated versions. Nothing is assumed: a value that is not
        configured stays Not configured. Active and retired versions cannot be edited.
      </Typography>
      <Tabs value={tab} onChange={(_, value: TabKey) => setParams({ tab: value })} aria-label="Leave policy sections">
        {TABS.map((t) => <Tab key={t.key} value={t.key} label={t.label} id={`leave-tab-${t.key}`} aria-controls={`leave-panel-${t.key}`} />)}
      </Tabs>
      <Box role="tabpanel" id={`leave-panel-${tab}`} aria-labelledby={`leave-tab-${tab}`}>
        {tab === "policies" && <PoliciesTab />}
        {tab === "year" && <LeaveYearTab />}
      </Box>
    </Stack>
  );
}
