import {
  Alert, Box, Card, CardContent, MenuItem, Skeleton, Stack, Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { crmApi } from "../../api/endpoints";
import type { FlowNetFlow, FlowOutflows, FlowSection } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { formatBusinessDate } from "../../components/DateTimeText";
import { formatValue, istToday } from "../crm/rmDaily";

/** The wording the owner approved for every place these figures appear. */
export const FLOW_NOTICE =
  "These figures represent recorded business transactions. They are not total portfolio valuation or proof of actual portfolio movement.";

const PERIODS = [3, 6, 12] as const;
const inr = (v: string) => formatValue(v, "INR");

function monthsBack(today: string, months: number): string {
  const d = new Date(`${today}T12:00:00+05:30`);
  d.setMonth(d.getMonth() - months);
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(d);
}

function SectionCard({ name, section, extra, empty }: { name: string; section: FlowSection; extra?: string; empty: string }) {
  return (
    <Card variant="outlined" component="section" aria-label={name}>
      <CardContent>
        <Typography variant="subtitle2">{name}</Typography>
        <Typography variant="caption" color="text.secondary" component="div">{section.definition}</Typography>
        {section.count === 0 ? (
          <Typography variant="body2" sx={{ mt: 1 }}>{empty}</Typography>
        ) : (
          <>
            <Typography variant="h6" component="p" sx={{ mt: 1 }}>{inr(section.total)}</Typography>
            <Typography variant="caption" color="text.secondary" component="div">
              {section.count} transaction{section.count === 1 ? "" : "s"}{extra ? ` · ${extra}` : ""}
            </Typography>
            {section.by_category.length > 1 && (
              <Table size="small" aria-label={`${name} by category`}>
                <TableBody>
                  {section.by_category.map((c) => (
                    <TableRow key={c.category}><TableCell>{c.category_name}</TableCell><TableCell align="right">{inr(c.total)}</TableCell></TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

const COVERAGE_TEXT: Record<string, string> = {
  RECORDED: "Recorded for the whole period",
  PARTIAL: "Partial — recorded only from the recording start date",
  NOT_RECORDED: "Not recorded for this period",
};

/** Package 4 (Phase 5): verified redemption outflows. NOT_RECORDED (before the recording start) is never shown as zero. */
function OutflowsCard({ outflows }: { outflows: FlowOutflows }) {
  const hasFigure = outflows.total !== null && outflows.total !== undefined;
  const count = outflows.count ?? 0;
  const categories = outflows.by_category ?? [];
  return (
    <Card variant="outlined" sx={{ flex: 1 }} aria-label="Outflows"><CardContent>
      <Typography variant="subtitle2">Outflows</Typography>
      <Typography variant="body1">{outflows.label}</Typography>
      {hasFigure && (
        <>
          <Typography variant="h6" component="p">{inr(outflows.total as string)}</Typography>
          <Typography variant="caption" color="text.secondary" component="div">
            {count} verified redemption{count === 1 ? "" : "s"}
          </Typography>
          {categories.length > 1 && (
            <Table size="small" aria-label="Outflows by category">
              <TableBody>
                {categories.map((c) => (
                  <TableRow key={c.category}><TableCell>{c.category_name}</TableCell><TableCell align="right">{inr(c.total)}</TableCell></TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </>
      )}
      {outflows.status !== "NOT_RECORDED" || outflows.recording_start ? (
        <Typography variant="caption" color="text.secondary" component="div">
          Coverage: {COVERAGE_TEXT[outflows.status] ?? outflows.status}
        </Typography>
      ) : null}
      <Typography variant="caption" color="text.secondary">{outflows.note}</Typography>
    </CardContent></Card>
  );
}

function NetFlowCard({ netFlow }: { netFlow: FlowNetFlow }) {
  const hasValue = netFlow.value !== null && netFlow.value !== undefined;
  return (
    <Card variant="outlined" sx={{ flex: 1 }} aria-label="Net Flow"><CardContent>
      <Typography variant="subtitle2">Net Flow</Typography>
      <Typography variant="body1">{netFlow.label}</Typography>
      {hasValue && (
        <>
          <Typography variant="h6" component="p">{inr(netFlow.value as string)}</Typography>
          {netFlow.inflows !== undefined && netFlow.outflows != null && (
            <Typography variant="caption" color="text.secondary" component="div">
              Verified investment inflows {inr(netFlow.inflows)} − verified redemption outflows {inr(netFlow.outflows)}
            </Typography>
          )}
          {netFlow.status === "PARTIAL" && (
            <Typography variant="caption" color="text.secondary" component="div">
              Incomplete: redemptions before the recording start date are not in this figure.
            </Typography>
          )}
        </>
      )}
    </CardContent></Card>
  );
}

/** Phase 3 (31 Oct 2026): a READ-ONLY Client Context panel for the portfolio review. It shows recorded,
 * verified business transactions by the approved classification, from GET /crm/flows/. It writes
 * nothing, feeds no KRA figure and is never shown as AUM or portfolio valuation. */
export function ClientContextPanel({ clientId }: { clientId: number }) {
  const [months, setMonths] = useState<(typeof PERIODS)[number]>(12);
  const today = istToday();
  const start = monthsBack(today, months);
  const flows = useQuery({
    queryKey: ["client-flows", clientId, start, today],
    queryFn: () => crmApi.flows({ client: clientId, start_date: start, end_date: today }),
    retry: false,
  });
  const body = flows.data;
  const denied = flows.error instanceof ApiError && flows.error.status === 403;
  const refs = body
    ? [body.investment_inflows, body.sip_run_rate, body.insurance_booked, body.loan_booked, body.unclassified_business]
      .flatMap((s) => s.transactions.map((t) => ({ ...t, section: s.label })))
      .sort((a, b) => (a.transaction_date < b.transaction_date ? 1 : -1))
    : [];
  return (
    <Box component="section" aria-label="Client context" sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 2 }}>
      <Stack spacing={1.5}>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", justifyContent: "space-between", flexWrap: "wrap" }}>
          <Typography variant="h3" component="h2">Client context — recorded business transactions</Typography>
          <TextField select size="small" label="Period" value={months} onChange={(e) => setMonths(Number(e.target.value) as (typeof PERIODS)[number])}
            sx={{ minWidth: 150 }}>
            {PERIODS.map((m) => <MenuItem key={m} value={m}>Last {m} months</MenuItem>)}
          </TextField>
        </Stack>
        <Alert severity="info" icon={false}>{FLOW_NOTICE}</Alert>
        <Typography variant="caption" color="text.secondary">
          Verified transactions dated {formatBusinessDate(start)} to {formatBusinessDate(today)}, as you are allowed to see them. Read-only: nothing here
          changes the portfolio values, this review or any score.
        </Typography>
        {flows.isLoading && <Skeleton variant="rounded" height={120} aria-label="Loading client context" />}
        {denied && <Alert severity="info">Business transaction figures are not available to your role.</Alert>}
        {flows.isError && !denied && <ApiErrorAlert error={flows.error} />}
        {body && (
          <>
            <SectionCard name="Verified investment inflows" section={body.investment_inflows}
              empty="No verified investment inflows recorded in this period." />
            <Stack direction={{ xs: "column", md: "row" }} spacing={1.5}>
              <Box sx={{ flex: 1 }}>
                <SectionCard name="SIP monthly run-rate" section={body.sip_run_rate}
                  extra="monthly instalments registered — not cash received" empty="No SIP registered in this period." />
              </Box>
              <Box sx={{ flex: 1 }}>
                <SectionCard name="Insurance business booked" section={body.insurance_booked}
                  extra={`annualised premium ${inr(body.insurance_booked.annualized_premium_total ?? "0")}`}
                  empty="No insurance business recorded in this period." />
              </Box>
              <Box sx={{ flex: 1 }}>
                <SectionCard name="Loan business booked" section={body.loan_booked} empty="No loan business recorded in this period." />
              </Box>
              <Box sx={{ flex: 1 }}>
                <SectionCard name="Unclassified business" section={body.unclassified_business} empty="No unclassified business in this period." />
              </Box>
            </Stack>
            <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
              <OutflowsCard outflows={body.outflows} />
              <NetFlowCard netFlow={body.net_flow} />
            </Stack>
            {(body.outflows.transactions ?? []).length > 0 && (
              <Table size="small" aria-label="Redemption references">
                <TableHead><TableRow>
                  <TableCell>Date</TableCell><TableCell>Reference</TableCell><TableCell>Product</TableCell><TableCell>RM</TableCell><TableCell align="right">Amount</TableCell>
                </TableRow></TableHead>
                <TableBody>{(body.outflows.transactions ?? []).map((t) => (
                  <TableRow key={t.id}>
                    <TableCell>{formatBusinessDate(t.execution_date)}</TableCell><TableCell>{t.reference}</TableCell>
                    <TableCell>{t.category_name}</TableCell><TableCell>{t.rm_name}</TableCell><TableCell align="right">{inr(t.amount)}</TableCell>
                  </TableRow>
                ))}</TableBody>
              </Table>
            )}
            {refs.length > 0 && (
              <Table size="small" aria-label="Transaction references">
                <TableHead><TableRow>
                  <TableCell>Date</TableCell><TableCell>Reference</TableCell><TableCell>Product</TableCell><TableCell>Classified as</TableCell><TableCell align="right">Amount</TableCell>
                </TableRow></TableHead>
                <TableBody>{refs.map((t) => (
                  <TableRow key={t.id}>
                    <TableCell>{formatBusinessDate(t.transaction_date)}</TableCell><TableCell>{t.external_ref}</TableCell>
                    <TableCell>{t.category_name}</TableCell><TableCell>{t.section}</TableCell><TableCell align="right">{inr(t.amount)}</TableCell>
                  </TableRow>
                ))}</TableBody>
              </Table>
            )}
          </>
        )}
      </Stack>
    </Box>
  );
}
