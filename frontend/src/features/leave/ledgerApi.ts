/** Leave Management phase 3: the append-only balance ledger (read-only). The balance is never
 * stored: the server adds up the ledger entries (credited - reserved - consumed = available). An
 * employee sees only their own entries in a reduced form; HR and Admin (the view_leave_balance
 * permission) see every balance and the complete entry with its audit detail. There is no write
 * call here: credits come only from a verified entitlement, and the correction of consumed leave
 * has no screen until the Phase 4 consumption workflow exists. */
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/apiClient";
import type { LeaveAuditEntry } from "./api";

export type LedgerEntryType = "CREDIT" | "CREDIT_REVERSAL" | "RESERVE" | "RELEASE" | "CONSUME" | "CONSUME_REVERSAL";

export interface Balance {
  employee: number; employee_name: string; employee_code: string | null;
  leave_type: string; leave_type_name: string; year_start: string; year_end: string;
  credited: string; reserved: string; consumed: string; expired: string; available: string;
}

export interface LedgerEntry {
  id: number; employee: number; employee_name: string; employee_code: string | null;
  leave_type: number; leave_type_code: string; year_start: string; year_end: string;
  entry_type: LedgerEntryType; label: string; days: string; effective_date: string;
  entitlement: number | null; reference_entry: number | null; source_type: string; source_id: number;
  idempotency_key: string; policy_version: number | null; policy_version_number: number | null; policy_digest: string;
  reason: string; evidence: string; created_by: number; created_by_name: string | null;
  verified_by: number | null; verified_by_name: string | null; created_at: string; entry_digest: string;
}

export interface LedgerEntryDetail extends LedgerEntry { audit: LeaveAuditEntry[] }

export interface MyLedgerEntry {
  id: number; leave_type: string; leave_type_name: string; year_start: string; year_end: string;
  entry_type: LedgerEntryType; label: string; days: string; effective_date: string; created_at: string;
}

export const ledgerKeys = {
  balances: (filters: object) => ["leave", "ledger", "balances", filters] as const,
  entries: (filters: object) => ["leave", "ledger", "entries", filters] as const,
  entry: (id: number) => ["leave", "ledger", "entry", id] as const,
  mine: ["leave", "ledger", "mine"] as const,
};

export const ledgerApi = {
  balances: (query: Record<string, string | undefined>) => api<Balance[]>("/leave/balances/", { query }),
  entries: (query: Record<string, string | undefined>) => api<LedgerEntry[]>("/leave/ledger/", { query }),
  entry: (id: number) => api<LedgerEntryDetail>(`/leave/ledger/${id}/`),
  mine: () => api<MyLedgerEntry[]>("/leave/ledger/mine/"),
};

export const useBalances = (filters: Record<string, string | undefined>) =>
  useQuery({ queryKey: ledgerKeys.balances(filters), queryFn: () => ledgerApi.balances(filters) });

export const useLedgerEntries = (filters: Record<string, string | undefined>, enabled = true) =>
  useQuery({ queryKey: ledgerKeys.entries(filters), queryFn: () => ledgerApi.entries(filters), enabled });

export const useLedgerEntry = (id: number | null) =>
  useQuery({ queryKey: ledgerKeys.entry(id ?? 0), queryFn: () => ledgerApi.entry(id as number), enabled: id !== null });

export const useMyLedger = () => useQuery({ queryKey: ledgerKeys.mine, queryFn: ledgerApi.mine });
