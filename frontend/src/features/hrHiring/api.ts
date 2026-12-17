import { api, apiUpload } from "../../api/apiClient";
import type { HiringAccess, MatrixList, Options, PendingHold, Page, Requirement } from "./types";

const base = "/hr-hiring";
const post = <T,>(path: string, body: Record<string, unknown> = {}) => api<T>(`${base}${path}`, { method: "POST", body });

export const hiringApi = {
  access: () => api<HiringAccess>(`${base}/access/`),
  options: () => api<Options>(`${base}/options/`),
  matrix: () => api<MatrixList>(`${base}/matrix/`),
  saveMatrix: (body: Record<string, unknown>) => post<unknown>("/matrix/", body),
  list: (query: Record<string, string | number | undefined>) => api<Page<Requirement>>(`${base}/requirements/`, { query }),
  get: (id: number) => api<Requirement>(`${base}/requirements/${id}/`),
  create: (body: Record<string, unknown>) => post<Requirement>("/requirements/", body),
  upload: (id: number, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiUpload<Requirement>(`${base}/requirements/${id}/evidence/`, form);
  },
  completeStage: (id: number, stage: string, note: string) => post<Requirement>(`/requirements/${id}/stages/${stage}/complete/`, { note }),
  progress: (id: number, note: string) => post<Requirement>(`/requirements/${id}/progress/`, { note }),
  close: (id: number, count: number, note: string) => post<Requirement>(`/requirements/${id}/close/`, { count, note }),
  reassign: (id: number, hr_owner: number, reason: string) => post<Requirement>(`/requirements/${id}/reassign/`, { hr_owner, reason }),
  cancel: (id: number, reason: string) => post<Requirement>(`/requirements/${id}/cancel/`, { reason }),
  requestHold: (id: number, reason: string) => post<Requirement>(`/requirements/${id}/hold-request/`, { reason }),
  overdueReason: (id: number, reason: string) => post<Requirement>(`/requirements/${id}/overdue-reason/`, { reason }),
  reviewResponse: (id: number, response: string) => post<Requirement>(`/requirements/${id}/review-response/`, { response }),
  pendingHolds: () => api<PendingHold[]>(`${base}/holds/`),
  decideHold: (id: number, decision: "APPROVE" | "REJECT", reason: string) => post<Requirement>(`/holds/${id}/decide/`, { decision, reason }),
  endHold: (id: number) => post<Requirement>(`/holds/${id}/end/`),
  evidenceUrl: (id: number) => `/api/v1${base}/evidence/${id}/download/`,
};
