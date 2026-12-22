import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { leadClosureApi, leadsApi, myLeadsApi } from "../../api/endpoints";
import type { CallLogInput, CallVoidInput, ClosureDecisionInput, ClosureRequestInput, InsuranceOption, LeadCreateInput, LeadDetail, LeadFilters, LeadUpdateInput } from "../../api/types";

export const leadKeys = {
  all: ["leads"] as const,
  list: (f: LeadFilters) => ["leads", "list", f] as const,
  detail: (id: number) => ["leads", "detail", id] as const,
  rms: ["leads", "assignable-rms"] as const,
  insuranceTypes: ["leads", "insurance-types"] as const,
  mine: (page: number) => ["my-leads", "list", page] as const,
  mineDetail: (id: number) => ["my-leads", "detail", id] as const,
  followUps: ["my-leads", "follow-ups"] as const,
  closureQueue: ["leads", "closure-queue"] as const,
};

export const useLeads = (filters: LeadFilters) => useQuery({ queryKey: leadKeys.list(filters), queryFn: () => leadsApi.list(filters) });
export const useLead = (id: number) => useQuery({ queryKey: leadKeys.detail(id), queryFn: () => leadsApi.get(id), enabled: Number.isInteger(id) && id > 0 });
export const useLeadInsuranceTypes = () => useQuery({ queryKey: leadKeys.insuranceTypes, queryFn: () => leadsApi.insuranceTypes(), staleTime: 60_000 });
export const useAssignableRms = (enabled: boolean) => useQuery({ queryKey: leadKeys.rms, queryFn: leadsApi.assignableRms, enabled });
export const useMyLeads = (page: number) => useQuery({ queryKey: leadKeys.mine(page), queryFn: () => myLeadsApi.list(page) });
export const useMyLead = (id: number) => useQuery({ queryKey: leadKeys.mineDetail(id), queryFn: () => myLeadsApi.get(id), enabled: Number.isInteger(id) && id > 0 });

export function useCreateLead() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (input: LeadCreateInput) => leadsApi.create(input), onSuccess: () => void qc.invalidateQueries({ queryKey: ["leads", "list"] }) });
}
function useAfter(qc: ReturnType<typeof useQueryClient>) {
  return (lead: LeadDetail) => { qc.setQueryData(leadKeys.detail(lead.id), lead); void qc.invalidateQueries({ queryKey: ["leads", "list"] }); };
}
export function useUpdateLead(id: number) {
  const qc = useQueryClient(); const after = useAfter(qc);
  return useMutation({ mutationFn: (input: LeadUpdateInput) => leadsApi.update(id, input), onSuccess: after });
}
export function useAssignLead(id: number) {
  const qc = useQueryClient(); const after = useAfter(qc);
  return useMutation({ mutationFn: (b: { rm: number; version: number; reason?: string }) => leadsApi.assign(id, b), onSuccess: after });
}
export const useFollowUps = () => useQuery({ queryKey: leadKeys.followUps, queryFn: myLeadsApi.followUps });
export function useLogCall(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: CallLogInput) => myLeadsApi.logCall(id, input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: leadKeys.mineDetail(id) });
      void qc.invalidateQueries({ queryKey: leadKeys.followUps });
    },
  });
}
/** Item I: void a duplicate call; the lead's history (and follow-up) is reloaded from the server. */
export function useVoidCall(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ callId, ...input }: CallVoidInput & { callId: number }) => myLeadsApi.voidCall(id, callId, input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: leadKeys.mineDetail(id) });
      void qc.invalidateQueries({ queryKey: leadKeys.followUps });
    },
  });
}
export const useClosureQueue = () => useQuery({ queryKey: leadKeys.closureQueue, queryFn: () => leadClosureApi.queue() });
export function useRequestClosure(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: ClosureRequestInput) => myLeadsApi.requestClosure(id, input),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: leadKeys.mineDetail(id) }); void qc.invalidateQueries({ queryKey: ["my-leads", "list"] }); },
  });
}
export function useDecideClosure(id: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: ClosureDecisionInput) => leadClosureApi.decide(id, input),
    onSuccess: (lead) => {
      qc.setQueryData(leadKeys.detail(id), lead);
      void qc.invalidateQueries({ queryKey: leadKeys.closureQueue });
      void qc.invalidateQueries({ queryKey: ["leads", "list"] });
    },
  });
}
