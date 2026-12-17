/** The "Responsible employee" field of the client, policy and prospect forms.
 * Owner rule: an ordinary Insurance user may assign a record only to themselves, so the server
 * defaults the field to the caller and answers 400 for any other id. Only the Insurance Manager
 * (insurance/access renewal_manager) may choose another employee. */
import { MenuItem, TextField } from "@mui/material";

import type { InsuranceEmployee } from "../../api/types";
import { responsibleOptionLabel } from "./clientPolicyLabels";
import { useResponsibleOptions } from "./queries";
import { useRenewalManager } from "./renewalQueries";

export function useCanChooseResponsible(): boolean {
  return useRenewalManager().data === true;
}

/** Create requests never carry the field unless a manager picked someone: the server then
 * assigns the caller. Edit requests only carry it when it changed (see each form's diff). */
export function withoutResponsible<T extends { responsible_employee?: number | null }>(input: T, keep: boolean): T {
  if (keep && input.responsible_employee) return input;
  const { responsible_employee: _omit, ...rest } = input;
  void _omit;
  return rest as T;
}

export function ResponsibleEmployeeField({ value, onChange, error, current, creating }: {
  value: string; onChange: (value: string) => void; error?: string;
  /** The record's present responsible employee, kept in the list even if not offered. */
  current?: InsuranceEmployee | null; creating: boolean;
}) {
  const people = useResponsibleOptions();
  const manager = useCanChooseResponsible();
  const offered = people.data ?? [];

  if (!manager) {
    const shown = current?.full_name ?? offered[0]?.full_name ?? "You";
    return (
      <TextField size="small" label="Responsible employee" value={shown} disabled error={!!error}
        helperText={error ?? (creating ? "New records are assigned to you." : "Only an Insurance Manager can change this.")} />
    );
  }
  const rows = current && !offered.some((p) => p.id === current.id) ? [...offered, current] : offered;
  return (
    <TextField select size="small" label="Responsible employee" value={value} error={!!error}
      helperText={error ?? (creating ? "Leave on \"Me\" to assign it to yourself." : "Optional.")}
      onChange={(e) => onChange(e.target.value)} disabled={people.isLoading}>
      <MenuItem value="">{creating ? "Me" : "None"}</MenuItem>
      {rows.map((p) => <MenuItem key={p.id} value={String(p.id)}>{responsibleOptionLabel(p, offered)}</MenuItem>)}
    </TextField>
  );
}
