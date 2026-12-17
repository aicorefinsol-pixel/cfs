import { MenuItem, Stack, TextField } from "@mui/material";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError } from "../../api/apiClient";
import { employeesApi } from "../../api/endpoints";
import type { Employee } from "../../api/types";

/** The API pages employees (25 by default, at most 200 per page). */
export const OWNER_PAGE_SIZE = 200;
const MAX_PAGES = 50; // a safety stop: 10,000 employees in one department

/** Every ACTIVE employee of `department` matching `search`, read page by page until the API has
 * no next page (duplicates across pages are dropped). The server still decides who may be the
 * owner: it scopes the list to what the user may see, and refuses an owner from another
 * department or a user without the owner permission when the owner is saved. */
export interface DepartmentEmployees { people: Employee[]; truncated: boolean; }

export async function fetchDepartmentEmployees(
  department: number | string, search: string, signal?: AbortSignal,
): Promise<DepartmentEmployees> {
  const found = new Map<number, Employee>();
  for (let page = 1; page <= MAX_PAGES; page += 1) {
    if (signal?.aborted) break; // a newer search replaced this one: stop reading its pages
    const data = await employeesApi.list({
      department, is_active: true, page, page_size: OWNER_PAGE_SIZE, ...(search ? { search } : {}),
    });
    for (const employee of data.results) if (!found.has(employee.id)) found.set(employee.id, employee);
    if (!data.next) return { people: [...found.values()], truncated: false };
  }
  return { people: [...found.values()], truncated: true };
}

/** `value` once it has been stable for `ms`, tied to `scope`: a term typed for an earlier scope
 * (another department) is never used for the current one, not even for one render. */
function useDebounced(value: string, scope: unknown, ms = 300): string {
  const [debounced, setDebounced] = useState({ value, scope });
  useEffect(() => {
    const timer = setTimeout(() => setDebounced({ value, scope }), ms);
    return () => clearTimeout(timer);
  }, [value, scope, ms]);
  return debounced.scope === scope ? debounced.value : "";
}

interface Props {
  department: number | string | undefined;
  value: string;
  onChange: (employeeId: string) => void;
  label: string;
  enabled?: boolean;
  /** Offer "No owner yet" (the owner is optional in the setup form). */
  allowNone?: boolean;
  disabled?: boolean;
  error?: string;
  /** Shown under the list when there is nothing more specific to say. */
  helperText?: string;
}

/** Owner picker: searchable, and it lists every eligible employee, not only the first API page. */
export function OwnerPicker({ department, value, onChange, label, enabled = true, allowNone, disabled, error, helperText }: Props) {
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Employee | null>(null);
  const term = useDebounced(search.trim(), department);
  useEffect(() => { setSearch(""); setSelected(null); }, [department]);
  const ready = enabled && !!department;
  const { data, isFetching, error: loadError } = useQuery({
    queryKey: ["owner-candidates", { department, search: term }],
    queryFn: ({ signal }) => fetchDepartmentEmployees(department as number | string, term, signal),
    enabled: ready,
  });
  const people = data?.people ?? [];
  // Keep the chosen person in the list when a later search would hide them.
  const options = selected && value === String(selected.id) && !people.some((p) => p.id === selected.id)
    ? [selected, ...people] : people;
  const loadProblem = loadError
    ? `Could not load employees: ${loadError instanceof ApiError ? loadError.message : "try again."}` : undefined;
  const status = !department ? helperText
    : isFetching && !data ? "Loading employees…"
      : people.length === 0 ? (term ? `No active employee of this department matches "${term}".` : "This department has no active employees.")
        : data?.truncated ? `Showing the first ${people.length} active employees. Search to find others.`
          : `${people.length} active employee${people.length === 1 ? "" : "s"}${term ? ` matching "${term}"` : ""}. ${helperText ?? ""}`.trim();
  return (
    <Stack spacing={1} sx={{ flex: 1 }}>
      <TextField size="small" label="Search employees" value={search} onChange={(e) => setSearch(e.target.value)}
        disabled={disabled || !department} placeholder="Name, email or employee code" />
      <TextField size="small" select label={label} value={options.some((p) => String(p.id) === value) || value === "" ? value : ""}
        onChange={(e) => {
          const id = String(e.target.value);
          setSelected(options.find((p) => String(p.id) === id) ?? null);
          onChange(id);
        }}
        disabled={disabled} error={!!error || !!loadProblem} helperText={error ?? loadProblem ?? status}>
        {allowNone && <MenuItem value="">No owner yet</MenuItem>}
        {options.map((p) => <MenuItem key={p.id} value={String(p.id)}>{p.full_name} ({p.department.code})</MenuItem>)}
      </TextField>
    </Stack>
  );
}
