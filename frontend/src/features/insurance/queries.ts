
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { insuranceApi } from "../../api/endpoints";
import type {
  InsuranceContactInput,
  ProspectDetail,
  ProspectFilters,
  ProspectInput,
  ProspectUpdateInput,
} from "../../api/types";

export const insuranceKeys = {
  all: ["insurance"] as const,
  options: ["insurance", "options"] as const,
  responsible: ["insurance", "responsible-options"] as const,
  lists: ["insurance", "prospects", "list"] as const,
  list: (f: ProspectFilters) => ["insurance", "prospects", "list", f] as const,
  detail: (id: number) => ["insurance", "prospects", "detail", id] as const,
  history: (id: number) => ["insurance", "prospects", "history", id] as const,
  contacts: (id: number) => ["insurance", "prospects", "contacts", id] as const,
};

const validId = (id: number) => Number.isInteger(id) && id > 0;

export const useInsuranceOptions = () =>
  useQuery({
    queryKey: insuranceKeys.options,
    queryFn: insuranceApi.options,
    staleTime: 60_000,
  });

export const useResponsibleOptions = () =>
  useQuery({
    queryKey: insuranceKeys.responsible,
    queryFn: insuranceApi.responsibleOptions,
    staleTime: 60_000,
  });

export const useProspects = (filters: ProspectFilters) =>
  useQuery({
    queryKey: insuranceKeys.list(filters),
    queryFn: () => insuranceApi.list(filters),
  });

export const useProspect = (id: number) =>
  useQuery({
    queryKey: insuranceKeys.detail(id),
    queryFn: () => insuranceApi.get(id),
    enabled: validId(id),
  });

export const useProspectHistory = (id: number) =>
  useQuery({
    queryKey: insuranceKeys.history(id),
    queryFn: () => insuranceApi.history(id),
    enabled: validId(id),
  });

export const useProspectContacts = (id: number) =>
  useQuery({
    queryKey: insuranceKeys.contacts(id),
    queryFn: () => insuranceApi.contacts(id),
    enabled: validId(id),
  });

export function useCreateProspectContact(id: number) {
  const qc = useQueryClient();

  return useMutation({
    mutationFn: (input: InsuranceContactInput) =>
      insuranceApi.addContact(id, input),
    onSuccess: () => {
      void qc.invalidateQueries({
        queryKey: insuranceKeys.contacts(id),
      });
    },
  });
}

export function useCreateProspect() {
  const qc = useQueryClient();

  return useMutation({
    mutationFn: (input: ProspectInput) => insuranceApi.create(input),
    onSuccess: (p: ProspectDetail) => {
      qc.setQueryData(insuranceKeys.detail(p.id), p);
      void qc.invalidateQueries({ queryKey: insuranceKeys.lists });
    },
  });
}

/** After a 409 version conflict: drop the stale copy so the page shows the latest version. */
export function useReloadProspect(id: number) {
  const qc = useQueryClient();

  return () => {
    void qc.invalidateQueries({ queryKey: insuranceKeys.detail(id) });
    void qc.invalidateQueries({ queryKey: insuranceKeys.history(id) });
    void qc.invalidateQueries({ queryKey: insuranceKeys.lists });
  };
}

export function useUpdateProspect(id: number) {
  const qc = useQueryClient();

  return useMutation({
    mutationFn: (input: ProspectUpdateInput) => insuranceApi.update(id, input),
    onSuccess: (p: ProspectDetail) => {
      qc.setQueryData(insuranceKeys.detail(id), p);
      void qc.invalidateQueries({ queryKey: insuranceKeys.lists });
      void qc.invalidateQueries({ queryKey: insuranceKeys.history(id) });
    },
  });
}
