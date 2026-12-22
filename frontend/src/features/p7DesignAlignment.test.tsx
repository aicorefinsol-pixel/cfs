/** P7 (27 Oct 2026): the design review of kra-performance-preview.zip applied to the four P1–P5
 * screens - page header, summary figures counted from the page's own data, status pills, status
 * tabs with counts and the reviewer "review focus" card. No figure is a target or made up. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { IapScheduled, KraGovernance, ScheduleEvent, VerificationRule } from "../api/types";
import { server, signedInAs, signedInAsRoles } from "../test/server";
import { renderApp, renderWithProviders } from "../test/utils";
import { GovernancePanel } from "./performance/GovernancePanel";
import { istDate, toIstIso } from "./schedule/scheduleTime";

const DAY = 86_400_000;
const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const RM = () => signedInAsRoles("Employee", "Relationship Manager");
const tile = (region: HTMLElement, name: string) => within(region).getByRole("group", { name });

describe("Verification rules: header and summary (P7)", () => {
  const rule = (category: string, mode: "DEPARTMENT" | "ASSIGNED", verifiers: number): VerificationRule => ({
    category, label: category, protected_departments: [{ code: "OPS", name: "Operations" }], mode, version: 1, updated_by: null,
    updated_at: null, last_reason: "", assignments: [], role_note: "",
    current_verifiers: Array.from({ length: verifiers }, (_, i) => ({ employee: i + 1, name: `V${i}`, department: "OPS" })) });

  it("counts the rules by mode and flags a category nobody can verify", async () => {
    server.use(signedInAs("Admin"),
      http.get("*/api/v1/verification-rules/", () => HttpResponse.json([rule("SIP", "DEPARTMENT", 2), rule("LOAN", "DEPARTMENT", 0), rule("KYC", "ASSIGNED", 1)])));
    renderApp("/admin/verification-rules");
    expect(await screen.findByRole("heading", { level: 1, name: "Verification rules" })).toBeInTheDocument();
    expect(screen.getByText("Administration · Verification")).toBeInTheDocument();
    const summary = screen.getByRole("region", { name: "Verification summary" });
    expect(await within(summary).findByRole("group", { name: "Categories: 3" })).toBeInTheDocument();
    expect(tile(summary, "Whole department: 2")).toBeInTheDocument();
    expect(tile(summary, "Assigned members only: 1")).toBeInTheDocument();
    expect(tile(summary, "Without a verifier: 1")).toBeInTheDocument();
  });
});

describe("My schedule: header, summary and status pills (P7)", () => {
  const at = (offsetDays: number, hhmm: string) => toIstIso(istDate(new Date(Date.now() + offsetDays * DAY)), hhmm);
  const base: ScheduleEvent = { kind: "APPOINTMENT", id: 1, title: "Review", starts_at: at(2, "11:00"), ends_at: at(2, "12:00"),
    status: "SCHEDULED", mode: "IN_PERSON", location: "", client: null, lead: null, iap: null, version: 1 };
  const EVENTS: ScheduleEvent[] = [
    base,
    { ...base, id: 2, starts_at: at(-3, "11:00"), ends_at: at(-3, "12:00") }, // past, still scheduled
    { ...base, id: 3, starts_at: at(-2, "11:00"), ends_at: at(-2, "12:00"), status: "COMPLETED" },
  ];

  it("counts upcoming bookings and past bookings waiting for an update", async () => {
    server.use(RM(), http.get("*/api/v1/my-schedule/", () => HttpResponse.json(EVENTS)));
    renderApp("/crm/my-schedule");
    expect(await screen.findByRole("heading", { level: 1, name: "My schedule" })).toBeInTheDocument();
    const summary = screen.getByRole("region", { name: "Schedule summary" });
    expect(await within(summary).findByRole("group", { name: "Next 7 days: 1" })).toBeInTheDocument();
    expect(tile(summary, "Waiting for an update: 1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "List" }));
    const table = await screen.findByRole("table", { name: "My schedule" });
    expect(within(table).getAllByText("Scheduled").length).toBeGreaterThan(0);
  });
});

describe("Scheduled IAPs: status tabs with counts (P7)", () => {
  const plan = (id: number, status: IapScheduled["status"], offsetDays: number): IapScheduled => ({
    id, iap: 4, company: `Co ${id}`, starts_at: toIstIso(istDate(new Date(Date.now() + offsetDays * DAY)), "10:00"),
    ends_at: toIstIso(istDate(new Date(Date.now() + offsetDays * DAY)), "12:00"), topic: "", venue: "", mode: "IN_PERSON",
    expected_attendees: null, notes: "", status, cancel_reason: "", filed_session: status === "FILED" ? 9 : null,
    created_at: "2026-10-20T10:00:00Z", version: 1 });

  it("loads the plans once and filters them by tab", async () => {
    const asked: (string | null)[] = [];
    server.use(RM(),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json({ product_categories: [], activity_kinds: [], meeting_modes: [], iap_types: [], iap_steps: [], iap_min_attendees: 5 })),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([]))),
      http.get("*/api/v1/crm/iap-schedule/", ({ request }) => {
        asked.push(new URL(request.url).searchParams.get("status"));
        return HttpResponse.json([plan(1, "SCHEDULED", 3), plan(2, "SCHEDULED", -1), plan(3, "FILED", -5), plan(4, "CANCELLED", -2)]);
      }));
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    const tabs = await screen.findByRole("tablist", { name: "Scheduled IAP status" });
    expect(await within(tabs).findByRole("tab", { name: "Scheduled (2)" })).toHaveAttribute("aria-selected", "true");
    const summary = screen.getByRole("region", { name: "Scheduled IAP summary" });
    expect(tile(summary, "Ready to submit: 1")).toBeInTheDocument();
    expect(tile(summary, "Upcoming: 1")).toBeInTheDocument();
    const table = screen.getByRole("table", { name: "Scheduled IAP sessions" });
    expect(within(table).getByText("Ready to submit")).toBeInTheDocument();
    expect(within(table).queryByText("Co 3")).not.toBeInTheDocument();
    await userEvent.click(within(tabs).getByRole("tab", { name: "Held and filed (1)" }));
    expect(await within(table).findByText("Co 3")).toBeInTheDocument();
    expect(within(table).queryByText("Co 1")).not.toBeInTheDocument();
    expect(asked).toEqual([null]); // one request, no status filter
  });
});

describe("KRA reviewer panel as a review-focus card (P7)", () => {
  it("shows one titled section per kind of information with its count", async () => {
    const body: KraGovernance = { status: "UNDER_REVIEW",
      pending_items: [{ kind: "TRANSACTION_UNVERIFIED", count: 2, ids: [5, 6], message: "Business transactions are still waiting for verification." },
        { kind: "IAP_UNDECIDED", count: 1, ids: [8], message: "IAP sessions are waiting for HR." }],
      source_changes: { checked: true, reason: "", changes: [] }, post_finalize_changes: [],
      r12_shadow: { component: "R12 IAPs", mode: "EXCLUDE_REJECTED", count: 2, verified_only_count: 1, difference: -1,
        not_counted_under_verified_only: [8], review_due_on: "2026-11-30" } };
    server.use(signedInAs("HR"), http.get("*/api/v1/performance/months/7/governance/", () => HttpResponse.json(body)));
    renderWithProviders(<GovernancePanel monthId={7} />);
    const card = await screen.findByRole("region", { name: "Reviewer information" });
    expect(within(card).getByRole("heading", { name: "Review focus" })).toBeInTheDocument();
    const pending = within(card).getByRole("region", { name: "Waiting for a decision" });
    expect(within(pending).getByLabelText("3 items")).toBeInTheDocument();
    expect(within(card).getByRole("region", { name: "R12 IAP counting (shadow comparison)" })).toHaveTextContent("Review due 30 Nov 2026.");
    expect(within(card).queryByRole("region", { name: "Changed after finalization" })).not.toBeInTheDocument();
  });
});
