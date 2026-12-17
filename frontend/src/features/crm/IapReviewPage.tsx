import { Alert, Box, Button, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "../../api/apiClient";
import { crmApi } from "../../api/endpoints";
import type { IapDecision, IapReviewSessionRow } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";

const fieldErr = (e: unknown, f: string) => (e instanceof ApiError ? e.fields?.[f]?.join(" ") : undefined);

/** N5 (27 Oct 2026): HR verifies or rejects the evidence of each IAP session, once. A rejection
 * needs a reason; the RM may then file one correction. Whether a decision changes the R12 count
 * is a server setting; nobody decides a session on their own IAP (the server refuses it). */
export function IapReviewPage() {
  const qc = useQueryClient();
  const [state, setState] = useState<"pending" | "decided">("pending");
  const [page, setPage] = useState(0);
  const list = useQuery({ queryKey: ["crm-iap-review", state, page], queryFn: () => crmApi.iapReview(state, page + 1) });
  const [open, setOpen] = useState<{ row: IapReviewSessionRow; decision: IapDecision } | null>(null);
  const [reason, setReason] = useState("");
  const decide = useMutation({
    mutationFn: () => crmApi.decideIapSession(open!.row.id, open!.decision, reason),
    onSuccess: async () => {
      setOpen(null);
      await qc.invalidateQueries({ queryKey: ["crm-iap-review"] });
    },
  });
  const start = (row: IapReviewSessionRow, decision: IapDecision) => { decide.reset(); setReason(""); setOpen({ row, decision }); };

  const columns: Column<IapReviewSessionRow>[] = [
    { key: "company", header: "IAP", render: (r) => r.company },
    { key: "rm", header: "RM", render: (r) => r.rm_name },
    { key: "held_on", header: "Held on", render: (r) => r.held_on },
    { key: "attendees", header: "Attendees", render: (r) => r.attendee_count },
    { key: "evidence", header: "Evidence", render: (r) => `Attendance: ${r.attendance_evidence_ref} · Lead list: ${r.lead_list_evidence_ref}` },
    { key: "filed_at", header: "Filed", render: (r) => <DateTimeText value={r.filed_at} /> },
    { key: "correction", header: "", render: (r) => (r.corrects ? <Chip size="small" variant="outlined" label="Correction" /> : null) },
    state === "pending"
      ? { key: "actions", header: "", render: (r) => (
          <Stack direction="row" spacing={1}>
            <Button size="small" onClick={() => start(r, "VERIFIED")}>Verify</Button>
            <Button size="small" color="error" onClick={() => start(r, "REJECTED")}>Reject</Button>
          </Stack>) }
      : { key: "decision", header: "Decision", render: (r) => (
          <span>{r.decision === "VERIFIED" ? "Verified" : `Rejected: ${r.decision_reason ?? ""}`}{r.corrected_by ? " · corrected" : ""}</span>) },
  ];

  const rejecting = open?.decision === "REJECTED";
  return (
    <Stack spacing={2}>
      <Box>
        <Typography variant="h2" component="h1">IAP verification</Typography>
        <Typography color="text.secondary">Check each session's attendance and lead-list evidence. A rejection needs a reason; the RM can then file one correction.</Typography>
      </Box>
      <Tabs value={state} onChange={(_e, v) => { setState(v); setPage(0); }} aria-label="IAP verification state">
        <Tab value="pending" label="To verify" />
        <Tab value="decided" label="Decided" />
      </Tabs>
      {list.isError && <ApiErrorAlert error={list.error} />}
      {!list.isLoading && !list.isError && (list.data?.results ?? []).length === 0 && (
        <Alert severity="info">{state === "pending" ? "No IAP sessions are waiting for verification." : "No decisions yet."}</Alert>
      )}
      {(list.data?.results ?? []).length > 0 && (
        <DataTable caption="IAP sessions" columns={columns} rows={list.data?.results ?? []} getRowId={(r) => r.id}
          loading={list.isFetching} total={list.data?.count ?? 0} page={page} onPageChange={setPage} emptyMessage="" />
      )}
      <Dialog open={!!open} onClose={() => setOpen(null)} fullWidth maxWidth="sm">
        <DialogTitle>{rejecting ? "Reject" : "Verify"} the session of {open?.row.company} on {open?.row.held_on}</DialogTitle>
        <DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
          <Typography variant="body2">{open?.row.attendee_count} attendees · Attendance: {open?.row.attendance_evidence_ref} · Lead list: {open?.row.lead_list_evidence_ref}</Typography>
          {rejecting && (
            <TextField label="Reason for rejecting" required multiline value={reason} onChange={(e) => setReason(e.target.value)}
              error={!!fieldErr(decide.error, "reason")} helperText={fieldErr(decide.error, "reason") ?? "The RM sees this reason."} />
          )}
          <Typography variant="body2" color="text.secondary">A decision is final; it cannot be changed later.</Typography>
          <ApiErrorAlert error={decide.error instanceof ApiError && decide.error.fields?.reason ? null : decide.error} />
        </Stack></DialogContent>
        <DialogActions>
          <Button onClick={() => setOpen(null)}>Cancel</Button>
          <Button variant="contained" color={rejecting ? "error" : "primary"} disabled={decide.isPending || (rejecting && !reason.trim())} onClick={() => decide.mutate()}>
            {rejecting ? "Reject session" : "Verify session"}
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
