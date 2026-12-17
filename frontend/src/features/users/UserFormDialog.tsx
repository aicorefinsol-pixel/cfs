import {
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  FormGroup,
  FormHelperText,
  FormLabel,
  MenuItem,
  Stack,
  Switch,
  TextField,
} from "@mui/material";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Controller, useForm } from "react-hook-form";

import { departmentsApi, usersApi } from "../../api/endpoints";
import {
  ASSIGNABLE_ROLE_NAMES,
  RETIRED_ROLE_NAMES,
  type RoleName,
  type User,
  type UserUpdateInput,
} from "../../api/types";
import { useAuth } from "../../app/AuthProvider";
import { ME_QUERY_KEY } from "../../app/queryClient";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { applyApiFieldErrors } from "../../components/formErrors";

interface FormValues {
  email: string;
  first_name: string;
  last_name: string;
  roles: RoleName[];
  password: string;
  is_active: boolean;
  /** Department id as text ("" = none). Stored on the linked employee record by the server. */
  department: string;
}

const API_FIELDS = ["email", "first_name", "last_name", "roles", "password", "is_active", "department"] as const;

interface Props {
  open: boolean;
  user?: User | null; // absent = create
  onClose: () => void;
  onSetPassword?: (user: User) => void;
}

const normalise = (email: string) => email.trim().toLowerCase();

function emailChanged(email: string, user: User): boolean {
  return normalise(email) !== normalise(user.email);
}

const departmentOf = (user?: User | null) => (user?.department ? String(user.department.id) : "");

/** Edit sends the email and the department only when they really changed (the server
 * normalises and checks both; nobody may change their own department). */
function editPayload(values: FormValues, user: User): UserUpdateInput {
  const departmentChanged = values.department !== "" && values.department !== departmentOf(user);
  return {
    ...(emailChanged(values.email, user) ? { email: values.email.trim() } : {}),
    first_name: values.first_name,
    last_name: values.last_name,
    roles: values.roles,
    is_active: values.is_active,
    ...(departmentChanged ? { department: Number(values.department) } : {}),
  };
}

export function UserFormDialog({ open, user, onClose, onSetPassword }: Props) {
  const isEdit = !!user;
  const { user: me } = useAuth();
  const queryClient = useQueryClient();
  const [error, setError] = useState<unknown>(null);
  const { data: departments = [] } = useQuery({ queryKey: ["departments"], queryFn: departmentsApi.list, enabled: open });
  // A login without an employee record has no department to change (link one on Employees).
  const departmentLocked = isEdit && !user?.employee_id;
  // Nobody changes their own department (the server refuses it: department_change_not_allowed).
  const ownDepartment = isEdit && !!me && user?.id === me.id;
  const {
    register,
    control,
    handleSubmit,
    reset,
    setError: setFieldError,
    formState: { errors },
  } = useForm<FormValues>({
    defaultValues: { email: "", first_name: "", last_name: "", roles: [], password: "", is_active: true, department: "" },
  });

  // Load the selected user (or blank values) each time the dialog opens.
  useEffect(() => {
    if (!open) return;
    setError(null);
    reset({
      email: user?.email ?? "",
      first_name: user?.first_name ?? "",
      last_name: user?.last_name ?? "",
      roles: user?.roles ?? [],
      password: "",
      is_active: user?.is_active ?? true,
      department: departmentOf(user),
    });
  }, [open, user, reset]);

  const mutation = useMutation({
    mutationFn: (values: FormValues) =>
      isEdit
        ? usersApi.update(user!.id, editPayload(values, user!))
        : usersApi.create({
            email: values.email,
            first_name: values.first_name,
            last_name: values.last_name,
            roles: values.roles,
            password: values.password,
            ...(values.department ? { department: Number(values.department) } : {}),
          }),
    onSuccess: (_saved, values) => {
      queryClient.invalidateQueries({ queryKey: ["users"] });
      if (values.department !== departmentOf(user)) {
        queryClient.invalidateQueries({ queryKey: ["employees"] });
      }
      if (isEdit && emailChanged(values.email, user!)) {
        // The linked employee record follows the new email, and the signed-in user may be the
        // one edited: reload both.
        queryClient.invalidateQueries({ queryKey: ["employees"] });
        queryClient.invalidateQueries({ queryKey: ME_QUERY_KEY });
      }
      onClose();
    },
    onError: (err) => {
      if (!applyApiFieldErrors(err, setFieldError, API_FIELDS)) setError(err);
    },
  });

  const onSubmit = handleSubmit((values) => {
    setError(null);
    mutation.mutate(values);
  });

  return (
    <Dialog open={open} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="user-dialog-title">
      <form noValidate onSubmit={onSubmit}>
        <DialogTitle id="user-dialog-title">{isEdit ? "Edit user" : "Add user"}</DialogTitle>
        <DialogContent>
          <ApiErrorAlert error={error} />
          <Stack spacing={2} sx={{ pt: 1 }}>
            <TextField
              label="Email"
              type="email"
              error={!!errors.email}
              helperText={errors.email?.message ?? (isEdit ? "This is the sign-in email. The linked employee record changes with it." : undefined)}
              {...register("email", { required: "Enter an email address." })}
            />
            <Stack direction={{ xs: "column", sm: "row" }} spacing={2}>
              <TextField
                label="First name"
                error={!!errors.first_name}
                helperText={errors.first_name?.message}
                {...register("first_name")}
              />
              <TextField
                label="Last name"
                error={!!errors.last_name}
                helperText={errors.last_name?.message}
                {...register("last_name")}
              />
            </Stack>
            <Controller
              name="department"
              control={control}
              rules={{
                validate: (value, all) =>
                  !value || isEdit || !!(all.first_name.trim() || all.last_name.trim()) ||
                  "Enter a name: the employee record needs one.",
              }}
              render={({ field }) => (
                <TextField
                  select
                  label="Department"
                  // Until the list arrives, show the blank option rather than an unknown value.
                  value={departments.some((d) => String(d.id) === field.value) ? field.value : ""}
                  onChange={(e) => field.onChange(e.target.value)}
                  disabled={departmentLocked || ownDepartment}
                  error={!!errors.department}
                  helperText={
                    errors.department?.message ??
                    (departmentLocked
                      ? "No employee record is linked to this login. Link one on the Employees page first."
                      : ownDepartment
                        ? "You cannot change your own department; another administrator can."
                        : isEdit
                        ? "Moves the linked employee record. Access follows the department."
                        : "Optional. Creates the employee record in this department.")
                  }
                >
                  <MenuItem value="">{isEdit ? "—" : "No department"}</MenuItem>
                  {departments.map((d) => (
                    <MenuItem key={d.id} value={String(d.id)}>
                      {d.code} — {d.name}
                    </MenuItem>
                  ))}
                </TextField>
              )}
            />
            <Controller
              name="roles"
              control={control}
              render={({ field }) => (
                <FormControl error={!!errors.roles} component="fieldset">
                  <FormLabel component="legend">Roles</FormLabel>
                  <FormGroup row>
                    {[
                      ...ASSIGNABLE_ROLE_NAMES,
                      // Boss is retired: never offered. An old account that still holds it shows the
                      // role (history), disabled, so nothing is hidden and nothing can add it.
                      ...RETIRED_ROLE_NAMES.filter((role) => !!user?.roles.includes(role)),
                    ].filter(
                      // Insurance Manager is granted only through the request workflow: never offered
                      // for adding, but shown (and removable) when the user already holds it.
                      (role) => role !== "Insurance Manager" || !!user?.roles.includes(role),
                    ).map((role) => (
                      <FormControlLabel
                        key={role}
                        label={role === "Boss" ? "Boss (retired)" : role}
                        // The retired role can no longer be granted or removed here (the server refuses it).
                        disabled={(RETIRED_ROLE_NAMES as readonly string[]).includes(role)}
                        control={
                          <Checkbox
                            checked={field.value.includes(role)}
                            onChange={(event) =>
                              field.onChange(
                                event.target.checked
                                  ? [...field.value, role]
                                  : field.value.filter((r) => r !== role),
                              )
                            }
                          />
                        }
                      />
                    ))}
                  </FormGroup>
                  <FormHelperText>
                    To give someone Insurance Manager, use "Request Insurance Manager access" on the Users page: a
                    second Admin must approve it.
                  </FormHelperText>
                  {errors.roles && <FormHelperText>{errors.roles.message}</FormHelperText>}
                </FormControl>
              )}
            />
            {!isEdit && (
              <TextField
                label="Password"
                type="password"
                autoComplete="new-password"
                error={!!errors.password}
                helperText={errors.password?.message ?? "Share it with the person securely."}
                {...register("password", { required: "Enter a password." })}
              />
            )}
            {isEdit && (
              <Controller
                name="is_active"
                control={control}
                render={({ field }) => (
                  <FormControlLabel
                    label={field.value ? "Active: can sign in" : "Deactivated: cannot sign in"}
                    control={
                      <Switch checked={field.value} onChange={(e) => field.onChange(e.target.checked)} />
                    }
                  />
                )}
              />
            )}
          </Stack>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          {isEdit && onSetPassword && (
            <Button onClick={() => onSetPassword(user!)} sx={{ mr: "auto" }}>
              Set password
            </Button>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="contained" disabled={mutation.isPending}>
            {isEdit ? "Save changes" : "Add user"}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
