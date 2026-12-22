import { Chip, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { loginHistoryApi } from "../../api/endpoints";
import type { LoginHistoryEntry } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";

const OUTCOME_LABEL: Record<LoginHistoryEntry["outcome"], string> = {
  SUCCESS: "Signed in",
  FAILED: "Failed attempt",
  SIGN_OUT: "Signed out",
};
const OUTCOME_COLOR: Record<LoginHistoryEntry["outcome"], "success" | "error" | "default"> = {
  SUCCESS: "success",
  FAILED: "error",
  SIGN_OUT: "default",
};

/** Dec 2026: the sign-in trail for HR and Admin (the audit-log permission): who signed in or failed to,
 * when (IST), from which address and browser. Read-only; the server never returns a password. */
export function LoginHistoryPage() {
  const [page, setPage] = useState(0);
  const [outcome, setOutcome] = useState("");
  const [emailInput, setEmailInput] = useState("");
  const [email, setEmail] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");

  // the email filter waits for a pause in typing; any new filter returns to the first page
  useEffect(() => {
    const handle = window.setTimeout(() => {
      setEmail((current) => {
        const next = emailInput.trim();
        if (current !== next) setPage(0);
        return next;
      });
    }, 250);
    return () => window.clearTimeout(handle);
  }, [emailInput]);

  const params = {
    page: page + 1,
    ...(outcome ? { outcome } : {}),
    ...(email ? { email } : {}),
    ...(from ? { from } : {}),
    ...(to ? { to } : {}),
  };
  const { data, isFetching, error } = useQuery({
    queryKey: ["login-history", params],
    queryFn: () => loginHistoryApi.list(params),
    placeholderData: keepPreviousData,
  });

  const columns: Column<LoginHistoryEntry>[] = [
    { key: "time", header: "Time (IST)", render: (r) => <DateTimeText value={r.occurred_at} /> },
    { key: "email", header: "Email", render: (r) => r.email ?? "—" },
    {
      key: "outcome",
      header: "Outcome",
      render: (r) => <Chip size="small" color={OUTCOME_COLOR[r.outcome]} label={OUTCOME_LABEL[r.outcome]} />,
    },
    { key: "ip", header: "IP address", render: (r) => r.ip ?? "not recorded" },
    { key: "agent", header: "Browser", render: (r) => r.user_agent || "not recorded" },
  ];

  return (
    <Stack spacing={3}>
      <Typography variant="h2" component="h1">
        Login history
      </Typography>
      <Typography color="text.secondary">
        Successful sign-ins, failed attempts and sign-outs, newest first. Times are shown in IST.
      </Typography>
      <Stack direction={{ xs: "column", md: "row" }} spacing={2}>
        <TextField select size="small" label="Outcome" value={outcome} sx={{ minWidth: 180 }}
          onChange={(e) => { setOutcome(String(e.target.value)); setPage(0); }}>
          <MenuItem value="">All outcomes</MenuItem>
          <MenuItem value="SUCCESS">Signed in</MenuItem>
          <MenuItem value="FAILED">Failed attempt</MenuItem>
          <MenuItem value="SIGN_OUT">Signed out</MenuItem>
        </TextField>
        <TextField size="small" label="Email" value={emailInput} onChange={(e) => setEmailInput(e.target.value)} />
        <TextField size="small" label="From" type="date" value={from} InputLabelProps={{ shrink: true }}
          onChange={(e) => { setFrom(e.target.value); setPage(0); }} />
        <TextField size="small" label="To" type="date" value={to} InputLabelProps={{ shrink: true }}
          onChange={(e) => { setTo(e.target.value); setPage(0); }} />
      </Stack>
      <ApiErrorAlert error={error} />
      <DataTable
        caption="Login history"
        columns={columns}
        rows={data?.results ?? []}
        getRowId={(r) => r.id}
        loading={isFetching}
        total={data?.count ?? 0}
        page={page}
        onPageChange={setPage}
        emptyMessage="No sign-in events match these filters."
      />
    </Stack>
  );
}
