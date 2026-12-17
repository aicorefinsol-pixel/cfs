/** Redemption screens: React Query keys and hooks. The backend is the only source of truth; every
 * mutation answers with the server's own row, which replaces the cached one. */
import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { ApiError } from "../../api/apiClient";
import {
  redemptionsApi, type ApproveInput, type CreateRequestInput, type ExecutionFilters, type ReasonInput,
  type RecordInput, type RedemptionExecutionDetail, type RedemptionRequestDetail, type RequestFilters,
  type ResubmitInput, type VerifyInput,
} from "./api";

export const redemptionKeys = {
  access: ["redemptions", "access"] as const,
  requests: (f: RequestFilters) => ["redemptions", "requests", f] as const,
  request: (id: number) => ["redemptions", "request", id] as const,
  executions: (f: ExecutionFilters) => ["redemptions", "executions", f] as const,
  execution: (id: number) => ["redemptions", "execution", id] as const,
};

/** A 404 means the module is switched off: no menu entry, no screens. */
export const moduleOff = (error: unknown) => error instanceof ApiError && error.status === 404;

export function useRedemptionAccess() {
  return useQuery({
    queryKey: redemptionKeys.access, queryFn: redemptionsApi.access, staleTime: 60_000,
    retry: (count, error) => !moduleOff(error) && count < 2,
  });
}
export const useRequests = (f: RequestFilters) => useQuery({ queryKey: redemptionKeys.requests(f), queryFn: () => redemptionsApi.requests(f) });
export const useExecutions = (f: ExecutionFilters) => useQuery({ queryKey: redemptionKeys.executions(f), queryFn: () => redemptionsApi.executions(f) });
export const useRequest = (id: number) => useQuery({ queryKey: redemptionKeys.request(id), queryFn: () => redemptionsApi.request(id), enabled: id > 0 });
export const useExecution = (id: number) => useQuery({ queryKey: redemptionKeys.execution(id), queryFn: () => redemptionsApi.execution(id), enabled: id > 0 });

function afterRequest(qc: QueryClient, row: RedemptionRequestDetail) {
  qc.setQueryData(redemptionKeys.request(row.id), row);
  return qc.invalidateQueries({ predicate: (q) => q.queryKey[0] === "redemptions" && (q.queryKey[1] === "requests" || q.queryKey[1] === "executions") });
}
function afterExecution(qc: QueryClient, row: RedemptionExecutionDetail) {
  qc.setQueryData(redemptionKeys.execution(row.id), row);
  return qc.invalidateQueries({ predicate: (q) => q.queryKey[0] === "redemptions" && q.queryKey[1] !== "access" && q.queryKey[1] !== "execution" });
}

export function useCreateRequest() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (i: CreateRequestInput) => redemptionsApi.create(i), onSuccess: (r) => afterRequest(qc, r) });
}

export type RequestAction = "approve" | "return" | "reject" | "resubmit" | "cancel" | "close";
export function useRequestAction(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ action, input }: { action: RequestAction; input: ApproveInput | ReasonInput | ResubmitInput }) => {
      switch (action) {
        case "approve": return redemptionsApi.approve(id, input as ApproveInput);
        case "return": return redemptionsApi.returnBack(id, input as ReasonInput);
        case "reject": return redemptionsApi.reject(id, input as ReasonInput);
        case "resubmit": return redemptionsApi.resubmit(id, input as ResubmitInput);
        case "cancel": return redemptionsApi.cancel(id, input as ReasonInput);
        case "close": return redemptionsApi.close(id, input as ReasonInput);
      }
    },
    onSuccess: (row) => afterRequest(qc, row),
  });
}

export function useRecordExecution(requestId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (i: RecordInput) => redemptionsApi.record(requestId, i),
    onSuccess: (row) => { qc.setQueryData(redemptionKeys.execution(row.id), row); return qc.invalidateQueries({ queryKey: ["redemptions"] }); },
  });
}

export type ExecutionAction = "verify" | "reject" | "void";
export function useExecutionAction(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ action, input }: { action: ExecutionAction; input: VerifyInput | ReasonInput }) => {
      if (action === "verify") return redemptionsApi.verify(id, input as VerifyInput);
      if (action === "reject") return redemptionsApi.rejectExecution(id, input as ReasonInput);
      return redemptionsApi.void(id, input as ReasonInput);
    },
    onSuccess: (row) => afterExecution(qc, row),
  });
}
