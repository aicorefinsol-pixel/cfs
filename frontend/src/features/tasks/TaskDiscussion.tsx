import CloseIcon from "@mui/icons-material/Close";
import { Alert, Box, Button, IconButton, Link, Stack, TextField, Typography } from "@mui/material";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";

import { ApiError } from "../../api/apiClient";
import { tasksApi } from "../../api/endpoints";
import type { TaskAttachment } from "../../api/types";

/** What the server sends instead of typed text for a Digital Marketing reader (apps/clients/restricted_text.py). */
export const HIDDEN_TEXT = "Not available";

export const ATTACHMENT_ACCEPT = ".pdf,.png,.jpg,.jpeg,.xlsx,.eml";
export const IMAGE_NAME = /\.(png|jpe?g)$/i;

/** The message to show for a failed request: the server's own words, field messages included. */
export function requestErrorMessage(error: unknown): string | null {
  if (!error) return null;
  if (!(error instanceof ApiError)) return "Something went wrong. Try again.";
  if (error.status === 409 && error.code === "version_conflict") {
    return "This task was changed by someone else. It has been reloaded — check it and try again.";
  }
  const fields = Object.values(error.fields ?? {}).flat().join(" ");
  return fields ? `${error.message} ${fields}` : error.message;
}

/** Text typed by people that the server hides from this reader: say why, instead of an unexplained value. */
export function HiddenTextNote() {
  return (
    <Typography variant="caption" color="text.secondary" component="p">
      Your role cannot read typed text on tasks (client confidentiality). The text is stored and
      shown to colleagues who are allowed to read it.
    </Typography>
  );
}

/**
 * Add a comment. Enter posts, Shift+Enter inserts a new line. The draft is kept when the server
 * refuses it, a second post while one is in flight is ignored, and the outcome is always shown.
 */
export function CommentComposer({ taskId, onPosted }: { taskId: number; onPosted?: () => Promise<unknown> | void }) {
  const qc = useQueryClient();
  const [comment, setComment] = useState("");
  const [posted, setPosted] = useState<string | null>(null);
  const inFlight = useRef(false);
  const add = useMutation({
    mutationFn: (body: string) => tasksApi.addComment(taskId, body),
    onSuccess: async (saved) => {
      setComment("");
      setPosted(saved.body === HIDDEN_TEXT
        ? "Comment posted. Your role cannot read typed text, so it shows as “Not available” to you."
        : "Comment posted.");
      await qc.invalidateQueries({ queryKey: ["task-comments", taskId] });
      await onPosted?.();
    },
    onSettled: () => { inFlight.current = false; },
  });

  const submit = () => {
    const body = comment.trim();
    if (!body || inFlight.current) return;
    inFlight.current = true;
    setPosted(null);
    add.mutate(body);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    submit();
  };

  return (
    <Stack spacing={1} sx={{ mt: 1 }}>
      {add.error && <Alert severity="error" role="alert">{requestErrorMessage(add.error)}</Alert>}
      {posted && !add.error && <Alert severity="success" role="status" onClose={() => setPosted(null)}>{posted}</Alert>}
      <Stack direction="row" spacing={1}>
        <TextField
          fullWidth size="small" multiline label="Add a comment" value={comment}
          helperText="Enter to post · Shift+Enter for a new line"
          // Grows with the text up to about 8 lines, then scrolls. A CSS cap rather than maxRows: the
          // comment box stays mounted under every task dialog, and maxRows makes MUI re-measure the
          // textarea on each render, which in jsdom (no layout) never settles and starves the page.
          sx={{ "& textarea": { maxHeight: "11.5em", overflowY: "auto" } }}
          slotProps={{ htmlInput: { maxLength: 5000 } }}
          onChange={(e) => { setComment(e.target.value); if (posted) setPosted(null); }}
          onKeyDown={onKeyDown}
        />
        <Button variant="outlined" sx={{ alignSelf: "flex-start" }} disabled={!comment.trim() || add.isPending} onClick={submit}>Post</Button>
      </Stack>
    </Stack>
  );
}

/** A small preview of an image attachment, loaded through the permission-checked preview URL (images only; downloads are separate). */
function ImagePreview({ taskId, attachment }: { taskId: number; attachment: TaskAttachment }) {
  const [failed, setFailed] = useState(false);
  if (failed) {
    return <Typography variant="caption" color="text.secondary">Preview unavailable. Use the link to download.</Typography>;
  }
  return (
    <Box
      component="img" src={tasksApi.previewUrl(taskId, attachment.id)} alt={`Preview of ${attachment.original_filename}`}
      loading="lazy" onError={() => setFailed(true)}
      sx={{ maxWidth: 240, maxHeight: 160, objectFit: "contain", border: 1, borderColor: "divider", borderRadius: 1, alignSelf: "flex-start" }}
    />
  );
}

/** One attachment's "Delete" control: ask once, then remove only this file. Shown only when the server says it is the reader's own. */
function DeleteAttachment({ taskId, attachment }: { taskId: number; attachment: TaskAttachment }) {
  const qc = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  const remove = useMutation({
    mutationFn: () => tasksApi.deleteAttachment(taskId, attachment.id),
    onSuccess: async () => {
      setConfirming(false);
      await qc.invalidateQueries({ queryKey: ["task-attachments", taskId] });
    },
  });
  const failure = requestErrorMessage(remove.error);
  return (
    <Stack spacing={0.5} sx={{ alignSelf: "flex-start" }}>
      {!confirming ? (
        <Button size="small" color="error" onClick={() => { remove.reset(); setConfirming(true); }}>
          Delete {attachment.original_filename}
        </Button>
      ) : (
        <Stack direction="row" spacing={1} alignItems="center">
          <Typography variant="caption">Delete this file permanently?</Typography>
          <Button size="small" color="error" variant="contained" disabled={remove.isPending} onClick={() => remove.mutate()}>
            Yes, delete
          </Button>
          <Button size="small" disabled={remove.isPending} onClick={() => setConfirming(false)}>Cancel</Button>
        </Stack>
      )}
      {failure && <Alert severity="error" role="alert">{failure}</Alert>}
    </Stack>
  );
}

/** The attachments of a task: the download link as before, a preview for PNG / JPG files, and a delete control on your own files. */
export function AttachmentList({ taskId, attachments }: { taskId: number; attachments: TaskAttachment[] }) {
  if (attachments.length === 0) return <Typography variant="body2" color="text.secondary">No attachments.</Typography>;
  return (
    <Stack spacing={1}>
      {attachments.map((a) => (
        <Stack key={a.id} spacing={0.5}>
          <Link href={tasksApi.downloadUrl(taskId, a.id)}>{a.original_filename}</Link>
          {a.original_filename !== HIDDEN_TEXT && IMAGE_NAME.test(a.original_filename) && <ImagePreview taskId={taskId} attachment={a} />}
          {a.can_delete && <DeleteAttachment taskId={taskId} attachment={a} />}
        </Stack>
      ))}
    </Stack>
  );
}

/**
 * Choose files, check the list, remove a mistaken one, then upload. Nothing is sent until "Upload".
 * Removing a chosen file only drops it from this list: it was never sent, so nothing on the server changes.
 */
export function AttachmentPicker({ taskId, label = "Choose files" }: { taskId: number; label?: string }) {
  const qc = useQueryClient();
  const [chosen, setChosen] = useState<File[]>([]);
  const [failure, setFailure] = useState<string | null>(null);
  const [uploaded, setUploaded] = useState(0);
  const busy = useRef(false);

  const onFiles = (event: ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (picked.length === 0) return;
    setUploaded(0);
    setChosen((current) => [...current, ...picked]);
  };
  const remove = (index: number) => setChosen((current) => current.filter((_, i) => i !== index));

  const send = useMutation({
    mutationFn: async () => {
      // One file at a time, in order. A refused file stays in the list (with the reason); the ones already sent leave it.
      const remaining = [...chosen];
      let sent = 0;
      for (const file of chosen) {
        try {
          await tasksApi.upload(taskId, file);
        } catch (error) {
          setChosen(remaining);
          setFailure(`${file.name}: ${requestErrorMessage(error)}`);
          setUploaded(sent);
          await qc.invalidateQueries({ queryKey: ["task-attachments", taskId] });
          throw error;
        }
        remaining.shift();
        sent += 1;
      }
      setChosen([]);
      setUploaded(sent);
      await qc.invalidateQueries({ queryKey: ["task-attachments", taskId] });
    },
    onMutate: () => { setFailure(null); },
    onSettled: () => { busy.current = false; },
  });
  const upload = () => {
    if (busy.current || chosen.length === 0) return;
    busy.current = true;
    send.mutate();
  };

  return (
    <Stack spacing={1} sx={{ mt: 1 }}>
      {failure && <Alert severity="error" role="alert">{failure}</Alert>}
      {uploaded > 0 && !failure && chosen.length === 0 && (
        <Alert severity="success" role="status" onClose={() => setUploaded(0)}>
          {uploaded === 1 ? "File uploaded." : `${uploaded} files uploaded.`}
        </Alert>
      )}
      {chosen.length > 0 && (
        <Stack component="ul" aria-label="Files ready to upload" spacing={0.5} sx={{ listStyle: "none", m: 0, p: 0 }}>
          {chosen.map((file, index) => (
            <Stack component="li" key={`${file.name}-${file.size}-${index}`} direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Typography variant="body2" sx={{ flex: 1, overflowWrap: "anywhere" }}>{file.name}</Typography>
              <IconButton size="small" aria-label={`Remove ${file.name}`} disabled={send.isPending} onClick={() => remove(index)}>
                <CloseIcon fontSize="small" />
              </IconButton>
            </Stack>
          ))}
        </Stack>
      )}
      <Stack direction="row" spacing={1}>
        <Button component="label" size="small" variant="outlined" disabled={send.isPending}>
          {label}
          <input hidden multiple type="file" accept={ATTACHMENT_ACCEPT} onChange={onFiles} />
        </Button>
        {chosen.length > 0 && (
          <Button size="small" variant="contained" disabled={send.isPending} onClick={upload}>
            {send.isPending ? "Uploading…" : chosen.length === 1 ? "Upload 1 file" : `Upload ${chosen.length} files`}
          </Button>
        )}
      </Stack>
    </Stack>
  );
}
