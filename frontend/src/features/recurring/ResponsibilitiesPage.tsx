import {
  Alert, Button, Chip, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, MenuItem, Stack,
  Table, TableBody, TableCell, TableHead, TableRow, TextField, Typography,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError } from "../../api/apiClient";
import { departmentsApi, responsibilitiesApi, tasksApi } from "../../api/endpoints";
import {
  PERM, TASK_PRIORITIES, type OwnerAssignmentResult, type OwnResponsibility, type Responsibility, type ResponsibilitySetupResult, type TaskPriority,
  type TodayGeneration,
} from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { formatBusinessDate } from "../../components/DateTimeText";
import { TASK_PRIORITY_LABEL } from "../tasks/labels";
import { OwnerPicker } from "./OwnerPicker";
import {
  AddScheduleDialog, emptySchedule, ScheduleFields, serverErrors, todayIST, toScheduleInput, validateSchedule,
  type ScheduleErrors, type ScheduleFormValue,
} from "./ScheduleFields";

/** "2 h", "1 h 30 min", "45 min" — a responsibility deadline (SLA) in words. */
function formatDeadline(minutes: number | null | undefined): string {
  if (!minutes) return "—";
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return [h ? `${h} h` : "", m ? `${m} min` : ""].filter(Boolean).join(" ");
}

/** Hours / minutes inputs -> total minutes; "" = no deadline; undefined = invalid. */
function deadlineFromInputs(hours: string, minutes: string): number | null | undefined {
  if (!hours.trim() && !minutes.trim()) return null;
  const h = hours.trim() ? Number(hours) : 0, m = minutes.trim() ? Number(minutes) : 0;
  if (!Number.isInteger(h) || !Number.isInteger(m) || h < 0 || m < 0 || m > 59) return undefined;
  return h * 60 + m > 0 ? h * 60 + m : undefined;
}

/** Responsibilities: recurring Operations duties and who owns them over time (Phase 5). The
 * owner on a business date receives that date's generated task; history is never rewritten. */
export function ResponsibilitiesPage() {
  const { hasPerm } = useAuth();
  const ownOnly = hasPerm(PERM.viewOwnResponsibilities) && !hasPerm(PERM.viewAllResponsibilities)
    && !hasPerm(PERM.manageAllResponsibilities) && !hasPerm(PERM.manageTeamResponsibilities);
  return ownOnly ? <OwnResponsibilitiesPage /> : <ManagedResponsibilitiesPage />;
}

/** Digital Marketing Executive / Relationship Manager: read-only list of the responsibilities
 * they currently own. No owner history, schedules, deadlines or management actions exist here
 * (the API refuses them too). */
function OwnResponsibilitiesPage() {
  const { data = [], isFetching, error } = useQuery({ queryKey: ["responsibilities", "own"], queryFn: responsibilitiesApi.listOwn });
  const columns: Column<OwnResponsibility>[] = [
    { key: "name", header: "Responsibility", render: (r) => <Stack><strong>{r.name}</strong><Typography variant="caption" color="text.secondary">{r.code}</Typography></Stack> },
    { key: "department", header: "Department", render: (r) => r.department.code },
    { key: "category", header: "Category", render: (r) => r.category.name },
    { key: "priority", header: "Priority", render: (r) => TASK_PRIORITY_LABEL[r.priority] },
    { key: "since", header: "Mine since", render: (r) => (r.my_effective_from ? formatBusinessDate(r.my_effective_from) : "—") },
  ];
  return (
    <Stack spacing={3}>
      <Typography variant="h2" component="h1">Responsibilities</Typography>
      <Typography color="text.secondary">The recurring duties currently assigned to you.</Typography>
      <ApiErrorAlert error={error} />
      <DataTable caption="Responsibilities" columns={columns} rows={data} getRowId={(r) => r.id} loading={isFetching}
        total={data.length} page={0} onPageChange={() => undefined} emptyMessage="No responsibilities are currently assigned to you." />
    </Stack>
  );
}


function ManagedResponsibilitiesPage() {
  const { hasPerm } = useAuth();

  const canManage =
    hasPerm(PERM.manageAllResponsibilities) ||
    hasPerm(PERM.manageTeamResponsibilities);

  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [ownerFilter, setOwnerFilter] = useState("");

  // The search runs on the server over the WHOLE allowed set (the list is not paged by the API),
  // so a name beyond the first 25 rows is found. Rows are paged here only for display.
  const {
    data = [],
    isFetching,
    error,
  } = useQuery({
    queryKey: ["responsibilities", { search, owner: ownerFilter }],
    queryFn: () => responsibilitiesApi.list({ ...(search ? { search } : {}), ...(ownerFilter ? { owner: ownerFilter } : {}) }),
    placeholderData: (previous) => previous,
  });
  // Dec 2026: the Owner filter lists every current owner (from the unfiltered list), and the chosen
  // owner is sent to the server together with the search, so both narrow the same result.
  const { data: everyone = [] } = useQuery({
    queryKey: ["responsibilities", "owner-options"],
    queryFn: () => responsibilitiesApi.list(),
  });
  const ownerOptions = [
    ...new Map(
      everyone.filter((r) => r.current_owner).map((r) => [r.current_owner!.employee.id, r.current_owner!.employee.full_name]),
    ).entries(),
  ].sort((a, b) => a[1].localeCompare(b[1]));

  const [departmentFilter, setDepartmentFilter] = useState("");
  const [page, setPage] = useState(0);

  // Applying a new search always returns to the first page; clearing restores the full set.
  useEffect(() => {
    const handle = window.setTimeout(() => {
      const next = searchInput.trim();
      setSearch((current) => {
        if (current !== next) setPage(0);
        return next;
      });
    }, 250);
    return () => window.clearTimeout(handle);
  }, [searchInput]);

  const pageSize = 25;

  const departmentOptions = [
    ...new Map(
      data.map((r) => [r.department.id, r.department])
    ).values(),
  ].sort((a, b) => a.code.localeCompare(b.code));

  const filteredData = departmentFilter
    ? data.filter(
      (r) => String(r.department.id) === departmentFilter
    )
    : data;

  const paginatedData = filteredData.slice(
    page * pageSize,
    (page + 1) * pageSize
  );

  const [editing, setEditing] = useState<Responsibility | "new" | null>(null);
  const [owning, setOwning] = useState<Responsibility | null>(null);
  const [history, setHistory] = useState<Responsibility | null>(null);
  const [scheduling, setScheduling] = useState<Responsibility | null>(null);
  const [archiving, setArchiving] = useState<Responsibility | null>(null);
  const [deleting, setDeleting] = useState<Responsibility | null>(null);
  const [ownerNotice, setOwnerNotice] = useState<Notice | null>(null);

  const columns: Column<Responsibility>[] = [
    {
      key: "name",
      header: "Responsibility",
      render: (r) => (
        <Stack>
          <strong>{r.name}</strong>
          <Typography variant="caption" color="text.secondary">
            {r.code}
          </Typography>
        </Stack>
      ),
    },
    {
      key: "department",
      header: "Department",
      render: (r) => r.department.code,
    },
    {
      key: "category",
      header: "Category",
      render: (r) => r.category.name,
    },
    {
      key: "owner",
      header: "Current owner",
      render: (r) =>
        r.current_owner
          ? r.current_owner.employee.full_name
          : <Chip size="small" color="warning" label="No owner" />,
    },
    {
      key: "since",
      header: "Effective from",
      render: (r) =>
        r.current_owner
          ? formatBusinessDate(r.current_owner.effective_from)
          : "—",
    },
    {
      key: "schedule",
      header: "Schedule",
      render: (r) =>
        r.active_schedule_count > 0
          ? `${r.active_schedule_count} active`
          : <Chip size="small" color="warning" label="No schedule" />,
    },
    {
      key: "deadline",
      header: "Deadline (SLA)",
      render: (r) => formatDeadline(r.deadline_minutes),
    },
    {
      key: "active",
      header: "Status",
      render: (r) => (
        <Chip
          size="small"
          label={r.deleted_at ? "Deleted" : r.is_active ? "Active" : "Archived"}
          color={r.is_active ? "success" : "default"}
        />
      ),
    },
    {
      key: "actions",
      header: "",
      render: (r) => (
        <Stack direction="row" spacing={1}>
          {r.is_active && r.can_manage && (
            <Button size="small" onClick={() => setEditing(r)}>
              Edit
            </Button>
          )}

          {r.is_active && r.can_manage_owner && (
            <Button size="small" onClick={() => setOwning(r)}>
              Change owner
            </Button>
          )}

          {r.is_active && r.can_manage && (
            <Button size="small" onClick={() => setScheduling(r)}>
              Add schedule
            </Button>
          )}

          {r.is_active && r.can_manage && (
            <Button
              size="small"
              color="warning"
              onClick={() => setArchiving(r)}
            >
              Deactivate
            </Button>
          )}

          {r.can_delete && (
            <Button size="small" color="error" onClick={() => setDeleting(r)}>
              Delete
            </Button>
          )}

          <Button size="small" onClick={() => setHistory(r)}>
            History
          </Button>
        </Stack>
      ),
    },
  ];

  return (
    <Stack spacing={3}>
      <Stack
        direction="row"
        sx={{
          justifyContent: "space-between",
          alignItems: "center",
        }}
      >
        <Typography variant="h2" component="h1">
          Responsibilities
        </Typography>

        {canManage && (
          <Button
            variant="contained"
            onClick={() => setEditing("new")}
          >
            Add responsibility
          </Button>
        )}
      </Stack>

      <Typography color="text.secondary">
        Regular duties generate their tasks automatically. The owner on
        each business date receives that day's task.
      </Typography>

      <TextField
        size="small"
        type="search"
        label="Search responsibility name"
        value={searchInput}
        onChange={(event) => setSearchInput(event.target.value)}
        slotProps={{ htmlInput: { "aria-label": "Search responsibility name" } }}
        sx={{ maxWidth: 320 }}
      />

      {departmentOptions.length > 1 && (
        <TextField
          select
          size="small"
          label="Filter by department"
          value={departmentFilter}
          onChange={(event) => {
            setDepartmentFilter(String(event.target.value));
            setPage(0);
          }}
          sx={{ maxWidth: 320 }}
        >
          <MenuItem value="">All departments</MenuItem>

          {departmentOptions.map((department) => (
            <MenuItem
              key={department.id}
              value={String(department.id)}
            >
              {department.code} — {department.name}
            </MenuItem>
          ))}
        </TextField>
      )}

      <TextField
        select
        size="small"
        label="Filter by owner"
        value={ownerFilter}
        onChange={(event) => {
          setOwnerFilter(String(event.target.value));
          setPage(0);
        }}
        sx={{ maxWidth: 320 }}
      >
        <MenuItem value="">All owners</MenuItem>
        {ownerOptions.map(([id, name]) => (
          <MenuItem key={id} value={String(id)}>
            {name}
          </MenuItem>
        ))}
      </TextField>

      <ApiErrorAlert error={error} />

      {ownerNotice && (
        <Alert
          severity={ownerNotice.severity}
          onClose={() => setOwnerNotice(null)}
        >
          {ownerNotice.text}
        </Alert>
      )}

      <DataTable
        caption="Responsibilities"
        columns={columns}
        rows={paginatedData}
        getRowId={(r) => r.id}
        loading={isFetching}
        total={filteredData.length}
        page={page}
        pageSize={pageSize}
        onPageChange={setPage}
        emptyMessage={search ? "No responsibility matches this search." : "No responsibilities yet."}
      />

      <ResponsibilityDialog
        value={editing}
        onClose={() => setEditing(null)}
        onCreated={(result) =>
          setOwnerNotice(setupOutcome(result))
        }
      />

      <OwnerDialog
        responsibility={owning}
        onClose={() => setOwning(null)}
        onAssigned={(result) =>
          setOwnerNotice(ownerOutcome(result))
        }
      />

      <DeactivateDialog
        responsibility={archiving}
        onClose={() => setArchiving(null)}
      />

      <DeleteDialog
        responsibility={deleting}
        onClose={() => setDeleting(null)}
      />

      <HistoryDialog
        responsibility={history}
        onClose={() => setHistory(null)}
      />

      <AddScheduleDialog
        responsibility={scheduling}
        onClose={() => setScheduling(null)}
      />
    </Stack>
  );
}


/** Add = Phase A setup (responsibility + optional owner + first schedule, saved together).
 * Edit = the existing responsibility fields (schedules and owners have their own actions). */
function ResponsibilityDialog({ value, onClose, onCreated }: {
  value: Responsibility | "new" | null; onClose: () => void; onCreated: (result: ResponsibilitySetupResult) => void;
}) {
  const qc = useQueryClient();
  const { hasPerm } = useAuth();
  const allowPast = hasPerm(PERM.manageSchedules);
  const open = value !== null;
  const existing = value && value !== "new" ? value : null;
  const { data: departments = [] } = useQuery({ queryKey: ["departments"], queryFn: departmentsApi.list, enabled: open });
  const { data: categories = [] } = useQuery({ queryKey: ["task-categories"], queryFn: tasksApi.categories, enabled: open });
  const { data: templates = [] } = useQuery({ queryKey: ["task-templates"], queryFn: tasksApi.templates, enabled: open });
  const [code, setCode] = useState(""); const [name, setName] = useState(""); const [description, setDescription] = useState("");
  const [department, setDepartment] = useState(""); const [category, setCategory] = useState("");
  // Locked rules A/B: only HR / Admin set an owner, and only from the responsibility's department.
  const canOwner = hasPerm(PERM.manageAllResponsibilities);
  const [priority, setPriority] = useState<TaskPriority>("MEDIUM");
  const [template, setTemplate] = useState("");
  const [owner, setOwner] = useState(""); const [ownerFrom, setOwnerFrom] = useState(todayIST());
  const [schedule, setSchedule] = useState<ScheduleFormValue>(emptySchedule());
  const [checked, setChecked] = useState(false);
  // Responsibility deadline (SLA): HR / Admin only; read-only for an Operations Manager.
  const canDeadline = existing ? !!existing.can_manage_deadline : hasPerm(PERM.manageAllResponsibilities);
  const initialDeadline = existing?.deadline_minutes ?? null;
  const [deadlineHours, setDeadlineHours] = useState(""); const [deadlineMinutes, setDeadlineMinutes] = useState("");
  useEffect(() => {
    if (!open) return;
    setCode(existing?.code ?? ""); setName(existing?.name ?? ""); setDescription(existing?.description ?? "");
    setDepartment(existing ? String(existing.department.id) : ""); setCategory(existing ? String(existing.category.id) : "");
    setPriority(existing?.priority ?? "MEDIUM");
    setTemplate(existing?.template ? String(existing.template.id) : "");
    setOwner(""); setOwnerFrom(todayIST()); setSchedule(emptySchedule()); setChecked(false);
    const d = existing?.deadline_minutes ?? null;
    setDeadlineHours(d ? String(Math.floor(d / 60)) : ""); setDeadlineMinutes(d ? String(d % 60) : "");
  }, [open, existing]);
  const deadline = deadlineFromInputs(deadlineHours, deadlineMinutes);
  // Sent only by HR / Admin and only when it changes (never for an Operations Manager).
  const deadlinePayload = canDeadline && deadline !== undefined && deadline !== initialDeadline ? { deadline_minutes: deadline } : {};
  const mutation = useMutation({
    mutationFn: () => existing
      ? responsibilitiesApi.update(existing.id, {
        version: existing.version, name, description, category: Number(category), priority,
        template: template ? Number(template) : null, ...deadlinePayload,
      })
      : responsibilitiesApi.setup({
        code, name, description, department: Number(department), category: Number(category), priority,
        ...(template ? { template: Number(template) } : {}),
        owner: owner ? { employee: Number(owner), effective_from: ownerFrom } : null,
        schedule: toScheduleInput(schedule), ...deadlinePayload,
      }),
    onSuccess: async (result) => {
      if (!existing) onCreated(result as ResponsibilitySetupResult);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["responsibilities"] }),
        qc.invalidateQueries({ queryKey: ["recurring-schedules"] }),
        qc.invalidateQueries({ queryKey: ["tasks"] }),
        qc.invalidateQueries({ queryKey: ["daily-activities"] }),
      ]);
      onClose();
    },
  });
  const apiError = mutation.error instanceof ApiError ? mutation.error : null;
  const fieldError = serverErrors(mutation.error);
  const scheduleErrors: ScheduleErrors = { ...serverErrors(mutation.error, "schedule"), ...(checked ? validateSchedule(schedule, allowPast) : {}) };
  const ownerErrors = serverErrors(mutation.error, "owner");
  const ownerFromProblem = checked && owner && (!ownerFrom || ownerFrom < todayIST()) ? "Ownership cannot start in the past." : undefined;
  const basicsMissing = !name.trim() || !category || (!existing && (!code.trim() || !department));
  const departmentTemplates = templates.filter((t) => !department || String(t.department.id) === department);

  const deadlineProblem = canDeadline && deadline === undefined ? "Enter whole hours and 0–59 minutes, more than 0 in total." : undefined;
  const save = () => {
    setChecked(true);
    if (basicsMissing || deadlineProblem) return;
    if (!existing && (Object.keys(validateSchedule(schedule, allowPast)).length > 0 || (owner && (!ownerFrom || ownerFrom < todayIST())))) return;
    mutation.mutate();
  };

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="responsibility-title">
      <DialogTitle id="responsibility-title">{existing ? "Edit responsibility" : "Add responsibility"}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ mt: 1 }}>
        {apiError && <Alert severity="error">{apiError.message}</Alert>}
        <TextField size="small" label="Code" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} disabled={!!existing}
          error={!!fieldError.code} helperText={fieldError.code} />
        <TextField size="small" label="Name" value={name} onChange={(e) => setName(e.target.value)} error={!!fieldError.name} helperText={fieldError.name} />
        <TextField size="small" label="Description / instructions" value={description} onChange={(e) => setDescription(e.target.value)} multiline minRows={1} />
        <TextField size="small" select label="Department" value={department} onChange={(e) => { setDepartment(String(e.target.value)); setTemplate(""); setOwner(""); }}
          disabled={!!existing} error={!!fieldError.department} helperText={fieldError.department}>
          {departments.map((d) => <MenuItem key={d.id} value={String(d.id)}>{d.code} — {d.name}</MenuItem>)}
        </TextField>
        <TextField size="small" select label="Category" value={category} onChange={(e) => setCategory(String(e.target.value))}
          error={!!fieldError.category} helperText={fieldError.category}>
          {categories.map((c) => <MenuItem key={c.id} value={String(c.id)}>{c.name}</MenuItem>)}
        </TextField>
        <TextField size="small" select label="Priority" value={priority} onChange={(e) => setPriority(e.target.value as TaskPriority)}>
          {TASK_PRIORITIES.map((p) => <MenuItem key={p} value={p}>{TASK_PRIORITY_LABEL[p]}</MenuItem>)}
        </TextField>
        <TextField size="small" select label="Task type" value={template} onChange={(e) => setTemplate(String(e.target.value))}
          error={!!fieldError.template} helperText={fieldError.template ?? "Sets the SLA (for example, within hours of login)."}>
          <MenuItem value="">None (priority SLA)</MenuItem>
          {departmentTemplates.map((t) => <MenuItem key={t.id} value={String(t.id)}>{t.name}</MenuItem>)}
        </TextField>
        <Typography variant="subtitle2" component="h3">Responsibility deadline (SLA)</Typography>
        <Stack component="fieldset" aria-label="Responsibility deadline (SLA)" spacing={1} sx={{ border: 0, p: 0, m: 0 }}>
          <Stack direction="row" spacing={2}>
            <TextField size="small" type="number" label="Deadline hours" value={deadlineHours} disabled={!canDeadline}
              onChange={(e) => setDeadlineHours(e.target.value)} inputProps={{ min: 0 }} sx={{ flex: 1 }} error={!!deadlineProblem} />
            <TextField size="small" type="number" label="Deadline minutes" value={deadlineMinutes} disabled={!canDeadline}
              onChange={(e) => setDeadlineMinutes(e.target.value)} inputProps={{ min: 0, max: 59 }} sx={{ flex: 1 }} error={!!deadlineProblem} />
          </Stack>
          <Typography variant="caption" color={deadlineProblem || fieldError.deadline_minutes ? "error" : "text.secondary"}>
            {deadlineProblem ?? fieldError.deadline_minutes ?? (canDeadline
              ? "Leave empty for no responsibility deadline. When set, generated tasks use it instead of the task type or priority SLA."
              : "Only HR or Admin can configure the responsibility deadline.")}
          </Typography>
        </Stack>
        {!existing && (
          <>
            <Typography variant="subtitle2" component="h3">Owner (optional)</Typography>
            {!canOwner ? (
              <Typography variant="caption" color="text.secondary">Only HR or Admin can assign the owner.</Typography>
            ) : (
              <Stack direction="row" spacing={2}>
                <OwnerPicker label="Owner" department={department || undefined} value={owner} onChange={setOwner} allowNone
                  enabled={open && !existing && canOwner} disabled={!department} error={ownerErrors.employee}
                  helperText={department ? "Employees of the chosen department." : "Choose the department first."} />
                <TextField size="small" label="Owner from" type="date" value={ownerFrom} onChange={(e) => setOwnerFrom(e.target.value)}
                  InputLabelProps={{ shrink: true }} inputProps={{ min: todayIST() }} disabled={!owner}
                  error={!!(ownerFromProblem ?? ownerErrors.effective_from)} helperText={ownerFromProblem ?? ownerErrors.effective_from} />
              </Stack>
            )}
            <Typography variant="subtitle2" component="h3">Schedule</Typography>
            <ScheduleFields value={schedule} onChange={setSchedule} errors={scheduleErrors} allowPast={allowPast} />
          </>
        )}
      </Stack></DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={basicsMissing || mutation.isPending} onClick={save}>Save</Button>
      </DialogActions>
    </Dialog>
  );
}

/** Change Set 1 (D6): deactivate (archive) through the existing update with its audit. Nothing is
 * deleted; it simply stops generating work. There is no reactivation in the UI. */
function DeactivateDialog({ responsibility, onClose }: { responsibility: Responsibility | null; onClose: () => void }) {
  const qc = useQueryClient();
  const mutation = useMutation({
    mutationFn: () => {
      const r = responsibility as Responsibility;
      return responsibilitiesApi.update(r.id, { version: r.version, is_active: false });
    },
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["responsibilities"] }),
        qc.invalidateQueries({ queryKey: ["recurring-schedules"] }),
      ]);
      onClose();
    },
  });
  useEffect(() => { if (responsibility) mutation.reset(); }, [responsibility]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Dialog open={responsibility !== null} onClose={onClose} fullWidth maxWidth="xs" aria-labelledby="deactivate-title">
      <DialogTitle id="deactivate-title">Deactivate {responsibility?.name}?</DialogTitle>
      <DialogContent>
        <Stack spacing={1.5}>
          <ApiErrorAlert error={mutation.error} />
          <DialogContentText>
            No new tasks will be generated. Its owners, schedules, generated tasks and history are kept.
          </DialogContentText>
          <DialogContentText>
            An archived responsibility can no longer be edited, given a new owner or a new schedule.
          </DialogContentText>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color="warning" disabled={mutation.isPending} onClick={() => mutation.mutate()}>Deactivate</Button>
      </DialogActions>
    </Dialog>
  );
}

/** Admin-only soft delete. The server enforces the role (403 otherwise); the button is only shown
 * when the server says `can_delete`. Nothing is removed: history, tasks and KPIs are kept. */
function DeleteDialog({ responsibility, onClose }: { responsibility: Responsibility | null; onClose: () => void }) {
  const qc = useQueryClient();
  const mutation = useMutation({
    mutationFn: () => responsibilitiesApi.remove((responsibility as Responsibility).id),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["responsibilities"] }),
        qc.invalidateQueries({ queryKey: ["recurring-schedules"] }),
      ]);
      onClose();
    },
  });
  useEffect(() => { if (responsibility) mutation.reset(); }, [responsibility]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <Dialog open={responsibility !== null} onClose={onClose} fullWidth maxWidth="xs" aria-labelledby="delete-title">
      <DialogTitle id="delete-title">Delete {responsibility?.name}?</DialogTitle>
      <DialogContent>
        <Stack spacing={1.5}>
          <ApiErrorAlert error={mutation.error} />
          <DialogContentText>
            It leaves the active list and no further tasks are generated.
          </DialogContentText>
          <DialogContentText>
            Existing assignments, generated tasks, completed work, SLA history, comments, evidence and KPI history are kept.
          </DialogContentText>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color="error" disabled={mutation.isPending} onClick={() => mutation.mutate()}>Delete</Button>
      </DialogActions>
    </Dialog>
  );
}

type Notice = { severity: "success" | "warning"; text: string };

const NOT_GENERATED: Partial<Record<TodayGeneration["result"], string>> = {
  skipped: "was skipped", missed: "was missed", failed: "could not be generated",
  task_deleted: "was deleted", // generated earlier, then deleted; never regenerated (see detail)
};

/** Today's generation outcome in words, exactly as the server reported it (never assumed). */
function generationParts(outcomes: TodayGeneration[]): { parts: string[]; warn: boolean } {
  const parts: string[] = [];
  let warn = false;
  if (outcomes.some((g) => g.result === "generated" || g.result === "recovered")) parts.push("Today's task was generated for them now.");
  for (const g of outcomes) {
    const what = NOT_GENERATED[g.result];
    if (what) {
      warn = true;
      parts.push(`Today's task ${what}${g.detail ? `: ${g.detail}` : "."} See the schedule's occurrences.`);
    }
  }
  return { parts, warn };
}

export function ownerOutcome(result: OwnerAssignmentResult): Notice {
  const parts = [`${result.employee.full_name} is the owner from ${formatBusinessDate(result.effective_from)}.`];
  const moved = result.transferred_tasks ?? [];
  if (moved.length === 1) parts.push(`Today's open task ${moved[0].reference} moved to them, keeping its deadline and history.`);
  if (moved.length > 1) parts.push(`Today's open tasks ${moved.map((t) => t.reference).join(", ")} moved to them, keeping their deadlines and history.`);
  const generation = generationParts(result.today_generation ?? []);
  return { severity: generation.warn ? "warning" : "success", text: [...parts, ...generation.parts].join(" ") };
}

export function setupOutcome(result: ResponsibilitySetupResult): Notice | null {
  const generation = generationParts(result.today_generation ?? []);
  if (generation.parts.length === 0) return null;
  return { severity: generation.warn ? "warning" : "success", text: [`${result.name} was set up.`, ...generation.parts].join(" ") };
}

function OwnerDialog({ responsibility, onClose, onAssigned }: {
  responsibility: Responsibility | null; onClose: () => void; onAssigned: (result: OwnerAssignmentResult) => void;
}) {
  const qc = useQueryClient();
  const open = responsibility !== null;
  const department = responsibility?.department.id;
  const [employee, setEmployee] = useState(""); const [from, setFrom] = useState(""); const [note, setNote] = useState("");
  const [lastDay, setLastDay] = useState("");
  useEffect(() => { if (open) { setEmployee(""); setFrom(""); setNote(""); setLastDay(""); } }, [open]);
  const done = async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["responsibilities"] }),
      // Today's task may have moved or been generated.
      qc.invalidateQueries({ queryKey: ["tasks"] }),
      qc.invalidateQueries({ queryKey: ["daily-activities"] }),
    ]);
    onClose();
  };
  const assign = useMutation({
    mutationFn: () => responsibilitiesApi.assignOwner((responsibility as Responsibility).id, { employee: Number(employee), effective_from: from, note }),
    onSuccess: async (result) => { onAssigned(result); await done(); },
  });
  const end = useMutation({
    mutationFn: () => responsibilitiesApi.endOwnership((responsibility as Responsibility).id, { last_day: lastDay, note }),
    onSuccess: done,
  });
  const apiError = [assign.error, end.error].find((e) => e instanceof ApiError) as ApiError | undefined;
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="owner-title">
      <DialogTitle id="owner-title">Owner of {responsibility?.name}</DialogTitle>
      <DialogContent><Stack spacing={2} sx={{ mt: 1 }}>
        {apiError && <Alert severity="error">{apiError.message}</Alert>}
        <Typography variant="body2">
          Current owner: {responsibility?.current_owner ? responsibility.current_owner.employee.full_name : "nobody"}.
          The owner must be from {responsibility?.department.code}. If the new owner starts today, today's open task moves to them with its
          deadline and history; completed tasks and other days stay as they are.
        </Typography>
        <OwnerPicker label="New owner" department={department} value={employee} onChange={setEmployee} enabled={open}
          helperText={`Employees of ${responsibility?.department.code ?? "the department"}.`} />
        <TextField size="small" label="Owner from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} InputLabelProps={{ shrink: true }} />
        <TextField size="small" label="Note" value={note} onChange={(e) => setNote(e.target.value)} />
        {responsibility?.current_owner && (
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <TextField size="small" label="Or end current ownership after" type="date" value={lastDay} onChange={(e) => setLastDay(e.target.value)} InputLabelProps={{ shrink: true }} />
            <Button disabled={!lastDay || end.isPending} onClick={() => end.mutate()}>End ownership</Button>
          </Stack>
        )}
      </Stack></DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" disabled={!employee || !from || assign.isPending} onClick={() => assign.mutate()}>Assign owner</Button>
      </DialogActions>
    </Dialog>
  );
}

function HistoryDialog({ responsibility, onClose }: { responsibility: Responsibility | null; onClose: () => void }) {
  const open = responsibility !== null;
  const { data = [] } = useQuery({
    queryKey: ["responsibility-owners", responsibility?.id], queryFn: () => responsibilitiesApi.owners((responsibility as Responsibility).id), enabled: open,
  });
  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="history-title">
      <DialogTitle id="history-title">Ownership history — {responsibility?.name}</DialogTitle>
      <DialogContent>
        {data.length === 0 ? <Typography>No owner has been assigned yet.</Typography> : (
          <Table size="small" aria-label="Ownership history">
            <TableHead><TableRow><TableCell>Owner</TableCell><TableCell>From</TableCell><TableCell>To</TableCell><TableCell>Note</TableCell></TableRow></TableHead>
            <TableBody>
              {data.map((row) => (
                <TableRow key={row.id}>
                  <TableCell>{row.employee.full_name}</TableCell>
                  <TableCell>{formatBusinessDate(row.effective_from)}</TableCell>
                  <TableCell>{row.superseded_at ? "corrected (replaced the same day)" : row.effective_to ? formatBusinessDate(row.effective_to) : "current"}</TableCell>
                  <TableCell>{row.note || "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </DialogContent>
      <DialogActions><Button onClick={onClose}>Close</Button></DialogActions>
    </Dialog>
  );
}
