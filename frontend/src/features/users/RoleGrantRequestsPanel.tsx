import {
  Alert,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  MenuItem,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError } from "../../api/apiClient";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import {
  ROLE_GRANT_KEY,
  ROLE_GRANT_STATUS_COLOR,
  ROLE_GRANT_STATUS_LABEL,
  roleGrantApi,
  type RoleGrantRequest,
  type RoleGrantStatus,
} from "./roleGrantApi";

const STATUSES: RoleGrantStatus[] = ["PENDING", "APPROVED", "REJECTED", "EXECUTED"];

export function RoleGrantStatusChip({ status }: { status: RoleGrantStatus }) {
  return <Chip size="small" color={ROLE_GRANT_STATUS_COLOR[status]} label={ROLE_GRANT_STATUS_LABEL[status]} />;
}

/** The "Insurance Manager access requests" list (Users page tab). */
export function RoleGrantRequestsPanel() {
  const [status, setStatus] = useState<RoleGrantStatus>("PENDING");
  const [page, setPage] = useState(0);
  const [openId, setOpenId] = useState<number | null>(null);

  const params = { status, page: page + 1 };
  const { data, isFetching, error } = useQuery({
    queryKey: [ROLE_GRANT_KEY, params],
    queryFn: () => roleGrantApi.list(params),
    placeholderData: keepPreviousData,
  });

  const columns: Column<RoleGrantRequest>[] = [
    {
      key: "employee",
      header: "Employee",
      render: (r) => (
        <Stack>
          <Typography variant="body2">{r.target.full_name}</Typography>
          <Typography variant="caption" color="text.secondary">{r.target.email}</Typography>
        </Stack>
      ),
    },
    { key: "role", header: "Requested role", render: (r) => r.requested_role },
    { key: "reason", header: "Reason", render: (r) => r.reason },
    { key: "by", header: "Requested by", render: (r) => r.requested_by.full_name },
    { key: "date", header: "Requested on", render: (r) => <DateTimeText value={r.created_at} /> },
    { key: "status", header: "Status", render: (r) => <RoleGrantStatusChip status={r.status} /> },
    {
      key: "actions",
      header: "",
      render: (r) => (
        <Button size="small" onClick={() => setOpenId(r.id)} aria-label={`View request for ${r.target.full_name}`}>
          View
        </Button>
      ),
    },
  ];

  return (
    <Stack spacing={2}>
      <TextField
        select
        label="Request status"
        value={status}
        onChange={(e) => {
          setStatus(e.target.value as RoleGrantStatus);
          setPage(0);
        }}
        sx={{ maxWidth: 280 }}
      >
        {STATUSES.map((s) => (
          <MenuItem key={s} value={s}>{ROLE_GRANT_STATUS_LABEL[s]}</MenuItem>
        ))}
      </TextField>
      {error ? <Alert severity="error" role="alert">{errorText(error)}</Alert> : null}
      <DataTable
        caption="Insurance Manager access requests"
        columns={columns}
        rows={data?.results ?? []}
        getRowId={(r) => r.id}
        loading={isFetching}
        total={data?.count ?? 0}
        page={page}
        onPageChange={setPage}
        emptyMessage="No requests with this status."
      />
      <RoleGrantRequestDetailDialog id={openId} onClose={() => setOpenId(null)} />
    </Stack>
  );
}

function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 409) return "This request changed; reloaded. Check the latest state and try again.";
    if (err.status === 404) return "This request is no longer available.";
    return err.message;
  }
  return "Something went wrong. Try again.";
}

const EVENT_LABEL = { REQUESTED: "Requested", APPROVED: "Approved", REJECTED: "Rejected", EXECUTED: "Executed" } as const;

function RoleGrantRequestDetailDialog({ id, onClose }: { id: number | null; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [note, setNote] = useState("");
  const [confirmExecute, setConfirmExecute] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);

  useEffect(() => {
    setNote("");
    setConfirmExecute(false);
    setActionError(null);
  }, [id]);

  const detailKey = [ROLE_GRANT_KEY, "detail", id];
  const { data: request, error: loadError } = useQuery({
    queryKey: detailKey,
    queryFn: () => roleGrantApi.get(id!),
    enabled: id !== null,
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: [ROLE_GRANT_KEY] });
    queryClient.invalidateQueries({ queryKey: ["users"] });
  };

  const mutation = useMutation({
    mutationFn: (action: "approve" | "reject" | "execute") => {
      if (action === "approve") return roleGrantApi.approve(id!, note.trim());
      if (action === "reject") return roleGrantApi.reject(id!, note.trim());
      return roleGrantApi.execute(id!);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(detailKey, updated);
      setActionError(null);
      setNote("");
      setConfirmExecute(false);
      refresh();
    },
    onError: (err) => {
      setActionError(err);
      setConfirmExecute(false);
      // Stale (409), refused (403) or gone (404): reload what the server now says.
      refresh();
    },
  });

  const name = request?.target.full_name ?? "";

  return (
    <>
      <Dialog open={id !== null} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="role-grant-detail-title">
        <DialogTitle id="role-grant-detail-title">Insurance Manager access request</DialogTitle>
        <DialogContent>
          {loadError ? <Alert severity="error" role="alert">{errorText(loadError)}</Alert> : null}
          {actionError ? <Alert severity="error" role="alert" sx={{ mb: 2 }}>{errorText(actionError)}</Alert> : null}
          {request && (
            <Stack spacing={2} sx={{ pt: 1 }}>
              <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                <RoleGrantStatusChip status={request.status} />
              </Stack>
              <Field label="Employee" value={`${request.target.full_name} (${request.target.email})`} />
              {request.target.department && <Field label="Department" value={request.target.department} />}
              <Field label="Role requested" value={request.requested_role} />
              <Field label="Business reason" value={request.reason} />
              <Field label="Requested by" value={request.requested_by.full_name} />
              {request.decision_note && <Field label="Decision note" value={request.decision_note} />}

              <Stack>
                <Typography variant="subtitle2" component="h3">History</Typography>
                <Stack component="ol" spacing={1} sx={{ m: 0, pl: 2.5 }} aria-label="Request history">
                  {request.history.map((h, i) => (
                    <li key={`${h.event}-${i}`}>
                      <Typography variant="body2">
                        {EVENT_LABEL[h.event]} by {h.actor.full_name} on <DateTimeText value={h.at} />
                      </Typography>
                      {h.note && <Typography variant="body2" color="text.secondary">{h.note}</Typography>}
                    </li>
                  ))}
                </Stack>
              </Stack>

              {(request.can_approve || request.can_reject) && (
                <TextField
                  label="Decision note"
                  multiline
                  minRows={2}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  helperText="Optional when approving. Required to reject."
                />
              )}
              {request.status === "PENDING" && !request.can_approve && !request.can_reject && (
                <Alert severity="info">A different Admin must decide this request.</Alert>
              )}
              {request.status === "APPROVED" && !request.can_execute && (
                <Alert severity="info">Approved. The grant has not been executed yet.</Alert>
              )}
              {request.status === "EXECUTED" && (
                <Alert severity="success">Insurance Manager has been granted.</Alert>
              )}
            </Stack>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={onClose}>Close</Button>
          {request?.can_reject && (
            <Button color="error" disabled={!note.trim() || mutation.isPending} onClick={() => mutation.mutate("reject")}>
              Reject
            </Button>
          )}
          {request?.can_approve && (
            <Button variant="contained" disabled={mutation.isPending} onClick={() => mutation.mutate("approve")}>
              Approve
            </Button>
          )}
          {request?.can_execute && (
            <Button variant="contained" disabled={mutation.isPending} onClick={() => setConfirmExecute(true)}>
              Execute grant
            </Button>
          )}
        </DialogActions>
      </Dialog>
      <Dialog open={confirmExecute} onClose={() => setConfirmExecute(false)} aria-labelledby="role-grant-confirm-title">
        <DialogTitle id="role-grant-confirm-title">Grant Insurance Manager to {name}?</DialogTitle>
        <DialogContent>
          <Typography>This gives {name} the Insurance Manager role now.</Typography>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          <Button onClick={() => setConfirmExecute(false)}>Cancel</Button>
          <Button variant="contained" disabled={mutation.isPending} onClick={() => mutation.mutate("execute")}>
            Confirm grant
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <Stack>
      <Typography variant="body2" color="text.secondary">{label}</Typography>
      <Typography sx={{ whiteSpace: "pre-wrap" }}>{value}</Typography>
    </Stack>
  );
}
