import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  insuranceBusinessApi,
  insuranceClientApi,
  insuranceCompanyApi,
  insurancePolicyApi,
  insuranceRenewalApi,
  type InsuranceClient,
  type InsuranceClientFilters,
  type InsuranceClientInput,
  type InsuranceClientUpdateInput,
  type InsuranceCompanyUpdateInput,
  type InsurancePolicyDetail,
  type InsurancePolicyFilters,
  type InsurancePolicyInput,
  type InsurancePolicyRenewInput,
  type InsurancePolicyUpdateInput,
  type PremiumInstallmentPaymentInput,
  type PolicyAction,
  type RenewalDecision,
  type BusinessReceiptCorrection,
  type OnboardBusinessInput,
  type RmBusinessFilters,
} from "./clientPolicyApi";

export const clientPolicyKeys = {
  companies: ["insurance", "companies"] as const,
  companyList: (active?: boolean) => ["insurance", "companies", "list", active ?? "all"] as const,
  clients: ["insurance", "clients"] as const,
  unassigned: (f: { q?: string; page?: number }) => ["insurance", "clients", "unassigned", f] as const,
  clientList: (f: InsuranceClientFilters) => ["insurance", "clients", "list", f] as const,
  client: (id: number) => ["insurance", "clients", "detail", id] as const,
  clientHistory: (id: number) => ["insurance", "clients", "history", id] as const,
  policies: ["insurance", "policies"] as const,
  policyList: (f: InsurancePolicyFilters) => ["insurance", "policies", "list", f] as const,
  policy: (id: number) => ["insurance", "policies", "detail", id] as const,
  policyHistory: (id: number) => ["insurance", "policies", "history", id] as const,
  policyInstallments: (id: number) => ["insurance", "policies", "installments", id] as const,
  renewals: ["insurance", "renewals"] as const,
  rmBusiness: (f: RmBusinessFilters) => ["insurance", "rm-business", f] as const,
  receipts: (clientId: number) => ["insurance", "clients", "receipts", clientId] as const,
  summary: (month: string) => ["insurance", "renewals", "summary", month] as const,
};

const validId = (id: number) => Number.isInteger(id) && id > 0;

// --- insurers -------------------------------------------------------------------------------

export const useInsuranceCompanies = (active?: boolean) =>
  useQuery({
    queryKey: clientPolicyKeys.companyList(active),
    queryFn: () => insuranceCompanyApi.list(active),
    staleTime: 30_000,
  });

export function useSaveInsuranceCompany(id?: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: InsuranceCompanyUpdateInput) =>
      id
        ? insuranceCompanyApi.update(id, input)
        : insuranceCompanyApi.create({ name: input.name ?? "", portal_name: input.portal_name, portal_url: input.portal_url }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.companies });
      // Policy rows embed the insurer's name and portal details.
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.policies });
    },
  });
}

// --- clients --------------------------------------------------------------------------------

export const useInsuranceClients = (filters: InsuranceClientFilters, enabled = true) =>
  useQuery({
    queryKey: clientPolicyKeys.clientList(filters),
    queryFn: () => insuranceClientApi.list(filters),
    enabled,
  });

export const useUnassignedClients = (filters: { q?: string; page?: number }, enabled: boolean) =>
  useQuery({
    queryKey: clientPolicyKeys.unassigned(filters),
    queryFn: () => insuranceClientApi.unassigned(filters),
    enabled,
  });

export function useAssignInsuranceClient(id: number) {
  const qc = useQueryClient();
  const refresh = useRefreshClientDetail();
  return useMutation({
    mutationFn: ({ version, employee }: { version: number; employee: number }) => insuranceClientApi.assign(id, version, employee),
    onSuccess: (client) => {
      // The returned client replaces the cached one, then the record is read again for the current
      // capabilities (if it is now outside the caller's scope the saved copy stays).
      qc.setQueryData(clientPolicyKeys.client(client.id), client);
      void refresh(client.id);
      void qc.invalidateQueries({ queryKey: ["insurance", "clients", "list"] });
      void qc.invalidateQueries({ queryKey: ["insurance", "clients", "unassigned"] });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.policies });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.renewals });
    },
  });
}

export const useInsuranceClient = (id: number) =>
  useQuery({
    queryKey: clientPolicyKeys.client(id),
    queryFn: () => insuranceClientApi.get(id),
    enabled: validId(id),
  });

export const useInsuranceClientHistory = (id: number) =>
  useQuery({
    queryKey: clientPolicyKeys.clientHistory(id),
    queryFn: () => insuranceClientApi.history(id),
    enabled: validId(id),
  });

/** A write's answer carries no capabilities: read the record again so the CRM-link controls
 * show what the server allows NOW. A record that has left the caller's scope answers 404; the
 * saved copy (which offers no controls) then stays, instead of turning the page into an error. */
function useRefreshClientDetail() {
  const qc = useQueryClient();
  return async (id: number) => {
    void qc.invalidateQueries({ queryKey: ["insurance", "crm-links", id] });
    try {
      const fresh = await insuranceClientApi.get(id);
      qc.setQueryData(clientPolicyKeys.client(id), fresh);
    } catch {
      // no longer readable: nothing further to show
    }
  };
}

/** After any client write: the saved copy replaces the cached one and the record is read again;
 * lists and history refresh. */
function useClientSaved() {
  const qc = useQueryClient();
  const refresh = useRefreshClientDetail();
  return (client: InsuranceClient) => {
    qc.setQueryData(clientPolicyKeys.client(client.id), client);
    void refresh(client.id);
    void qc.invalidateQueries({ queryKey: ["insurance", "clients", "list"] });
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.clientHistory(client.id) });
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.policies });
  };
}

export function useCreateInsuranceClient() {
  const saved = useClientSaved();
  return useMutation({ mutationFn: (input: InsuranceClientInput) => insuranceClientApi.create(input), onSuccess: saved });
}

export function useUpdateInsuranceClient(id: number) {
  const saved = useClientSaved();
  return useMutation({
    mutationFn: (input: InsuranceClientUpdateInput) => insuranceClientApi.update(id, input),
    onSuccess: saved,
  });
}

export function useSetInsuranceClientActive(id: number) {
  const saved = useClientSaved();
  return useMutation({
    mutationFn: ({ version, active }: { version: number; active: boolean }) =>
      insuranceClientApi.setActive(id, version, active),
    onSuccess: saved,
  });
}

export function useLinkInsuranceClientProspect(id: number) {
  const saved = useClientSaved();
  return useMutation({
    mutationFn: ({ version, prospect }: { version: number; prospect: number }) =>
      insuranceClientApi.linkProspect(id, version, prospect),
    onSuccess: saved,
  });
}

export function useUnlinkInsuranceClientProspect(id: number) {
  const saved = useClientSaved();
  return useMutation({
    mutationFn: ({ version }: { version: number }) => insuranceClientApi.unlinkProspect(id, version),
    onSuccess: saved,
  });
}

/** After a 409 version conflict: drop the stale copy so the page shows the latest version. */
export function useReloadInsuranceClient(id: number) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.client(id) });
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.clientHistory(id) });
    void qc.invalidateQueries({ queryKey: ["insurance", "clients", "list"] });
  };
}

// --- policies -------------------------------------------------------------------------------

export const useInsurancePolicies = (filters: InsurancePolicyFilters, enabled = true) =>
  useQuery({
    queryKey: clientPolicyKeys.policyList(filters),
    queryFn: () => insurancePolicyApi.list(filters),
    enabled,
  });

export const useInsurancePolicy = (id: number) =>
  useQuery({
    queryKey: clientPolicyKeys.policy(id),
    queryFn: () => insurancePolicyApi.get(id),
    enabled: validId(id),
  });

export const useInsurancePolicyHistory = (id: number) =>
  useQuery({
    queryKey: clientPolicyKeys.policyHistory(id),
    queryFn: () => insurancePolicyApi.history(id),
    enabled: validId(id),
  });

export const usePremiumInstallments = (id: number) =>
  useQuery({
    queryKey: clientPolicyKeys.policyInstallments(id),
    queryFn: () => insurancePolicyApi.installments(id),
    enabled: validId(id),
  });

export function useMarkPremiumInstallmentPaid(policyId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ installmentId, input }: { installmentId: number; input: PremiumInstallmentPaymentInput }) =>
      insurancePolicyApi.markInstallmentPaid(installmentId, input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.policyInstallments(policyId) });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.policyHistory(policyId) });
    },
  });
}

/** After any policy write: policy detail, lists, history, renewal counts and the client's
 * active-policy count all refresh. */
function usePolicySaved() {
  const qc = useQueryClient();
  return (policy: InsurancePolicyDetail) => {
    qc.setQueryData(clientPolicyKeys.policy(policy.id), policy);
    void qc.invalidateQueries({ queryKey: ["insurance", "policies", "list"] });
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.policyHistory(policy.id) });
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.renewals });
    void qc.invalidateQueries({ queryKey: ["insurance", "renewal-cases"] }); // renewal management
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.client(policy.client.id) });
    void qc.invalidateQueries({ queryKey: ["insurance", "clients", "list"] });
  };
}

export function useCreateInsurancePolicy() {
  const saved = usePolicySaved();
  return useMutation({ mutationFn: (input: InsurancePolicyInput) => insurancePolicyApi.create(input), onSuccess: saved });
}

export function useUpdateInsurancePolicy(id: number) {
  const saved = usePolicySaved();
  return useMutation({
    mutationFn: (input: InsurancePolicyUpdateInput) => insurancePolicyApi.update(id, input),
    onSuccess: saved,
  });
}

export function useRenewInsurancePolicy(id: number) {
  const saved = usePolicySaved();
  return useMutation({
    mutationFn: (input: InsurancePolicyRenewInput) => insurancePolicyApi.renew(id, input),
    onSuccess: saved,
  });
}

export function useSetRenewalDate(id: number) {
  const saved = usePolicySaved();
  return useMutation({
    mutationFn: ({ version, renewal_date, reason }: { version: number; renewal_date: string; reason?: string }) =>
      insurancePolicyApi.setRenewalDate(id, version, renewal_date, reason ?? ""),
    onSuccess: saved,
  });
}

export function useInsurancePolicyAction(id: number) {
  const saved = usePolicySaved();
  return useMutation({
    mutationFn: ({ action, version }: { action: PolicyAction; version: number }) =>
      insurancePolicyApi.action(id, action, version),
    onSuccess: saved,
  });
}

export function useRenewalDecision(id: number) {
  const saved = usePolicySaved();
  return useMutation({
    mutationFn: ({ decision, version, reason }: { decision: RenewalDecision; version: number; reason: string }) =>
      insurancePolicyApi.renewalDecision(id, decision, version, reason),
    onSuccess: saved,
  });
}

export function useReloadInsurancePolicy(id: number) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.policy(id) });
    void qc.invalidateQueries({ queryKey: clientPolicyKeys.policyHistory(id) });
    void qc.invalidateQueries({ queryKey: ["insurance", "policies", "list"] });
  };
}

// --- renewals -------------------------------------------------------------------------------

export const useRenewalSummary = (month: string) =>
  useQuery({
    queryKey: clientPolicyKeys.summary(month),
    queryFn: () => insuranceRenewalApi.summary(month || undefined),
  });

// --- Business RM onboarding (Requirement 4) ---------------------------------------------------

export const useRmBusiness = (filters: RmBusinessFilters) =>
  useQuery({
    queryKey: clientPolicyKeys.rmBusiness(filters),
    queryFn: () => insuranceBusinessApi.queue(filters),
  });

export const useClientBusinessReceipts = (clientId: number) =>
  useQuery({
    queryKey: clientPolicyKeys.receipts(clientId),
    queryFn: () => insuranceBusinessApi.forClient(clientId),
    enabled: validId(clientId),
  });

/** Onboarding writes a receipt (and maybe a new client); never a policy. */
export function useOnboardBusiness() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: OnboardBusinessInput) => insuranceBusinessApi.onboard(input),
    onSuccess: ({ client }) => {
      qc.setQueryData(clientPolicyKeys.client(client.id), client);
      void qc.invalidateQueries({ queryKey: ["insurance", "rm-business"] });
      void qc.invalidateQueries({ queryKey: ["insurance", "clients", "list"] });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.receipts(client.id) });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.clientHistory(client.id) });
    },
  });
}

export function useCorrectBusinessReceipt(id: number, clientId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: BusinessReceiptCorrection) => insuranceBusinessApi.correct(id, input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.receipts(clientId) });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.client(clientId) });
      void qc.invalidateQueries({ queryKey: clientPolicyKeys.clientHistory(clientId) });
      void qc.invalidateQueries({ queryKey: ["insurance", "clients", "list"] });
      void qc.invalidateQueries({ queryKey: ["insurance", "rm-business"] });
    },
  });
}
