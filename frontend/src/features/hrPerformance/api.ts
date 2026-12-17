import { api, apiUpload } from "../../api/apiClient";
import type {
  HrpAccess, HrpDecisionResult, HrpEntryInput, HrpEvidence, HrpMonthRow, HrpQueueRow, HrpRevision,
} from "./types";

const base = "/hr-performance";

export const hrPerformanceApi = {
  access: () => api<HrpAccess>(`${base}/access/`),
  myMonths: () => api<HrpMonthRow[]>(`${base}/my/months/`),
  openDraft: (year: number, month: number) => api<HrpRevision>(`${base}/my/months/${year}/${month}/draft/`, { method: "POST" }),
  revision: (id: number) => api<HrpRevision>(`${base}/revisions/${id}/`),
  saveNotes: (id: number, notes: string, expected_version: number) =>
    api<HrpRevision>(`${base}/revisions/${id}/`, { method: "PATCH", body: { notes, expected_version } }),
  addEntry: (id: number, body: HrpEntryInput) => api<HrpRevision>(`${base}/revisions/${id}/entries/`, { method: "POST", body }),
  updateEntry: (entryId: number, body: HrpEntryInput) => api<HrpRevision>(`${base}/entries/${entryId}/`, { method: "PATCH", body }),
  removeEntry: (entryId: number, expected_version: number) =>
    api<HrpRevision>(`${base}/entries/${entryId}/remove/`, { method: "POST", body: { expected_version } }),
  addEvidence: (id: number, file: File, kind: HrpEvidence["kind"]) => {
    const form = new FormData();
    form.append("file", file);
    form.append("kind", kind);
    return apiUpload<HrpRevision>(`${base}/revisions/${id}/evidence/`, form);
  },
  removeEvidence: (evidenceId: number, expected_version: number) =>
    api<HrpRevision>(`${base}/evidence/${evidenceId}/remove/`, { method: "POST", body: { expected_version } }),
  evidenceUrl: (evidenceId: number) => `/api/v1${base}/evidence/${evidenceId}/download/`,
  submit: (id: number, expected_version: number) =>
    api<HrpRevision>(`${base}/revisions/${id}/submit/`, { method: "POST", body: { expected_version } }),
  withdraw: (id: number, reason = "") => api<HrpRevision>(`${base}/revisions/${id}/withdraw/`, { method: "POST", body: { reason } }),
  decide: (id: number, decision: "APPROVE" | "REJECT", reason: string) =>
    api<HrpDecisionResult>(`${base}/revisions/${id}/decide/`, { method: "POST", body: { decision, reason } }),
  queue: (state: "pending" | "decided" | "all") => api<HrpQueueRow[]>(`${base}/queue/`, { query: { state } }),
};
