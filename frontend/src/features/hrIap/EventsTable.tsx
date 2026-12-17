import { Chip, Table, TableBody, TableCell, TableHead, TableRow, Button } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { Link as RouterLink } from "react-router-dom";

import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { hrIapApi } from "./api";
import { STATUS_LABEL, type IapEvent } from "./types";

export function EvidenceFlag({ event }: { event: IapEvent }) {
  if (event.status !== "HELD") return null;
  return (
    <Chip size="small" color={event.evidence_overdue ? "error" : "warning"}
      label={event.evidence_overdue ? "Evidence overdue" : `Evidence missing: ${event.evidence_missing.length || "submit"}`} />
  );
}

export function EventsTable({ readOnly = false }: { readOnly?: boolean }) {
  const q = useQuery({ queryKey: ["hriap-events"], queryFn: () => hrIapApi.events() });
  return (
    <>
      <ApiErrorAlert error={q.error} />
      <Table size="small" aria-label="IAP events">
        <TableHead>
          <TableRow>
            <TableCell>Organisation</TableCell><TableCell>Date</TableCell><TableCell>Status</TableCell>
            <TableCell>Applied minimum</TableCell><TableCell>Attendees</TableCell><TableCell>H05 credit</TableCell><TableCell />
          </TableRow>
        </TableHead>
        <TableBody>
          {(q.data ?? []).map((e) => (
            <TableRow key={e.id}>
              <TableCell>{e.org_name}{readOnly ? ` (${e.hr_owner})` : ""}</TableCell>
              <TableCell>{e.actual_date ?? e.event_date ?? "—"}</TableCell>
              <TableCell>{STATUS_LABEL[e.status]} <EvidenceFlag event={e} /></TableCell>
              <TableCell>{e.min_attendees_applied ?? "—"}</TableCell>
              <TableCell>{e.actual_attendees ?? "—"}</TableCell>
              <TableCell>{e.h05_credit ?? "—"}</TableCell>
              <TableCell><Button size="small" component={RouterLink} to={`/hr-iap/events/${e.id}`}>Open</Button></TableCell>
            </TableRow>
          ))}
          {q.data?.length === 0 && <TableRow><TableCell colSpan={7}>No IAP events yet.</TableCell></TableRow>}
        </TableBody>
      </Table>
    </>
  );
}
