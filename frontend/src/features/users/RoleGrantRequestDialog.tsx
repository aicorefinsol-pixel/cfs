import {
  Alert,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";

import type { User } from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { applyApiFieldErrors } from "../../components/formErrors";
import { ROLE_GRANT_KEY, roleGrantApi } from "./roleGrantApi";

interface Props {
  user: User | null; // null = closed
  onClose: () => void;
}

interface FormValues { reason: string; }

/** Asks for Insurance Manager access for one user. Nothing is granted until a different Admin
 * approves and the grant is executed. */
export function RoleGrantRequestDialog({ user, onClose }: Props) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<unknown>(null);
  const [submitted, setSubmitted] = useState(false);
  const {
    register,
    handleSubmit,
    reset,
    setError: setFieldError,
    formState: { errors },
  } = useForm<FormValues>({ defaultValues: { reason: "" } });

  useEffect(() => {
    if (!user) return;
    setError(null);
    setSubmitted(false);
    reset({ reason: "" });
  }, [user, reset]);

  const mutation = useMutation({
    mutationFn: (values: FormValues) => roleGrantApi.create({ user: user!.id, reason: values.reason.trim() }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: [ROLE_GRANT_KEY] });
      setSubmitted(true);
    },
    onError: (err) => {
      if (!applyApiFieldErrors(err, setFieldError, ["reason"] as const)) setError(err);
    },
  });

  const onSubmit = handleSubmit((values) => {
    setError(null);
    mutation.mutate(values);
  });

  return (
    <Dialog open={!!user} onClose={onClose} fullWidth maxWidth="sm" aria-labelledby="role-grant-request-title">
      <form noValidate onSubmit={onSubmit}>
        <DialogTitle id="role-grant-request-title">Request Insurance Manager access</DialogTitle>
        <DialogContent>
          {submitted ? (
            <Alert severity="success" sx={{ mt: 1 }}>
              Request submitted for {user?.full_name || user?.email}. Nothing is granted yet: a second Admin must
              approve it, and then the grant must be executed.
            </Alert>
          ) : (
            <>
              <ApiErrorAlert error={error} />
              <Stack spacing={2} sx={{ pt: 1 }}>
                <Stack>
                  <Typography variant="body2" color="text.secondary">Employee</Typography>
                  <Typography>{user?.full_name || "—"}</Typography>
                  <Typography variant="body2">{user?.email}</Typography>
                </Stack>
                <Stack>
                  <Typography variant="body2" color="text.secondary">Role requested</Typography>
                  <Typography>Insurance Manager</Typography>
                </Stack>
                <TextField
                  label="Business reason"
                  multiline
                  minRows={3}
                  error={!!errors.reason}
                  helperText={errors.reason?.message ?? "Why does this person need Insurance Manager access?"}
                  {...register("reason", {
                    validate: (v) => v.trim().length > 0 || "Enter the business reason.",
                  })}
                />
                <Alert severity="info">
                  Submitting this request does not grant anything. A different Admin must approve it, and the
                  grant must then be executed.
                </Alert>
              </Stack>
            </>
          )}
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2 }}>
          {submitted ? (
            <Button variant="contained" onClick={onClose}>Close</Button>
          ) : (
            <>
              <Button onClick={onClose}>Cancel</Button>
              <Button type="submit" variant="contained" disabled={mutation.isPending}>
                Submit request
              </Button>
            </>
          )}
        </DialogActions>
      </form>
    </Dialog>
  );
}
