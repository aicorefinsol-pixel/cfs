import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { clientPolicyKeys } from "./clientPolicyQueries";
import {
  renewalCaseApi,
  renewalReportApi,
  type CaseUpdateInput,
  type ContactInput,
  type ManualOutcome,
  type RenewalCaseDetail,
  type RenewalCaseFilters,
} from "./renewalApi";

export const renewalKeys = {
  all: ["insurance", "renewal-cases"] as const,
  list: (f: RenewalCaseFilters) => ["insurance", "renewal-cases", "list", f] as const,
  detail: (id: number) => ["insurance", "renewal-cases", "detail", id] as const,
  dashboard: (f: object) => ["insurance", "renewals", "dashboard", f] as const,
  kpis: (f: object) => ["insurance", "renewals", "kpis", f] as const,
  assignees: ["insurance", "renewals", "assignees"] as const,
};

const validId = (id: number) => Number.isInteger(id) && id > 0;

export const useRenewalCases = (filters: RenewalCaseFilters) =>
  useQuery({ queryKey: renewalKeys.list(filters), queryFn: () => renewalCaseApi.list(filters) });

export const useRenewalCase = (id: number) =>
  useQuery({ queryKey: renewalKeys.detail(id), queryFn: () => renewalCaseApi.get(id), enabled: validId(id) });

export const useRenewalDashboard = (filters: Parameters<typeof renewalReportApi.dashboard>[0]) =>
  useQuery({ queryKey: renewalKeys.dashboard(filters), queryFn: () => renewalReportApi.dashboard(filters) });

export const useRenewalKpis = (filters: Parameters<typeof renewalReportApi.kpis>[0], enabled = true) =>
  useQuery({ queryKey: renewalKeys.kpis(filters), queryFn: () => renewalReportApi.kpis(filters), enabled });

export const useRenewalManager = () =>
  useQuery({ queryKey: ["insurance", "renewals", "access"], queryFn: renewalReportApi.access, staleTime: 60_000,
    select: (a) => a.renewal_manager === true });

export const useRenewalAssignees = (enabled: boolean) =>
  useQuery({ queryKey: renewalKeys.assignees, queryFn: renewalReportApi.assignees, enabled, staleTime: 60_000 });

/** Every case action returns the updated case; lists, dashboard, KPIs and the policy refresh. */
function useCaseMutation<V>(id: number, fn: (v: V) => Promise<RenewalCaseDetail>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (detail) => {
      qc.setQueryData(renewalKeys.detail(detail.id || id), detail);
      void qc.invalidateQueries({ queryKey: renewalKeys.all });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.renewals });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.policies });
    },
  });
}

export const useRecordContact = (id: number) =>
  useCaseMutation(id, (input: ContactInput) => renewalCaseApi.contact(id, input));

export const useUpdateRenewalCase = (id: number) =>
  useCaseMutation(id, (input: CaseUpdateInput) => renewalCaseApi.update(id, input));

export const useCloseRenewalCase = (id: number) =>
  useCaseMutation(id, (v: { version: number; outcome: ManualOutcome; reason: string }) =>
    renewalCaseApi.close(id, v.version, v.outcome, v.reason));

export const useReopenRenewalCase = (id: number) =>
  useCaseMutation(id, (v: { version: number; reason: string }) => renewalCaseApi.reopen(id, v.version, v.reason));

export const useReassignRenewalCase = (id: number) =>
  useCaseMutation(id, (v: { version: number; employee: number; reason: string }) =>
    renewalCaseApi.reassign(id, v.version, v.employee, v.reason));

export const useScheduleRenewalFollowUp = (id: number) =>
  useCaseMutation(id, (v: { version: number; scheduled_on: string; notes: string }) =>
    renewalCaseApi.scheduleFollowUp(id, v.version, v.scheduled_on, v.notes));

export const useCompleteRenewalFollowUp = (caseId: number) =>
  useCaseMutation(caseId, (v: { followUpId: number; outcome: string; completed_on?: string | null }) =>
    renewalCaseApi.completeFollowUp(v.followUpId, v.outcome, v.completed_on));

export const useCancelRenewalFollowUp = (caseId: number) =>
  useCaseMutation(caseId, (v: { followUpId: number; reason: string }) =>
    renewalCaseApi.cancelFollowUp(v.followUpId, v.reason));
