/** The row actions of one policy / leave-year version, by status and permission:
 * DRAFT -> Edit, Activate, Discard; ACTIVE -> End-date (only until it has an end date; the server
 * allows one), Retire; any -> View history.
 * Write buttons exist only for the matching write permission (a convenience: the server enforces). */
import { Button, Stack, Typography } from "@mui/material";
import { useState } from "react";

import { leaveApi, type Kind, type VersionStatus } from "./api";
import { ReasonDialog } from "./LifecycleDialogs";

type Dialog = "activate" | "discard" | "end" | "retire" | null;

export function VersionActions({ kind, id, version, status, effectiveTo = null, endHint, canEdit, canActivate, activationBlocked = false, onEdit, onHistory }: {
  kind: Kind; id: number; version: number; status: VersionStatus; effectiveTo?: string | null;
  /** Leave years only: the boundary rule and the day it implies, shown in the End-date dialog. */
  endHint?: string;
  canEdit: boolean; canActivate: boolean; activationBlocked?: boolean; onEdit: () => void; onHistory: () => void;
}) {
  const [open, setOpen] = useState<Dialog>(null);
  const close = () => setOpen(null);
  const what = kind === "policies" ? "policy" : "leave year";
  const name = `version ${version}`;
  return (
    <Stack direction="row" spacing={0.5} useFlexGap sx={{ flexWrap: "wrap" }}>
      {status === "DRAFT" && canEdit && <Button size="small" onClick={onEdit} aria-label={`Edit ${name}`}>Edit</Button>}
      {status === "DRAFT" && canActivate && !activationBlocked && <Button size="small" onClick={() => setOpen("activate")} aria-label={`Activate ${name}`}>Activate</Button>}
      {status === "DRAFT" && canActivate && activationBlocked && (
        <>
          <Button size="small" disabled aria-label={`Activate ${name}`}>Activate</Button>
          <Typography variant="caption" color="text.secondary" component="div">
            A different authorised user must activate this version: you prepared or edited it.
          </Typography>
        </>
      )}
      {status === "DRAFT" && canEdit && <Button size="small" color="error" onClick={() => setOpen("discard")} aria-label={`Discard ${name}`}>Discard</Button>}
      {status === "ACTIVE" && effectiveTo && (
        <Typography variant="caption" color="text.secondary" component="div">
          Already end-dated: last effective day {effectiveTo}.
        </Typography>
      )}
      {status === "ACTIVE" && canActivate && !effectiveTo && <Button size="small" onClick={() => setOpen("end")} aria-label={`End-date ${name}`}>End-date</Button>}
      {status === "ACTIVE" && canActivate && <Button size="small" color="warning" onClick={() => setOpen("retire")} aria-label={`Retire ${name}`}>Retire</Button>}
      <Button size="small" onClick={onHistory} aria-label={`View history of ${name}`}>View history</Button>

      {open === "activate" && (
        <ReasonDialog open title={`Activate ${what} version ${version}`} confirmLabel="Activate" onClose={close}
          intro="Activation locks the values. The server refuses it while anything is still not configured, or if the dates overlap another active version."
          run={(reason) => leaveApi.activate(kind, id, reason)} />
      )}
      {open === "discard" && (
        <ReasonDialog open title={`Discard draft version ${version}`} confirmLabel="Discard draft" color="error" onClose={close}
          intro="Only a draft can be discarded. This cannot be undone."
          run={(reason) => leaveApi.discard(kind, id, reason)} />
      )}
      {open === "end" && (
        <ReasonDialog open withDate title={`End-date ${what} version ${version}`} confirmLabel="Set end date" onClose={close} intro={endHint}
          run={(reason, date) => leaveApi.endDate(kind, id, date, reason)} />
      )}
      {open === "retire" && (
        <ReasonDialog open title={`Retire ${what} version ${version}`} confirmLabel="Retire" color="warning" onClose={close}
          intro="A retired version is closed for good; it is never edited or reopened."
          run={(reason) => leaveApi.retire(kind, id, reason)} />
      )}
    </Stack>
  );
}
