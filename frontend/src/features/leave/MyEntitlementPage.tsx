/** Leave Management phase 2: the signed-in employee's OWN verified leave entitlement. Nothing that is
 * awaiting verification, rejected or about anyone else is shown; a leave type without a verified
 * entitlement shows zero days. Monthly accrual is counted to today in complete calendar months only. */
import { Alert, Box, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from "@mui/material";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { METHOD_LABEL, useMyEntitlement } from "./entitlementApi";
import { useMyLedger } from "./ledgerApi";

export function MyEntitlementPage() {
  const mine = useMyEntitlement();
  const ledger = useMyLedger();
  const data = mine.data;
  return (
    <Stack spacing={3} component="section" aria-label="My leave entitlement">
      <Typography variant="h2" component="h1">My leave entitlement</Typography>
      <Typography color="text.secondary">
        Only entitlements that have been verified count. A leave type with no verified entitlement shows 0 days.
      </Typography>
      <ApiErrorAlert error={mine.error} />
      {data && data.employee === null && <Alert severity="info">Your login is not linked to an employee record, so there is no entitlement to show.</Alert>}
      {data?.leave_year && data.leave_year.state !== "CONFIGURED" && <Alert severity="warning">Not configured: {data.leave_year.message}</Alert>}
      {data?.leave_year?.start && (
        <Typography>Leave year {data.leave_year.start} to {data.leave_year.end} (as of {data.as_of})</Typography>
      )}
      {data && data.employee !== null && data.entitlements.length > 0 && (
        <Box sx={{ overflowX: "auto" }}>
          <Table size="small" aria-label="My entitlements">
            <TableHead>
              <TableRow>
                <TableCell>Leave type</TableCell><TableCell>Verified</TableCell><TableCell>Entitlement days</TableCell><TableCell>Method</TableCell>
                <TableCell>Effective from</TableCell><TableCell>Credited</TableCell><TableCell>Reserved</TableCell><TableCell>Consumed</TableCell>
                <TableCell>Available</TableCell><TableCell>Accrued, not yet posted</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {data.entitlements.map((e) => (
                <TableRow key={e.leave_type}>
                  <TableCell>{e.leave_type} - {e.leave_type_name}</TableCell>
                  <TableCell>{e.verified ? "Yes" : "No"}</TableCell>
                  <TableCell>{e.days}</TableCell>
                  <TableCell>{e.verified ? (METHOD_LABEL[e.method] ?? e.method) : "-"}</TableCell>
                  <TableCell>{e.effective_from ?? "-"}</TableCell>
                  <TableCell>{e.credited}</TableCell><TableCell>{e.reserved}</TableCell><TableCell>{e.consumed}</TableCell>
                  <TableCell><strong>{e.available}</strong></TableCell>
                  <TableCell>
                    {e.accrued_to_date !== null ? `${e.accrued_to_date} days (${e.months_counted} complete month${e.months_counted === 1 ? "" : "s"})` : "-"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Box>
      )}
      {data && data.employee !== null && (
        <Box sx={{ overflowX: "auto" }}>
          <Typography variant="h3" component="h2" sx={{ mb: 1 }}>My leave ledger</Typography>
          <ApiErrorAlert error={ledger.error} />
          {(ledger.data ?? []).length === 0 ? (
            <Typography color="text.secondary">Nothing has been posted to your leave ledger yet.</Typography>
          ) : (
            <Table size="small" aria-label="My ledger history">
              <TableHead>
                <TableRow><TableCell>Date</TableCell><TableCell>Leave type</TableCell><TableCell>Entry</TableCell><TableCell>Days</TableCell></TableRow>
              </TableHead>
              <TableBody>
                {(ledger.data ?? []).map((l) => (
                  <TableRow key={l.id}>
                    <TableCell>{l.effective_date}</TableCell><TableCell>{l.leave_type}</TableCell><TableCell>{l.label}</TableCell><TableCell>{l.days}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </Box>
      )}
    </Stack>
  );
}
