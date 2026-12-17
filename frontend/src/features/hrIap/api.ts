import { api, apiUpload } from "../../api/apiClient";
import type {
  DmScheduleRow, FollowupQueues, HrIapAccess, HrIapSettings, IapEvent, Prospect, RotationPreview, RotationResult,
} from "./types";

const base = "/hr-iap";

export const hrIapApi = {
  access: () => api<HrIapAccess>(`${base}/access/`),
  prospects: () => api<Prospect[]>(`${base}/prospects/`),
  prospect: (id: number) => api<Prospect>(`${base}/prospects/${id}/`),
  createProspect: (body: Record<string, unknown>) => api<Prospect>(`${base}/prospects/`, { method: "POST", body }),
  logCall: (id: number, body: Record<string, unknown>) =>
    api<Prospect & { event_id: number | null }>(`${base}/prospects/${id}/calls/`, { method: "POST", body }),
  rescheduleFollowup: (id: number, body: Record<string, unknown>) =>
    api<Prospect>(`${base}/prospects/${id}/reschedule-followup/`, { method: "POST", body }),
  followups: () => api<FollowupQueues>(`${base}/followups/`),
  events: (status?: string) => api<IapEvent[]>(`${base}/events/`, { query: { status } }),
  event: (id: number) => api<IapEvent>(`${base}/events/${id}/`),
  updateEvent: (id: number, body: Record<string, unknown>) => api<IapEvent>(`${base}/events/${id}/`, { method: "PATCH", body }),
  confirmDate: (id: number, body: Record<string, unknown>) => api<IapEvent>(`${base}/events/${id}/confirm-date/`, { method: "POST", body }),
  reschedule: (id: number, body: Record<string, unknown>) => api<IapEvent>(`${base}/events/${id}/reschedule/`, { method: "POST", body }),
  cancel: (id: number, body: Record<string, unknown>) => api<IapEvent>(`${base}/events/${id}/cancel/`, { method: "POST", body }),
  recordSession: (id: number, body: Record<string, unknown>) => api<IapEvent>(`${base}/events/${id}/session/`, { method: "POST", body }),
  uploadEvidence: (id: number, kind: string, file: File) => {
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    return apiUpload<IapEvent>(`${base}/events/${id}/evidence/`, form);
  },
  submit: (id: number, version: number) => api<IapEvent>(`${base}/events/${id}/submit/`, { method: "POST", body: { version } }),
  evidenceUrl: (id: number) => `/api/v1${base}/evidence/${id}/download/`,
  // Digital Marketing
  handovers: () => api<IapEvent[]>(`${base}/dm/handovers/`),
  dmSchedule: () => api<DmScheduleRow[]>(`${base}/dm/schedule/`),
  rms: () => api<{ id: number; name: string }[]>(`${base}/dm/rms/`),
  accept: (id: number) => api<IapEvent>(`${base}/events/${id}/accept/`, { method: "POST", body: {} }),
  preview: (id: number, rm_ids: number[]) => api<RotationPreview>(`${base}/events/${id}/rotation/preview/`, { method: "POST", body: { rm_ids } }),
  commit: (id: number, rm_ids: number[], token: string) =>
    api<RotationResult>(`${base}/events/${id}/rotation/commit/`, { method: "POST", body: { rm_ids, token } }),
  rotation: (id: number) => api<RotationResult>(`${base}/events/${id}/rotation/`),
  complete: (id: number) => api<IapEvent>(`${base}/events/${id}/complete/`, { method: "POST", body: {} }),
  // Admin / Boss
  settings: () => api<HrIapSettings>(`${base}/settings/`),
  saveSettings: (body: Record<string, unknown>) => api<HrIapSettings>(`${base}/settings/`, { method: "PUT", body }),
};
