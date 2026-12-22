/** Dec 2026: on an RM IAP pamphlet task the Digital Marketing user opens the submitted attendance
 * sheet straight from the task (a secure, task-linked download; no handover id is ever needed).
 * Shown only for the pamphlet task type; the server answers 404 to anyone not allowed, and then
 * nothing is shown. */
import { Link, Stack, Typography } from "@mui/material";
import { useQuery } from "@tanstack/react-query";

import { scheduleApi } from "../../api/endpoints";
import { formatBusinessDate } from "../../components/DateTimeText";

export const PAMPHLET_TEMPLATE_CODE = "HR_IAP_PAMPHLET";

export function IapHandoverPanel({ taskId, templateCode }: { taskId: number; templateCode: string | null | undefined }) {
  const enabled = templateCode === PAMPHLET_TEMPLATE_CODE;
  const q = useQuery({ queryKey: ["iap-task-handover", taskId], queryFn: () => scheduleApi.taskHandover(taskId), enabled, retry: false });
  if (!enabled || !q.data) return null;
  const h = q.data;
  return (
    <Stack spacing={0.5} aria-label="IAP attendance sheet">
      <Typography variant="subtitle2" component="h3">IAP attendance sheet</Typography>
      <Typography variant="body2">{h.company}: {h.attendee_count} attendees on {formatBusinessDate(h.held_on)}, submitted by {h.rm_name}.</Typography>
      <Link href={h.download_url} aria-label={`Download attendance sheet ${h.original_filename}`}>{h.original_filename}</Link>
    </Stack>
  );
}
