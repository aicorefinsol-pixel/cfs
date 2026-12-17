/** The API layer for the 16 Stage B endpoints, the query hooks, and the client-side checks.
 * Every check mirrors a server rule; the server cases are in backend tests/client_policy. */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { ApiError } from "../../api/apiClient";
import { server } from "../../test/server";
import {
  insuranceClientApi, insuranceCompanyApi, insurancePolicyApi, insuranceRenewalApi,
} from "./clientPolicyApi";
import {
  clientDuplicatesFrom, daysBetween, expiryText, isIsoDate, isMonth, mobileError, policyNumberError,
  policyNumberKey, portalUrlError, unplacedFieldErrors,
} from "./clientPolicyLabels";
import { clientPolicyKeys, useCreateInsuranceClient, useInsurancePolicyAction, useRenewalSummary } from "./clientPolicyQueries";
import { CLIENT, COMPANY, SUMMARY, capture, page, policyWith, type Captured } from "./clientPolicy.fixtures";
import { describeChanges } from "./ClientPolicyShared";

describe("API layer: every Stage B endpoint, method and body", () => {
  it("calls the 16 endpoints with the right method, path, query and body", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    const policy = policyWith();
    server.use(
      http.all(/\/api\/v1\/insurance\/(companies|clients|policies)\//, async (info) => {
        await record(info);
        const path = new URL(info.request.url).pathname;
        const isList = /\/(companies|clients|policies)\/$/.test(path) && info.request.method === "GET";
        if (path.endsWith("/history/")) return HttpResponse.json([]);
        if (path.includes("/companies/")) return HttpResponse.json(isList ? [COMPANY] : COMPANY);
        if (path.includes("/clients/")) return HttpResponse.json(isList ? page([CLIENT]) : CLIENT);
        return HttpResponse.json(isList ? page([policy]) : policy);
      }),
      http.get("*/api/v1/insurance/renewals/summary/", async (info) => { await record(info); return HttpResponse.json(SUMMARY); }),
    );
    const term = { premium_amount: "26,500", premium_frequency: "ANNUAL" as const, sum_insured: null, start_date: "2027-01-01", expiry_date: "2027-12-31" };

    await insuranceCompanyApi.list(true);
    await insuranceCompanyApi.create({ name: "Care", portal_url: "https://care.example.com" });
    await insuranceCompanyApi.get(3);
    await insuranceCompanyApi.update(3, { is_active: false });
    await insuranceClientApi.list({ q: "kav", active: true, page: 2 });
    await insuranceClientApi.create({ name: "A", mobile: "9876543210", confirm_duplicate: true });
    await insuranceClientApi.get(9);
    await insuranceClientApi.update(9, { version: 2, email: "a@b.co" });
    await insuranceClientApi.history(9);
    await insuranceClientApi.setActive(9, 2, false);
    await insuranceClientApi.linkProspect(9, 2, 77);
    await insuranceClientApi.unlinkProspect(9, 3);
    await insurancePolicyApi.list({ bucket: "days_1_7", status: "ACTIVE", page: 1 });
    await insurancePolicyApi.create({ client: 9, company: 3, insurance_type: 12, policy_number: "X-1", ...term });
    await insurancePolicyApi.get(40);
    await insurancePolicyApi.update(40, { version: 3, portal_name: "P" });
    await insurancePolicyApi.history(40);
    await insurancePolicyApi.renew(40, { version: 3, ...term });
    await insurancePolicyApi.action(40, "lapse", 3);
    await insurancePolicyApi.action(40, "cancel", 3);
    await insurancePolicyApi.action(40, "reinstate", 3);
    await insuranceRenewalApi.summary("2026-12");

    const lines = seen.map((s) => `${s.method} ${s.url.pathname}${s.url.search}`);
    expect(lines).toEqual([
      "GET /api/v1/insurance/companies/?active=true",
      "POST /api/v1/insurance/companies/",
      "GET /api/v1/insurance/companies/3/",
      "PATCH /api/v1/insurance/companies/3/",
      "GET /api/v1/insurance/clients/?q=kav&active=true&page=2",
      "POST /api/v1/insurance/clients/",
      "GET /api/v1/insurance/clients/9/",
      "PATCH /api/v1/insurance/clients/9/",
      "GET /api/v1/insurance/clients/9/history/",
      "POST /api/v1/insurance/clients/9/active/",
      "POST /api/v1/insurance/clients/9/link-prospect/",
      "POST /api/v1/insurance/clients/9/unlink-prospect/",
      "GET /api/v1/insurance/policies/?bucket=days_1_7&status=ACTIVE&page=1",
      "POST /api/v1/insurance/policies/",
      "GET /api/v1/insurance/policies/40/",
      "PATCH /api/v1/insurance/policies/40/",
      "GET /api/v1/insurance/policies/40/history/",
      "POST /api/v1/insurance/policies/40/renew/",
      "POST /api/v1/insurance/policies/40/lapse/",
      "POST /api/v1/insurance/policies/40/cancel/",
      "POST /api/v1/insurance/policies/40/reinstate/",
      "GET /api/v1/insurance/renewals/summary/?month=2026-12",
    ]);
    const body = (i: number) => seen[i].body;
    expect(body(3)).toEqual({ is_active: false });
    expect(body(5)).toEqual({ name: "A", mobile: "9876543210", confirm_duplicate: true });
    expect(body(7)).toEqual({ version: 2, email: "a@b.co" });
    expect(body(9)).toEqual({ version: 2, active: false });
    expect(body(10)).toEqual({ version: 2, prospect: 77 });
    expect(body(11)).toEqual({ version: 3 });
    expect(body(17)).toEqual({ version: 3, ...term });
    expect(body(18)).toEqual({ version: 3 });
    // Exactly the 16 Stage B routes are exercised.
    const routes = new Set(seen.map((s) => s.url.pathname.replace(/\/\d+\//g, "/:id/")));
    expect(routes.size).toBe(16);
  });

  it("turns the server's error shape into an ApiError with code and fields", async () => {
    server.use(http.post("*/api/v1/insurance/clients/", () => HttpResponse.json({
      code: "duplicate_client_found", message: "An Insurance client with the same name or mobile number already exists.",
      fields: { duplicates: [{ id: 4, name: "Kavita", mobile: "9876543210", is_active: true, matched_on: ["mobile"] }] },
    }, { status: 409 })));
    const error = await insuranceClientApi.create({ name: "K", mobile: "9876543210" }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(409);
    expect(clientDuplicatesFrom(error)).toEqual([{ id: 4, name: "Kavita", mobile: "9876543210", is_active: true, matched_on: ["mobile"] }]);
    expect(clientDuplicatesFrom(new ApiError(409, "version_conflict", "x"))).toBeNull();
  });
});

function wrapper(client: QueryClient) {
  return ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

describe("query hooks", () => {
  it("loads the renewal summary for a month", async () => {
    const months: (string | null)[] = [];
    server.use(http.get("*/api/v1/insurance/renewals/summary/", ({ request }) => {
      months.push(new URL(request.url).searchParams.get("month"));
      return HttpResponse.json(SUMMARY);
    }));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { result } = renderHook(() => useRenewalSummary("2026-11"), { wrapper: wrapper(qc) });
    await waitFor(() => expect(result.current.data).toEqual(SUMMARY));
    expect(months).toEqual(["2026-11"]);
  });

  it("puts a created client in the cache and refreshes client lists", async () => {
    server.use(http.post("*/api/v1/insurance/clients/", () => HttpResponse.json(CLIENT, { status: 201 })));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    qc.setQueryData(clientPolicyKeys.clientList({ page: 1 }), page([]));
    const { result } = renderHook(() => useCreateInsuranceClient(), { wrapper: wrapper(qc) });
    await act(async () => { await result.current.mutateAsync({ name: "Kavita Sharma", mobile: "9876543210" }); });
    expect(qc.getQueryData(clientPolicyKeys.client(CLIENT.id))).toEqual(CLIENT);
    expect(qc.getQueryState(clientPolicyKeys.clientList({ page: 1 }))?.isInvalidated).toBe(true);
  });

  it("after a lifecycle action, refreshes the renewal counts and the client's policy count", async () => {
    const lapsed = policyWith({ status: "LAPSED", status_label: "Lapsed", version: 4 });
    server.use(http.post("*/api/v1/insurance/policies/40/lapse/", () => HttpResponse.json(lapsed)));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    qc.setQueryData(clientPolicyKeys.summary(""), SUMMARY);
    qc.setQueryData(clientPolicyKeys.client(CLIENT.id), CLIENT);
    const { result } = renderHook(() => useInsurancePolicyAction(40), { wrapper: wrapper(qc) });
    await act(async () => { await result.current.mutateAsync({ action: "lapse", version: 3 }); });
    expect(qc.getQueryData(clientPolicyKeys.policy(40))).toEqual(lapsed);
    expect(qc.getQueryState(clientPolicyKeys.summary(""))?.isInvalidated).toBe(true);
    expect(qc.getQueryState(clientPolicyKeys.client(CLIENT.id))?.isInvalidated).toBe(true);
  });

  it("surfaces a server error from a mutation", async () => {
    server.use(http.post("*/api/v1/insurance/policies/40/cancel/", () => HttpResponse.json(
      { code: "invalid_state", message: "Only an active policy that has not expired can be cancelled.", fields: {} }, { status: 409 })));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const { result } = renderHook(() => useInsurancePolicyAction(40), { wrapper: wrapper(qc) });
    act(() => result.current.mutate({ action: "cancel", version: 3 }));
    await waitFor(() => expect(result.current.isError).toBe(true));
    expect((result.current.error as ApiError).code).toBe("invalid_state");
  });
});

describe("client-side checks (mirror the server)", () => {
  it.each([["9876543210"], ["+91 98765-43210"], ["098765 43210"], ["(0141) 222-3344"], ["+1 650 555 0100"]])("accepts mobile %j", (m) =>
    expect(mobileError(m)).toBeNull());
  it.each([[""], ["abc"], ["98765x43210"], ["12345"], ["+1234567890123456"]])("refuses mobile %j", (m) =>
    expect(mobileError(m)).not.toBeNull());

  it.each([[""], ["https://portal.example.com"], ["https://portal.example.com/login?x=1"]])("accepts portal URL %j", (u) =>
    expect(portalUrlError(u)).toBeNull());
  it.each([["http://portal.example.com"], ["portal.example.com"], ["ftp://x.example.com"], ["https://user:pw@portal.example.com"], ["https://user@portal.example.com"]])(
    "refuses portal URL %j", (u) => expect(portalUrlError(u)).not.toBeNull());

  it("checks and normalises policy numbers like the server", () => {
    expect(policyNumberError("SH/2026-0001")).toBeNull();
    expect(policyNumberError("")).toBe("Enter the policy number.");
    expect(policyNumberError("", false)).toBeNull();
    expect(policyNumberError("AB#12")).not.toBeNull();
    expect(policyNumberError("--//")).not.toBeNull();
    expect(policyNumberError("A".repeat(101))).not.toBeNull();
    expect(policyNumberKey("sh/2026-0001")).toBe(policyNumberKey("SH 2026 0001"));
    expect(policyNumberKey(" sh.2026.0001 ")).toBe("SH20260001");
  });

  it("validates dates and months", () => {
    expect(isIsoDate("2026-02-28")).toBe(true);
    expect(isIsoDate("2026-02-30")).toBe(false);
    expect(isIsoDate("26-02-01")).toBe(false);
    expect(isMonth("2026-11")).toBe(true);
    for (const bad of ["2026-13", "2026-1", "26-11", "2026/11", "1899-12"]) expect(isMonth(bad)).toBe(false);
  });

  it("describes expiry relative to the server's IST date", () => {
    expect(daysBetween("2026-11-10", "2026-11-17")).toBe(7);
    expect(expiryText("2026-11-10", "2026-11-10")).toBe("Expires today");
    expect(expiryText("2026-11-10", "2026-11-09")).toBe("Expired 1 day ago");
    expect(expiryText("2026-11-10", "2026-12-10")).toBe("Expires in 30 days");
  });

  it("lists API field errors the form cannot place next to a field", () => {
    const error = new ApiError(400, "validation_error", "Check the fields.", { pan: ["Unknown field."], name: ["Required."], duplicates: [] });
    expect(unplacedFieldErrors(error, ["name"])).toEqual(["pan: Unknown field."]);
  });

  it("describes history changes as old → new", () => {
    expect(describeChanges({ fields: { status: { old: "ACTIVE", new: "LAPSED" } } })).toEqual(["Status: Active → Lapsed"]);
    expect(describeChanges({ fields: { source_prospect: { old: null, new: { id: 7, serial: "IP-000007", name: "Kavita" } } } }))
      .toEqual(["Linked prospect: — → IP-000007 · Kavita"]);
    expect(describeChanges({
      old: { sequence: 1, policy_number: "A-1", premium_amount: "24000.00", premium_frequency: "ANNUAL", sum_insured: null, start_date: "2026-01-01", expiry_date: "2026-12-31" },
      new: { sequence: 2, policy_number: "A-1", premium_amount: "26500.00", premium_frequency: "ANNUAL", sum_insured: null, start_date: "2027-01-01", expiry_date: "2027-12-31" },
    })).toEqual([
      "Annual premium: ₹24,000 → ₹26,500",
      "Start date: 01 Jan 2026 → 01 Jan 2027",
      "Expiry date: 31 Dec 2026 → 31 Dec 2027",
      "New term #2",
    ]);
    expect(describeChanges({ values: {}, duplicate_confirmed: [4, 5] })).toEqual(["Saved after confirming a possible duplicate of client #4, #5"]);
  });
});
