/** Daily KRA progress (Nov 2026). The backend computes every figure and decides who may read whose day;
 * React shows the strings it is given.
 * - GET /performance/daily/access/                what I may open
 * - GET /performance/daily/me/?date=              my own day
 * - PUT /performance/daily/me/remarks/            my remark on one KPI line (version-checked)
 * - GET /performance/daily/employees/?date=&department=   team summary (HR / Admin / Boss)
 * - GET /performance/daily/employees/{id}/?date=  one employee's day (HR / Admin / Boss) */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ApiError } from "../../api/apiClient";
import { dailyProgressApi } from "../../api/endpoints";
import type { DailyRemarkInput } from "../../api/types";

export const dailyKeys = {
  access: ["daily-progress", "access"] as const,
  me: (date: string) => ["daily-progress", "me", date] as const,
  selfSummary: (date: string) => ["daily-progress", "self-summary", date] as const,
  team: (date: string, department: string) => ["daily-progress", "team", date, department] as const,
  employee: (id: number, date: string) => ["daily-progress", "employee", id, date] as const,
};

export function useDailyAccess() {
  return useQuery({
    queryKey: dailyKeys.access, queryFn: dailyProgressApi.access, staleTime: 60_000,
    retry: (count, error) => !(error instanceof ApiError) && count < 2,
  });
}

export const useMySelfSummary = (date: string) =>
  useQuery({
    queryKey: dailyKeys.selfSummary(date),
    queryFn: () => dailyProgressApi.selfSummary(date),
    staleTime: 30_000,
    retry: (count, error) => !(error instanceof ApiError) && count < 2,
  });

export const useMyDay = (date: string) =>
  useQuery({
    queryKey: dailyKeys.me(date), queryFn: () => dailyProgressApi.me(date),
    retry: (count, error) => !(error instanceof ApiError) && count < 2,
  });

export const useTeamDay = (date: string, department: string) =>
  useQuery({
    queryKey: dailyKeys.team(date, department), queryFn: () => dailyProgressApi.team(date, department || undefined),
    retry: (count, error) => !(error instanceof ApiError) && count < 2,
  });

export const useEmployeeDay = (id: number, date: string) =>
  useQuery({
    queryKey: dailyKeys.employee(id, date), queryFn: () => dailyProgressApi.employee(id, date),
    retry: (count, error) => !(error instanceof ApiError) && count < 2,
  });

/** Saves one remark; the page reloads the day on success and on a stale / locked answer. */
export function useSaveRemark(date: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (input: DailyRemarkInput) => dailyProgressApi.saveRemark(input),
    onSettled: () => client.invalidateQueries({ queryKey: dailyKeys.me(date) }),
  });
}

/** The message to show for a failed daily-progress read. A 403 is a permission message even when the
 * route was reached (the screens are a convenience; the API decides). */
export function readErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return "You do not have permission to view this daily progress.";
    if (error.status === 404) return error.message || "This daily progress was not found.";
    return error.message;
  }
  return "Something went wrong. Try again.";
}

/** The message to show for a failed remark save. */
export function remarkErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 409 && error.code === "month_finalized") {
      return "This month's KRA is finalized, so remarks can no longer be added or changed.";
    }
    if (error.status === 409) {
      return "This remark was changed meanwhile (another window or device). The latest version has been loaded; review it and save again if you still want to change it.";
    }
    if (error.status === 403) return "Only the employee can write a remark on their own daily progress.";
    const field = Object.values(error.fields ?? {}).flat()[0];
    return field ?? error.message;
  }
  return "Something went wrong. Try again.";
}
