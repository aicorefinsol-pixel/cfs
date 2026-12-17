
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Divider,
  Link,
  MenuItem,
  Paper,
  Stack,
  TextField,
  Typography,
} from "@mui/material";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link as RouterLink, useParams } from "react-router-dom";

import { ApiError } from "../../api/apiClient";
import type {
  InsuranceContact,
  InsuranceContactInput,
  InsuranceContactMode,
  InsuranceContactOutcome,
  ProspectDetail,
  ProspectEvent,
  ProspectStatus,
} from "../../api/types";
import { ApiErrorAlert } from "../../components/ApiErrorAlert";
import { DateTimeText } from "../../components/DateTimeText";
import { ConvertProspectDialog } from "./ConvertProspectDialog";
import { ProspectFormDialog } from "./ProspectFormDialog";
import { ProspectStatusChip } from "./ProspectStatusChip";
import { PROSPECT_FIELD_LABEL, PROSPECT_STATUS_LABEL, formatPremium } from "./labels";
import {
  useCreateProspectContact,
  useProspect,
  useProspectContacts,
  useProspectHistory,
} from "./queries";

const CONTACT_MODES: { value: InsuranceContactMode; label: string }[] = [
  { value: "CALL", label: "Call" },
  { value: "MEETING", label: "Meeting" },
  { value: "EMAIL", label: "Email" },
  { value: "WHATSAPP", label: "WhatsApp" },
  { value: "OTHER", label: "Other" },
];

const CONTACT_OUTCOMES: { value: InsuranceContactOutcome; label: string }[] = [
  { value: "CONNECTED", label: "Connected" },
  { value: "NO_ANSWER", label: "No answer" },
  { value: "INTERESTED", label: "Interested" },
  { value: "CALLBACK_REQUIRED", label: "Callback required" },
  { value: "NOT_INTERESTED", label: "Not interested" },
  { value: "OTHER", label: "Other" },
];

function localDateTimeValue(date = new Date()): string {
  const offset = date.getTimezoneOffset() * 60_000;
  return new Date(date.getTime() - offset).toISOString().slice(0, 16);
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Box
      sx={{
        display: "grid",
        gridTemplateColumns: { xs: "1fr", sm: "200px 1fr" },
        gap: 1,
        py: 0.75,
      }}
    >
      <Typography component="dt" variant="body2" color="text.secondary">
        {label}
      </Typography>
      <Typography
        component="dd"
        variant="body2"
        sx={{ m: 0, whiteSpace: "pre-wrap" }}
      >
        {children}
      </Typography>
    </Box>
  );
}

const show = (value: unknown, field: string): string => {
  if (value === null || value === undefined || value === "") return "—";
  if (field === "estimated_premium") return formatPremium(String(value));
  if (field === "status") {
    return PROSPECT_STATUS_LABEL[value as ProspectStatus] ?? String(value);
  }
  return String(value);
};

function EventLine({ event }: { event: ProspectEvent }) {
  let body: ReactNode;

  if (event.kind === "CREATED") {
    body = (
      <>
        Created with status <strong>{show(event.new_status, "status")}</strong>.
      </>
    );
  } else if (event.kind === "STATUS_CHANGED") {
    body = (
      <>
        Status changed from{" "}
        <strong>{show(event.old_status, "status")}</strong> to{" "}
        <strong>{show(event.new_status, "status")}</strong>.
      </>
    );
  } else {
    const fields = Object.entries(event.changes.fields ?? {}).filter(
      ([field]) => field !== "estimated_premium_input",
    );

    body = (
      <>
        Details updated:
        <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
          {fields.map(([field, change]) => (
            <li key={field}>
              {PROSPECT_FIELD_LABEL[field] ?? field}: {show(change.old, field)} →{" "}
              {show(change.new, field)}
            </li>
          ))}
        </Box>
      </>
    );
  }

  return (
    <Box component="li" sx={{ py: 1 }}>
      <Typography variant="body2" component="div">
        {body}
      </Typography>

      {Array.isArray(event.changes.duplicate_confirmed) &&
        event.changes.duplicate_confirmed.length > 0 ? (
        <>
          <div>Duplicate confirmed:</div>
          <div>{event.changes.duplicate_confirmed.join(", ")}</div>
        </>
      ) : null}

      <Typography variant="caption" color="text.secondary">
        {event.actor_name ?? "System"} ·{" "}
        <DateTimeText value={event.created_at} />
      </Typography>
    </Box>
  );
}

function Details({ p }: { p: ProspectDetail }) {
  return (
    <Box component="dl" sx={{ m: 0 }}>
      <Row label="Serial number">{p.serial}</Row>
      <Row label="Insurance type">
        {p.insurance_type.label}
        {p.insurance_type_details ? `: ${p.insurance_type_details}` : ""}
      </Row>
      <Row label="Sourced by">
        {p.source_category.label}
        {p.source_details ? `: ${p.source_details}` : ""}
      </Row>
      <Row label="Source employee">{p.source_employee?.full_name ?? "—"}</Row>
      <Row label="Estimated premium">
        {formatPremium(p.estimated_premium)}
        {p.estimated_premium_input &&
          p.estimated_premium_input !== p.estimated_premium
          ? ` (entered as "${p.estimated_premium_input}")`
          : ""}
      </Row>
      <Row label="Responsible employee">
        {p.responsible_employee
          ? `${p.responsible_employee.full_name}${p.responsible_employee.is_active ? "" : " (inactive)"
          }`
          : "—"}
      </Row>
      <Row label="Initial remarks">{p.initial_remarks || "—"}</Row>
      <Row label="Created">
        {p.created_by_name ?? "—"} · <DateTimeText value={p.created_at} />
      </Row>
      <Row label="Last updated">
        {p.updated_by_name ?? "—"} · <DateTimeText value={p.updated_at} />
      </Row>
    </Box>
  );
}

function ContactLine({ contact }: { contact: InsuranceContact }) {
  return (
    <Box component="li" sx={{ py: 1.5 }}>
      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={0.5}
        sx={{ justifyContent: "space-between" }}
      >
        <Typography variant="subtitle2">
          {contact.mode_label} · {contact.outcome_label}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          <DateTimeText value={contact.contacted_at} />
        </Typography>
      </Stack>

      <Typography
        variant="body2"
        sx={{ whiteSpace: "pre-wrap", mt: 0.5 }}
      >
        {contact.notes || "No notes added."}
      </Typography>

      {contact.next_followup_at && (
        <Typography
          variant="body2"
          color="primary.main"
          sx={{ mt: 0.5 }}
        >
          Next follow-up:{" "}
          <DateTimeText value={contact.next_followup_at} />
        </Typography>
      )}

      <Typography
        variant="caption"
        color="text.secondary"
        display="block"
        sx={{ mt: 0.5 }}
      >
        Logged by {contact.logged_by_name ?? "Unknown"} · Created{" "}
        <DateTimeText value={contact.created_at} />
      </Typography>

      <Divider sx={{ mt: 1.5 }} />
    </Box>
  );
}

function ContactLog({ prospectId }: { prospectId: number }) {
  const contacts = useProspectContacts(prospectId);
  const createContact = useCreateProspectContact(prospectId);

  const [contactedAt, setContactedAt] = useState(() =>
    localDateTimeValue(),
  );
  const [mode, setMode] = useState<InsuranceContactMode>("CALL");
  const [outcome, setOutcome] =
    useState<InsuranceContactOutcome>("CONNECTED");
  const [notes, setNotes] = useState("");
  const [nextFollowupAt, setNextFollowupAt] = useState("");

  const [validationError, setValidationError] = useState("");

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setValidationError("");

    if (!contactedAt) {
      setValidationError("Contact date and time is required.");
      return;
    }

    if (nextFollowupAt && nextFollowupAt < contactedAt) {
      setValidationError(
        "Follow-up date/time cannot be earlier than the contact date/time.",
      );
      return;
    }

    const input: InsuranceContactInput = {
      contacted_at: new Date(contactedAt).toISOString(),
      mode,
      outcome,
      notes: notes.trim(),
      next_followup_at: nextFollowupAt
        ? new Date(nextFollowupAt).toISOString()
        : null,
    };

    try {
      await createContact.mutateAsync(input);
      setContactedAt(localDateTimeValue());
      setMode("CALL");
      setOutcome("CONNECTED");
      setNotes("");
      setNextFollowupAt("");
    } catch {
      // React Query mutation state displays the API error below.
    }
  }

  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h3" component="h2" sx={{ mb: 1 }}>
        Contact Log
      </Typography>

      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        Record calls, meetings, emails and follow-ups for this prospect.
        Saved entries are kept as history.
      </Typography>

      <Box component="form" onSubmit={handleSubmit}>
        <Stack spacing={2}>
          <TextField
            label="Contact date and time"
            type="datetime-local"
            value={contactedAt}
            onChange={(event) => setContactedAt(event.target.value)}
            required
            fullWidth
            InputLabelProps={{ shrink: true }}
          />

          <TextField
            select
            label="Contact mode"
            value={mode}
            onChange={(event) =>
              setMode(event.target.value as InsuranceContactMode)
            }
            required
            fullWidth
          >
            {CONTACT_MODES.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            select
            label="Outcome"
            value={outcome}
            onChange={(event) =>
              setOutcome(event.target.value as InsuranceContactOutcome)
            }
            required
            fullWidth
          >
            {CONTACT_OUTCOMES.map((option) => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </TextField>

          <TextField
            label="Notes"
            value={notes}
            onChange={(event) => setNotes(event.target.value)}
            placeholder="What was discussed? What did the prospect say?"
            multiline
            minRows={3}
            fullWidth
          />

          <TextField
            label="Next follow-up date and time (optional)"
            type="datetime-local"
            value={nextFollowupAt}
            onChange={(event) => setNextFollowupAt(event.target.value)}
            fullWidth
            InputLabelProps={{ shrink: true }}
          />

          {validationError && (
            <Alert severity="warning">{validationError}</Alert>
          )}

          {createContact.isError && (
            <ApiErrorAlert error={createContact.error} />
          )}

          <Box>
            <Button
              type="submit"
              variant="contained"
              disabled={createContact.isPending}
            >
              {createContact.isPending ? (
                <>
                  <CircularProgress size={18} color="inherit" sx={{ mr: 1 }} />
                  Saving contact…
                </>
              ) : (
                "Save contact"
              )}
            </Button>
          </Box>
        </Stack>
      </Box>

      <Divider sx={{ my: 3 }} />

      <Typography variant="h3" component="h3" sx={{ mb: 1 }}>
        Previous contacts
      </Typography>

      {contacts.isLoading && (
        <CircularProgress size={22} aria-label="Loading contacts" />
      )}

      {contacts.isError && <ApiErrorAlert error={contacts.error} />}

      {contacts.data && contacts.data.length === 0 && (
        <Typography variant="body2" color="text.secondary">
          No contacts logged yet.
        </Typography>
      )}

      {contacts.data && contacts.data.length > 0 && (
        <Box component="ol" aria-label="Contact history" sx={{ m: 0, pl: 2.5 }}>
          {[...contacts.data]
            .reverse()
            .map((contact) => (
              <ContactLine key={contact.id} contact={contact} />
            ))}
        </Box>
      )}
    </Paper>
  );
}

export function ProspectDetailPage() {
  const id = Number(useParams().id);
  const prospect = useProspect(id);
  const history = useProspectHistory(id);
  const [editing, setEditing] = useState(false);
  const [converting, setConverting] = useState(false);

  if (prospect.isLoading) {
    return (
      <Box sx={{ display: "grid", placeItems: "center", minHeight: "30vh" }}>
        <CircularProgress aria-label="Loading" />
      </Box>
    );
  }

  if (prospect.isError || !prospect.data) {
    const notFound =
      prospect.error instanceof ApiError && prospect.error.status === 404;

    return (
      <Stack spacing={2}>
        {notFound ? (
          <Alert severity="info">This prospect does not exist.</Alert>
        ) : (
          <ApiErrorAlert error={prospect.error} />
        )}
        <Button
          component={RouterLink}
          to="/insurance/prospects"
          sx={{ alignSelf: "flex-start" }}
        >
          Back to prospects
        </Button>
      </Stack>
    );
  }

  const p = prospect.data;

  return (
    <Stack spacing={2}>
      <Button
        component={RouterLink}
        to="/insurance/prospects"
        size="small"
        sx={{ alignSelf: "flex-start" }}
      >
        ← All prospects
      </Button>

      <Stack
        direction={{ xs: "column", sm: "row" }}
        spacing={1}
        sx={{
          justifyContent: "space-between",
          alignItems: { sm: "center" },
        }}
      >
        <Stack
          direction="row"
          spacing={1.5}
          sx={{ alignItems: "center", flexWrap: "wrap" }}
        >
          <Typography variant="h2" component="h1">
            {p.serial} · {p.name}
          </Typography>
          <ProspectStatusChip status={p.status} />
        </Stack>

        <Stack direction="row" spacing={1}>
          {!p.is_converted && (
            <Button variant="outlined" onClick={() => setConverting(true)}>
              Convert to client
            </Button>
          )}
          <Button variant="contained" onClick={() => setEditing(true)}>
            Edit prospect
          </Button>
        </Stack>
      </Stack>

      {p.is_converted && p.conversion && (
        <Alert severity="success" role="status">
          Converted to a client on <DateTimeText value={p.conversion.converted_at} /> (policy{" "}
          {p.conversion.policy.policy_number}, issued {p.conversion.policy_issued_on}).{" "}
          <Link component={RouterLink} to={`/insurance/clients/${p.conversion.client.id}`}>
            Open client
          </Link>
          . Sourced by {p.conversion.source_employee?.full_name ?? "—"}; processed by{" "}
          {p.conversion.processing_employee?.full_name ?? "—"}.
        </Alert>
      )}

      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>
          Details
        </Typography>
        <Details p={p} />
      </Paper>

      <ContactLog prospectId={id} />

      <Paper sx={{ p: 2 }}>
        <Typography variant="h3" component="h2" sx={{ mb: 1 }}>
          History
        </Typography>
        <Typography
          variant="body2"
          color="text.secondary"
          sx={{ mb: 1 }}
        >
          Every change is kept. Status changes show the old and new status,
          who changed it and when.
        </Typography>
        <Divider />

        {history.isLoading && (
          <CircularProgress
            size={20}
            aria-label="Loading history"
            sx={{ mt: 2 }}
          />
        )}

        {history.isError && <ApiErrorAlert error={history.error} />}

        {history.data && (
          <Box
            component="ol"
            aria-label="Prospect history"
            sx={{ m: 0, pl: 2.5 }}
          >
            {[...history.data]
              .reverse()
              .map((event) => (
                <EventLine key={event.id} event={event} />
              ))}
          </Box>
        )}
      </Paper>

      {converting && (
        <ConvertProspectDialog prospect={p} onClose={() => setConverting(false)} onDone={() => setConverting(false)} />
      )}

      {editing && (
        <ProspectFormDialog
          prospect={p}
          onClose={() => setEditing(false)}
          onSaved={() => setEditing(false)}
        />
      )}
    </Stack>
  );
}
