/** Package 8: the RM's outstanding portfolio updates on the Action Center (Home). It appears only
 * when the redemption module is on (the access check answers) AND the Action Center answers; each
 * 404 hides it. Read-only: the row links to the portfolio update, where the actions are. */
import { Alert, Button, Chip, List, ListItem, ListItemText, Paper, Stack, Typography } from "@mui/material";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { inr } from "./labels";
import { day } from "./parts";
import { useActionCenterPortfolioCard } from "./portfolioQueries";
import { moduleOff, useRedemptionAccess } from "./queries";

const SHOWN = 5;

export function PortfolioUpdatesCard() {
  const access = useRedemptionAccess();
  const card = useActionCenterPortfolioCard(!!access.data);
  if (!access.data || moduleOff(card.error)) return null;
  const data = card.data;
  return (
    <Paper component="section" aria-labelledby="ac-portfolio-updates" sx={{ p: 2.5 }}>
      <Typography id="ac-portfolio-updates" variant="h3" component="h2">Portfolio updates after redemptions</Typography>
      {card.isError && <ApiErrorAlert error={card.error} />}
      {data && (
        <Stack spacing={1} sx={{ mt: 1 }}>
          {data.counts.total === 0 ? (
            <Alert severity="success" variant="outlined">No portfolio update is outstanding.</Alert>
          ) : (
            <>
              <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap" }}>
                <Chip label={`${data.counts.total} outstanding`} />
                {data.counts.overdue > 0 && <Chip color="error" label={`${data.counts.overdue} overdue`} />}
                {data.counts.unable > 0 && <Chip color="info" variant="outlined" label={`${data.counts.unable} unable to assess`} />}
                {data.counts.no_recipient > 0 && <Chip color="warning" label={`${data.counts.no_recipient} with no reminder recipient`} />}
              </Stack>
              <List dense aria-label="Outstanding portfolio updates">
                {data.results.slice(0, SHOWN).map((row) => (
                  <ListItem key={row.id} disableGutters secondaryAction={
                    <Button size="small" component={RouterLink} to={`/portfolio-updates/${row.id}`}>Open</Button>}>
                    <ListItemText primary={`${row.client.code} · ${row.client.name}`}
                      secondary={`${row.pending_items} pending · ${inr(row.outstanding_amount)} · ${row.overdue ? "overdue · " : ""}${row.stage_due ? `${row.stage_due} due · ` : ""}next follow-up ${day(row.next_followup_on)}${row.no_recipient ? " · no reminder recipient" : ""}`} />
                  </ListItem>
                ))}
              </List>
              {data.counts.total > SHOWN && <Button component={RouterLink} to="/portfolio-updates" size="small">See all {data.counts.total}</Button>}
            </>
          )}
        </Stack>
      )}
    </Paper>
  );
}
