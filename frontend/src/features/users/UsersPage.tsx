import { Button, Chip, MenuItem, Stack, Tab, Tabs, TextField, Typography } from "@mui/material";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { departmentsApi, usersApi } from "../../api/endpoints";
import { ASSIGNABLE_ROLE_NAMES, PERM, type User } from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DataTable, type Column } from "../../components/DataTable";
import { DateTimeText } from "../../components/DateTimeText";
import { RoleGrantRequestDialog } from "./RoleGrantRequestDialog";
import { RoleGrantRequestsPanel } from "./RoleGrantRequestsPanel";
import { SetPasswordDialog } from "./SetPasswordDialog";
import { UserFormDialog } from "./UserFormDialog";

export function UsersPage() {
  const { hasPerm } = useAuth();
  // Insurance Manager access requests are for Admins who manage users (same gate as this page).
  const canRequestAccess = hasPerm(PERM.manageUsers);
  const [tab, setTab] = useState<"users" | "requests">("users");
  const [requestUser, setRequestUser] = useState<User | null>(null);
  const [page, setPage] = useState(0);
  const [search, setSearch] = useState("");
  const [role, setRole] = useState("");
  const [status, setStatus] = useState("");
  const [department, setDepartment] = useState("");
  const [dialog, setDialog] = useState<{ open: boolean; user: User | null }>({ open: false, user: null });
  const [passwordUser, setPasswordUser] = useState<User | null>(null);

  const params = { page: page + 1, search, role, is_active: status, department };
  const { data: departments = [] } = useQuery({ queryKey: ["departments"], queryFn: departmentsApi.list });
  const { data, isFetching, error } = useQuery({
    queryKey: ["users", params],
    queryFn: () => usersApi.list(params),
    placeholderData: keepPreviousData,
  });

  const columns: Column<User>[] = [
    { key: "name", header: "Name", render: (u) => u.full_name || "—" },
    { key: "email", header: "Email", render: (u) => u.email },
    {
      key: "roles",
      header: "Roles",
      render: (u) => (
        <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap" }}>
          {u.roles.map((r) => (
            <Chip key={r} label={r} size="small" />
          ))}
        </Stack>
      ),
    },
    { key: "department", header: "Department", render: (u) => u.department?.name ?? "—" },
    {
      key: "status",
      header: "Status",
      render: (u) => (u.is_active ? "Active" : "Deactivated"),
    },
    { key: "last_login", header: "Last sign-in", render: (u) => <DateTimeText value={u.last_login} /> },
    {
      key: "actions",
      header: "",
      render: (u) => (
        <Stack direction="row" spacing={1}>
          <Button size="small" onClick={() => setDialog({ open: true, user: u })}>
            Edit
          </Button>
          {canRequestAccess && !u.roles.includes("Insurance Manager") && (
            <Button size="small" onClick={() => setRequestUser(u)} aria-label={`Request Insurance Manager access for ${u.full_name || u.email}`}>
              Request Insurance Manager access
            </Button>
          )}
        </Stack>
      ),
    },
  ];

  const resetPage = <T,>(setter: (value: T) => void) => (value: T) => {
    setter(value);
    setPage(0);
  };

  return (
    <Stack spacing={3}>
      <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between" }}>
        <Typography variant="h2" component="h1">
          Users
        </Typography>
        <Button variant="contained" onClick={() => setDialog({ open: true, user: null })}>
          Add user
        </Button>
      </Stack>

      {canRequestAccess && (
        <Tabs value={tab} onChange={(_, v: "users" | "requests") => setTab(v)} aria-label="Users sections">
          <Tab value="users" label="Users" />
          <Tab value="requests" label="Insurance Manager access requests" />
        </Tabs>
      )}

      {canRequestAccess && tab === "requests" ? (
        <RoleGrantRequestsPanel />
      ) : (
      <>
      <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
        <TextField
          label="Search name or email"
          value={search}
          onChange={(e) => resetPage(setSearch)(e.target.value)}
        />
        <TextField select label="Role" value={role} onChange={(e) => resetPage(setRole)(e.target.value)}>
          <MenuItem value="">All roles</MenuItem>
          {ASSIGNABLE_ROLE_NAMES.map((r) => (
            <MenuItem key={r} value={r}>
              {r}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          select
          label="Department"
          value={department}
          onChange={(e) => resetPage(setDepartment)(e.target.value)}
          sx={{ minWidth: 180 }}
        >
          <MenuItem value="">All departments</MenuItem>
          {departments.map((d) => (
            <MenuItem key={d.code} value={d.code}>
              {d.name}
            </MenuItem>
          ))}
        </TextField>
        <TextField select label="Status" value={status} onChange={(e) => resetPage(setStatus)(e.target.value)}>
          <MenuItem value="">All</MenuItem>
          <MenuItem value="true">Active</MenuItem>
          <MenuItem value="false">Deactivated</MenuItem>
        </TextField>
      </Stack>

      <ApiErrorAlert error={error} />
      <DataTable
        caption="Users"
        columns={columns}
        rows={data?.results ?? []}
        getRowId={(u) => u.id}
        loading={isFetching}
        total={data?.count ?? 0}
        page={page}
        onPageChange={setPage}
        emptyMessage="No users match these filters."
      />
      </>
      )}

      <UserFormDialog
        open={dialog.open}
        user={dialog.user}
        onClose={() => setDialog({ open: false, user: null })}
        onSetPassword={(u) => setPasswordUser(u)}
      />
      {canRequestAccess && <RoleGrantRequestDialog user={requestUser} onClose={() => setRequestUser(null)} />}
      <SetPasswordDialog user={passwordUser} onClose={() => setPasswordUser(null)} />
    </Stack>
  );
}
