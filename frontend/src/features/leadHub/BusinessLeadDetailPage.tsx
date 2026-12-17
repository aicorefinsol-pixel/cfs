/** The ONE lead page. "Workflow and timeline" holds ownership, clocks, the product workflow, transactions, credits and
 * the single timeline. "Calls, follow-ups and documents" is the working area of the SAME lead (same id). The tab is
 * in the URL so each view can be linked to. */
import { Stack, Tab, Tabs } from "@mui/material";
import { Link as RouterLink, useParams } from "react-router-dom";

import { useReturnTarget } from "./returnTo";
import { ProspectWorkspacePage } from "../sourcing/ProspectWorkspacePage";
import { LeadWorkspacePage } from "./LeadWorkspacePage";

export function BusinessLeadDetailPage({ tab = "workflow" }: { tab?: "workflow" | "work" }) {
  const { id } = useParams();
  const back = useReturnTarget(); // the way back survives moving between the two tabs
  return (
    <Stack spacing={1}>
      <Tabs value={tab} aria-label="Lead sections">
        <Tab value="workflow" label="Workflow and timeline" component={RouterLink} to={`/business-leads/${id}`} state={back.state} />
        <Tab value="work" label="Calls, follow-ups and documents" component={RouterLink} to={`/business-leads/${id}/work`} state={back.state} />
      </Tabs>
      {tab === "workflow" ? <LeadWorkspacePage /> : <ProspectWorkspacePage />}
    </Stack>
  );
}
