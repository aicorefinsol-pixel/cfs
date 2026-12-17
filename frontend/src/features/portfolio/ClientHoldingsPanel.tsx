/** Client Portfolio Holdings panel (Package 2). It replaces the visible "Portfolio values" metric table
 * on Client > Portfolio & reviews WHEN the server serves holdings. Three distinct states:
 *   VERIFIED_HOLDINGS  actual verified products with their optional amount, liabilities under their own heading;
 *   VERIFIED_ZERO      "verified: this client holds nothing" (an independent confirmation);
 *   BASELINE_PENDING   "baseline pending" - explicitly NOT a zero balance, no amounts at all.
 * While the baseline flag is off (404) or the role may not read holdings (403) the server says so and
 * the caller's `fallback` (today's official-values table) is shown unchanged. Product level only:
 * a product and its OPTIONAL amount (a missing amount reads "Amount unavailable", never zero); no units,
 * no lots. */
import {
  Alert, Box, Chip, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography,
} from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ApiError } from "../../api/apiClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import {
  clientHoldingsApi, formatMoney, HoldingsContractError, type ClientHoldings, type HoldingRow, type SipMonthlyRow,
} from "./holdingsApi";

const ASSET_TITLE: Record<string, string> = {
  INVESTMENT: "Investments", INSURANCE: "Insurance cover (not part of investments)",
};
const VALUE_LABEL: Record<string, string> = {
  CURRENT_VALUE: "Current value", INSURANCE_COVER: "Cover", LOAN_OUTSTANDING: "Outstanding",
  LOAN_SANCTIONED: "Sanctioned",
};
export const holdingsQueryKey = (clientId: number | string) => ["client", clientId, "holdings"] as const;

/** 404 = feature off, 403 = this role may not read holdings: both mean "not served to this user". */
const notServed = (error: unknown) => error instanceof ApiError && (error.status === 404 || error.status === 403);

function RowsTable({ rows, label }: { rows: HoldingRow[]; label: string }) {
  return (
    <Table size="small" aria-label={label}>
      <TableHead>
        <TableRow>
          <TableCell>Product</TableCell>
          <TableCell align="right">Amount</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {rows.map((r) => (
          <TableRow key={r.entry_id}>
            <TableCell>
              {r.product.name}
              <Typography variant="caption" display="block" color="text.secondary">
                {[r.product.provider, `${r.identifier_kind.charAt(0) + r.identifier_kind.slice(1).toLowerCase()} ${r.identifier_value}`].filter(Boolean).join(" · ")}
              </Typography>
            </TableCell>
            <TableCell align="right">
              {r.value === null ? <Typography variant="body2" color="text.secondary">Amount unavailable</Typography> : formatMoney(r.value)}
              <Typography variant="caption" display="block" color="text.secondary">{VALUE_LABEL[r.value_kind] ?? r.value_kind}</Typography>
              {r.provenance === "INCOMPLETE_HISTORICAL" && <Chip size="small" color="warning" variant="outlined" label="Incomplete provenance" />}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

const withoutAmount = (n: number | undefined) => ((n ?? 0) > 0 ? ` — excludes ${n} without an amount` : "");
/** "₹7,000/month": whole-rupee amounts drop the ".00"; the exact string is otherwise kept. */
const sipText = (m: SipMonthlyRow) => `${formatMoney((m.monthly_amount ?? "").replace(/\.0+$/, ""))}/month`;

function Verified({ data }: { data: ClientHoldings }) {
  const rows = data.rows ?? [];
  const byClass = (cls: string) => rows.filter((r) => r.asset_class === cls);
  const investments = byClass("INVESTMENT");
  const insurance = byClass("INSURANCE");
  const liabilities = byClass("LIABILITY");
  const outstanding = liabilities.filter((r) => r.value_kind !== "LOAN_SANCTIONED");
  const sanctioned = liabilities.filter((r) => r.value_kind === "LOAN_SANCTIONED");
  const sipMonthly = data.sip_monthly ?? [];
  const baseline = data.baseline;
  return (
    <Stack spacing={2}>
      <Alert severity="success" icon={false}>
        Verified holdings as of {baseline?.as_of_date}. Only verified positions are shown.
        {baseline?.provenance === "INCOMPLETE_HISTORICAL" && " This historical baseline has incomplete provenance."}
      </Alert>
      {rows.length === 0 && <Typography variant="body2" color="text.secondary">No verified investment positions are recorded in this baseline.</Typography>}
      {investments.length > 0 && (
        <Box component="section" aria-label={ASSET_TITLE.INVESTMENT}>
          <Typography variant="subtitle2">{ASSET_TITLE.INVESTMENT}</Typography>
          <RowsTable rows={investments} label="Verified investments" />
          <Typography variant="body2" sx={{ mt: 1 }}>Investments total (known amounts only): <strong>{formatMoney(data.totals?.investments)}</strong>{(data.totals?.investments_without_amount ?? 0) > 0 && ` — excludes ${data.totals?.investments_without_amount} without an amount`}</Typography>
        </Box>
      )}
      {insurance.length > 0 && (
        <Box component="section" aria-label="Insurance">
          <Typography variant="subtitle2">{ASSET_TITLE.INSURANCE}</Typography>
          <RowsTable rows={insurance} label="Verified insurance" />
        </Box>
      )}
      {liabilities.length > 0 && (
        <Box component="section" aria-label="Liabilities">
          <Typography variant="subtitle2">Liabilities</Typography>
          {outstanding.length > 0 && (
            <Box component="section" aria-label="Loans outstanding">
              <Typography variant="body2" sx={{ fontWeight: 600, mt: 1 }}>Loans outstanding</Typography>
              <RowsTable rows={outstanding} label="Loans outstanding" />
              <Typography variant="body2" sx={{ mt: 1 }}>Loans outstanding total: <strong>{formatMoney(data.totals?.liabilities)}</strong>{withoutAmount(data.totals?.liabilities_without_amount)}</Typography>
            </Box>
          )}
          {sanctioned.length > 0 && (
            <Box component="section" aria-label="Loans sanctioned">
              <Typography variant="body2" sx={{ fontWeight: 600, mt: 1 }}>Loans sanctioned (not outstanding)</Typography>
              <RowsTable rows={sanctioned} label="Loans sanctioned" />
              <Typography variant="body2" sx={{ mt: 1 }}>Loans sanctioned total: <strong>{formatMoney(data.totals?.loans_sanctioned)}</strong>{withoutAmount(data.totals?.loans_sanctioned_without_amount)}</Typography>
            </Box>
          )}
        </Box>
      )}
      {sipMonthly.length > 0 && (
        <Box component="section" aria-label="Monthly SIP">
          <Typography variant="subtitle2">Monthly SIP</Typography>
          <Typography variant="caption" color="text.secondary" display="block">A SIP contribution is not a holding and is not included in any total above.</Typography>
          <Table size="small" aria-label="Monthly SIP by product">
            <TableHead><TableRow><TableCell>Product</TableCell><TableCell align="right">Monthly SIP</TableCell></TableRow></TableHead>
            <TableBody>
              {sipMonthly.map((m, i) => (
                <TableRow key={`${m.product.id ?? "manual"}-${i}`}>
                  <TableCell>
                    {m.product.name}
                    {m.commitments.length > 1 && <Typography variant="caption" display="block" color="text.secondary">{m.commitments.length} commitments</Typography>}
                  </TableCell>
                  <TableCell align="right">
                    {m.monthly_amount === null ? <Typography variant="body2" color="text.secondary">Amount unavailable</Typography> : sipText(m)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
    </Stack>
  );
}

export function ClientHoldingsPanel({ clientId, fallback }: { clientId: number | string; fallback: ReactNode }) {
  const holdings = useQuery({
    queryKey: holdingsQueryKey(clientId), queryFn: () => clientHoldingsApi.get(clientId),
    retry: (count, error) => !notServed(error) && !(error instanceof HoldingsContractError) && count < 2,
  });
  if (holdings.isPending) return <Typography variant="body2" color="text.secondary">Loading verified holdings…</Typography>;
  if (holdings.error && notServed(holdings.error)) return <>{fallback}</>;
  if (holdings.error instanceof HoldingsContractError) {
    return <Alert severity="error">The holdings response was not understood, so nothing is shown.</Alert>;
  }
  if (holdings.error) return <ApiErrorAlert error={holdings.error} />;
  const data = holdings.data;
  return (
    <Box component="section" aria-label="Client Portfolio Holdings">
      <Stack spacing={1}>
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="subtitle1">Client Portfolio Holdings</Typography>
          {data.state === "VERIFIED_HOLDINGS" && <Chip size="small" color="success" label="Verified holdings" />}
          {data.state === "VERIFIED_ZERO" && <Chip size="small" color="info" label="Verified zero" />}
          {data.state === "BASELINE_PENDING" && <Chip size="small" color="warning" label="Baseline pending" />}
        </Stack>
        {data.state === "BASELINE_PENDING" && (
          <Alert severity="warning">
            Baseline pending. No verified holdings are available for this client yet. This is not a zero balance.
          </Alert>
        )}
        {data.state === "VERIFIED_ZERO" && (
          <Alert severity="info">
            Verified: this client holds nothing (declared and independently confirmed as of {data.baseline?.as_of_date}).
          </Alert>
        )}
        {data.state === "VERIFIED_HOLDINGS" && <Verified data={data} />}
      </Stack>
    </Box>
  );
}
