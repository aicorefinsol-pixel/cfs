/** Monthly KRA review screen (HR / Admin): every action is sent to the real Phase 7.3 endpoint
 * with the month's version and the required fields, buttons follow permissions and states, the
 * backend's answer (the refreshed month) is shown, and its errors are shown as sent. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import type { KraReviewMonth, RoleName } from "../../api/types";
import { makeMe, server, signedInAs, signedInWithPerms } from "../../test/server";
import { renderApp } from "../../test/utils";

const BASE: KraReviewMonth = {
  id: 7, employee: 42, employee_name: "Rahul Verma", is_own_month: false, year: 2026, month: 11,
  status: "CALCULATED", version: 4, plan_version: 3, cutoff_at: "2026-12-01T00:00:00+05:30", provisional: false,
  max_points_applicable: "10.000000", auto_total: "6.800000", adjustment_total: "0.000000", deduction_total: "0.000000",
  final_total: "6.800000", scaled_total: "6.800000", band: "Needs Improvement", band_ceiling: "",
  deduction_cap: { limit_pct: "50.00", base_points: "6.800000", limit_points: "3.400000", eligible_points: "0.000000", applied: false },
  deduction_rules: [
    { id: 11, code: "DELAYED_SYSTEM_UPDATE", name: "Delayed system update", kind: "PERCENT_RANGE", scope: "KPI", min_pct: "10.00", max_pct: "30.00" },
    { id: 12, code: "DATA_INCONSISTENCY", name: "Data inconsistency", kind: "PERCENT_RANGE", scope: "OVERALL", min_pct: "10.00", max_pct: "40.00" },
  ],
  reopen_count: 0, reviewed_by: null, reviewed_at: null, finalized_by: null, finalized_at: null,
  kpis: [
    {
      kpi_id: 1, code: "ACCURACY", name: "Accuracy", weight: "3.00", not_applicable: false, na_reason: "",
      achievement_pct: "100.000000", benchmark_pct: "100.000000", auto_points: "3.000000", adjustment_points: "0.000000",
      deduction_points: "0.000000", final_points: "3.000000", points_before_deductions: "3.000000", hr_marked_na: false,
      adjustment_applied: false, latest_adjustment_id: null, adjustments: [],
      components: [{
        component_id: 101, label: "Feed upload", source_type: "RESPONSIBILITY", applicable: true, na_reason: "",
        normalized_share: "1.000000", achievement_pct: "100.000000", manual_achievement_pct: null, entered_by: null, entered_at: null,
        on_time_count: 4, late_count: 1, overdue_count: 0, excluded_count: 0, deduction_points: "0.000000", hr_reason: "",
      }],
    },
    {
      kpi_id: 2, code: "COMPLIANCE", name: "Compliance", weight: "1.50", not_applicable: false, na_reason: "",
      achievement_pct: null, benchmark_pct: "100.000000", auto_points: "0.000000", adjustment_points: "0.000000",
      deduction_points: "0.000000", final_points: "0.000000", points_before_deductions: "0.000000", hr_marked_na: false,
      adjustment_applied: false, latest_adjustment_id: null, adjustments: [],
      components: [{
        component_id: 202, label: "HR COMPLIANCE", source_type: "MANUAL_ENTRY", applicable: false, na_reason: "AWAITING_HR_ENTRY",
        normalized_share: null, achievement_pct: null, manual_achievement_pct: null, entered_by: null, entered_at: null,
        on_time_count: 0, late_count: 0, overdue_count: 0, excluded_count: 0, deduction_points: "0.000000", hr_reason: "",
      }],
    },
  ],
  deduction_applications: [],
  deduction_lines: [],
  blockers: [{ kind: "MANUAL_ENTRY_MISSING", component: "HR COMPLIANCE", component_id: 202, message: "HR COMPLIANCE: enter the HR score or mark it not applicable." }],
};
const month = (over: Partial<KraReviewMonth> = {}): KraReviewMonth => ({ ...BASE, ...over });

type Call = { path: string; body: Record<string, unknown> };

/** GET answers `current()`; every POST is recorded and answered by `reply` (default: the current
 * month with the version bumped). */
function serve(initial: KraReviewMonth, reply?: (call: Call) => Response | KraReviewMonth) {
  let current = initial;
  const calls: Call[] = [];
  let gets = 0;
  server.use(
    http.get("*/api/v1/performance/months/:id/", () => { gets += 1; return HttpResponse.json(current); }),
    http.post("*/api/v1/performance/months/calculate/", async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      calls.push({ path: "calculate/", body });
      current = { ...current, version: current.version + 1 };
      return HttpResponse.json(current);
    }),
    http.post("*/api/v1/performance/months/7/*", async ({ request }) => {
      const path = new URL(request.url).pathname.replace("/api/v1/performance/months/7/", "");
      const body = (await request.json()) as Record<string, unknown>;
      const call = { path, body };
      calls.push(call);
      const answer = reply ? reply(call) : { ...current, version: current.version + 1 };
      if (answer instanceof Response) return answer;
      current = answer;
      return HttpResponse.json(answer, { status: path === "deductions/" ? 201 : 200 });
    }),
  );
  return { calls, gets: () => gets, set: (next: KraReviewMonth) => { current = next; } };
}

/** An HR login WITHOUT the two HR authority permissions (what an Admin or an old HR login would see). */
const withoutHrAuthority = () =>
  makeMe("HR").permissions.filter(
    (p: string) => !["performance.configure_hr_kpis", "performance.review_hr_performance"].includes(p),
  );

const open = async (role: RoleName = "HR", permissions?: string[]) => {
  server.use(permissions ? signedInWithPerms(permissions, role) : signedInAs(role));
  renderApp("/performance/months/7");
  return screen.findByRole("heading", { name: "KRA month · November 2026" });
};
const actions = () => screen.queryByRole("region", { name: "Review actions" }) ?? screen.queryByLabelText("Review actions");
const button = (name: string | RegExp) => screen.queryByRole("button", { name });
const dialog = () => screen.getByRole("dialog");

describe("Monthly KRA review (HR / Admin)", () => {
  it("shows the 10-point score, applicable points, band, N/A reasons and the deduction cap", async () => {
    serve(month({
      status: "FINALIZED", max_points_applicable: "8.500000", final_total: "7.800000", scaled_total: "9.176471", band: "High Performer",
      kpis: [BASE.kpis[0], {
        ...BASE.kpis[1], not_applicable: true, na_reason: "ALL_COMPONENTS_NA", hr_marked_na: true,
        components: [{ ...BASE.kpis[1].components![0], na_reason: "HR_MARKED_NA", hr_reason: "Compliance audit moved to Q1" }],
      }],
      blockers: [],
    }));
    await open();
    const totals = screen.getByLabelText("Totals");
    expect(within(totals).getByText("9.18")).toBeInTheDocument();
    expect(within(totals).getByText("High Performer")).toBeInTheDocument();
    expect(within(totals).getByText(/of 8\.50 applicable points/)).toBeInTheDocument();
    expect(within(totals).getByText(/at most 50\.00% \(3\.40 of 6\.80 points\)/)).toBeInTheDocument();
    const kpis = screen.getByRole("table", { name: "KPI points" });
    expect(within(kpis).getByText("N/A · All components not applicable")).toBeInTheDocument();
    expect(within(kpis).getByText("N/A · Marked not applicable by HR")).toBeInTheDocument();
    expect(within(kpis).getByText("HR reason: Compliance audit moved to Q1")).toBeInTheDocument();
  });

  it("calculated month: recalculate, HR score and N/A (reason of 15+ characters), submit", async () => {
    const api = serve(month());
    await open();
    expect(button("Finalize")).toBeNull();
    expect(button("Apply deduction")).toBeNull();
    expect(button("Adjust Accuracy")).toBeNull(); // adjustments only under review

    await userEvent.click(screen.getByRole("button", { name: "Recalculate" }));
    await screen.findByText("Recalculate: saved.");
    expect(api.calls[0]).toEqual({ path: "calculate/", body: { employee: 42, year: 2026, month: 11 } });

    await userEvent.click(screen.getByRole("button", { name: "Mark HR COMPLIANCE not applicable" }));
    const save = within(dialog()).getByRole("button", { name: "Mark not applicable" });
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Not needed");
    expect(save).toBeDisabled(); // 10 characters: refused before sending
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), " this month");
    expect(save).toBeEnabled();
    await userEvent.click(save);
    await screen.findByText("Mark not applicable: saved.");
    expect(api.calls.at(-1)).toEqual({ path: "components/202/mark-na/", body: { version: 5, reason: "Not needed this month" } });

    await userEvent.click(screen.getByRole("button", { name: "Enter score for HR COMPLIANCE" }));
    await userEvent.type(within(dialog()).getByLabelText("Achievement %"), "120");
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Quarterly audit passed");
    expect(within(dialog()).getByRole("button", { name: "Save score" })).toBeDisabled();
    expect(within(dialog()).getByText("Enter an achievement % from 0 to 100.")).toBeInTheDocument();
    await userEvent.clear(within(dialog()).getByLabelText("Achievement %"));
    await userEvent.type(within(dialog()).getByLabelText("Achievement %"), "90");
    await userEvent.click(within(dialog()).getByRole("button", { name: "Save score" }));
    await screen.findByText("Save score: saved.");
    expect(api.calls.at(-1)).toEqual({
      path: "components/202/manual-entry/", body: { version: 6, achievement_pct: "90", reason: "Quarterly audit passed" },
    });

    await userEvent.click(screen.getByRole("button", { name: "Submit for review" }));
    await userEvent.click(within(dialog()).getByRole("button", { name: "Submit for review" }));
    await screen.findByText("Submit for review: saved.");
    expect(api.calls.at(-1)).toEqual({ path: "submit/", body: { version: 7 } });
  });

  it("a provisional month cannot be submitted yet", async () => {
    serve(month({ provisional: true }));
    await open();
    expect(screen.getByRole("button", { name: "Submit for review" })).toBeDisabled();
    expect(screen.getByText(/still running; recalculate it after month end/)).toBeInTheDocument();
  });

  it("under review: gap decision, adjustment, deduction with range checks, reversal, return and finalize", async () => {
    const gap = { kind: "UNDECIDED_GAP", component: "Feed upload", occurrence_id: 55, message: "Generation gap 55 (Feed upload): decide." };
    const api = serve(month({ status: "UNDER_REVIEW", blockers: [gap] }), (call) => {
      const version = Number(call.body.version) + 1;
      if (call.path === "deductions/") {
        return month({
          status: "UNDER_REVIEW", version, blockers: [], deduction_total: "0.600000", final_total: "6.200000", scaled_total: "6.200000",
          deduction_applications: [{
            id: 90, rule_id: 11, rule_code: "DELAYED_SYSTEM_UPDATE", rule_name: "Delayed system update", kind: "PERCENT_RANGE", scope: "KPI",
            kpi_id: 1, component_id: null, percent: "20.00", ceiling_band: "", evidence: "Ticket 42", reason: "Late CRM update",
            applied_by: 1, applied_at: "2026-12-04T10:00:00+05:30", reverses: null, reversed_by: null, active: true,
          }],
        });
      }
      return month({ status: "UNDER_REVIEW", version, blockers: [] });
    });
    await open();
    expect(screen.getByRole("button", { name: "Finalize" })).toBeDisabled(); // open blocker
    expect(button("Recalculate")).toBeNull();
    expect(button("Submit for review")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Decide" }));
    expect(within(dialog()).getByRole("button", { name: "Save decision" })).toBeDisabled();
    await userEvent.click(within(dialog()).getByRole("combobox", { name: "Decision" }));
    await userEvent.click(await screen.findByRole("option", { name: "Confirmed system issue (excluded)" }));
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Scheduler outage on 12 Nov");
    await userEvent.click(within(dialog()).getByRole("button", { name: "Save decision" }));
    await screen.findByText("Save decision: saved.");
    expect(api.calls.at(-1)).toEqual({
      path: "gap-decisions/", body: { version: 4, occurrence: 55, decision: "SYSTEM_ISSUE_EXCLUDE", reason: "Scheduler outage on 12 Nov" },
    });
    expect(screen.getByRole("button", { name: "Finalize" })).toBeEnabled();

    await userEvent.click(screen.getByRole("button", { name: "Adjust Accuracy" }));
    const points = within(dialog()).getByLabelText(/New KPI points/);
    expect(points).toHaveValue("3.000000");
    await userEvent.clear(points);
    await userEvent.type(points, "3.5");
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Client escalation handled");
    expect(within(dialog()).getByRole("button", { name: "Save adjustment" })).toBeDisabled(); // above the 3.00 maximum
    await userEvent.clear(points);
    await userEvent.type(points, "2.5");
    await userEvent.click(within(dialog()).getByRole("button", { name: "Save adjustment" }));
    await screen.findByText("Save adjustment: saved.");
    expect(api.calls.at(-1)).toEqual({ path: "kpis/1/adjust/", body: { version: 5, points: "2.5", reason: "Client escalation handled" } });

    await userEvent.click(screen.getByRole("button", { name: "Apply deduction" }));
    await userEvent.click(within(dialog()).getByRole("combobox", { name: "Deduction rule" }));
    await userEvent.click(await screen.findByRole("option", { name: /Delayed system update/ }));
    await userEvent.type(within(dialog()).getByLabelText("Percentage"), "35");
    await userEvent.click(within(dialog()).getByRole("combobox", { name: "KPI" }));
    await userEvent.click(await screen.findByRole("option", { name: "Accuracy" }));
    await userEvent.type(within(dialog()).getByLabelText(/Evidence/), "Ticket 42");
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Late CRM update");
    expect(within(dialog()).getByRole("button", { name: "Apply deduction" })).toBeDisabled(); // 35 > 30
    expect(within(dialog()).getByText("Enter a percentage from 10 to 30.")).toBeInTheDocument();
    await userEvent.clear(within(dialog()).getByLabelText("Percentage"));
    await userEvent.type(within(dialog()).getByLabelText("Percentage"), "20");
    await userEvent.click(within(dialog()).getByRole("button", { name: "Apply deduction" }));
    await screen.findByText("Apply deduction: saved.");
    expect(api.calls.at(-1)).toEqual({
      path: "deductions/",
      body: { version: 6, rule: 11, percent: "20", kpi: 1, evidence: "Ticket 42", reason: "Late CRM update" },
    });
    const records = screen.getByRole("table", { name: "Deduction records" });
    expect(within(records).getByText("Ticket 42")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Reverse Delayed system update" }));
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Applied to the wrong month");
    await userEvent.click(within(dialog()).getByRole("button", { name: "Reverse deduction" }));
    await screen.findByText("Reverse deduction: saved.");
    expect(api.calls.at(-1)).toEqual({ path: "deductions/90/reverse/", body: { version: 7, reason: "Applied to the wrong month" } });

    await userEvent.click(screen.getByRole("button", { name: "Return for recalculation" }));
    expect(within(dialog()).getByRole("button", { name: "Return for recalculation" })).toBeDisabled(); // reason required
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Late completion arrived");
    await userEvent.click(within(dialog()).getByRole("button", { name: "Return for recalculation" }));
    await screen.findByText("Return for recalculation: saved.");
    expect(api.calls.at(-1)?.path).toBe("return/");
    expect(api.calls.at(-1)?.body).toMatchObject({ reason: "Late completion arrived" });

  }, 20000);

  it("finalize sends only the version and shows the finalized month", async () => {
    const api = serve(month({ status: "UNDER_REVIEW", blockers: [] }), () => month({ status: "FINALIZED", version: 5, blockers: [], finalized_at: "2026-12-05T10:00:00+05:30" }));
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Finalize" }));
    expect(within(dialog()).getByText(/6\.80 of 10, band Needs Improvement/)).toBeInTheDocument();
    await userEvent.click(within(dialog()).getByRole("button", { name: "Finalize" }));
    await screen.findByText("Finalize: saved.");
    expect(api.calls).toEqual([{ path: "finalize/", body: { version: 4 } }]);
    expect(screen.getByText(/^Rahul Verma · Finalized/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reopen" })).toBeInTheDocument(); // HR holds reopen
  });

  it("Admin: reopen with a required reason; no HR review actions", async () => {
    const api = serve(month({ status: "FINALIZED", blockers: [] }), () => month({ status: "UNDER_REVIEW", version: 5, blockers: [], reopen_count: 1 }));
    await open("Admin");
    expect(button("Recalculate")).toBeNull();
    expect(button("Apply deduction")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Reopen" }));
    expect(within(dialog()).getByRole("button", { name: "Reopen" })).toBeDisabled();
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Employee appeal accepted");
    await userEvent.click(within(dialog()).getByRole("button", { name: "Reopen" }));
    await screen.findByText("Reopen: saved.");
    expect(api.calls).toEqual([{ path: "reopen/", body: { version: 4, reason: "Employee appeal accepted" } }]);
    // Under review now: Admin has neither manage nor finalize permission, so nothing is offered.
    expect(button("Finalize")).toBeNull();
    expect(button("Return for recalculation")).toBeNull();
    expect(button(/^Adjust/)).toBeNull();
  });

  it("a month finalized before the 50% cap rule is shown as stored", async () => {
    serve(month({
      status: "FINALIZED", blockers: [], deduction_total: "6.240000", final_total: "1.560000",
      deduction_cap: { limit_pct: "50.00", base_points: "7.800000", limit_points: "3.900000", eligible_points: "6.240000", applied: false, in_force: false },
    }));
    await open();
    expect(screen.getByText(/Finalized before the 50% month deduction cap existed: shown exactly as stored \(6\.24 points deducted\)/)).toBeInTheDocument();
  });

  it("own month: no actions are offered and the reason is explained", async () => {
    serve(month({ is_own_month: true }));
    await open();
    expect(screen.getByText(/This is your own KRA month/)).toBeInTheDocument();
    expect(actions()).toBeNull();
    for (const name of ["Recalculate", "Submit for review", "Enter score for HR COMPLIANCE", "Mark HR COMPLIANCE not applicable"]) {
      expect(button(name)).toBeNull();
    }
  });

  it("shows the backend's refusals: field errors, self-review 403 and a stale version (409, reloaded)", async () => {
    let answer: () => Response = () => HttpResponse.json(
      { code: "validation_error", message: "Some fields are not valid.", fields: { reason: ["Explain why this is not applicable (at least 15 characters)."] } },
      { status: 400 });
    const api = serve(month(), () => answer());
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Mark HR COMPLIANCE not applicable" }));
    await userEvent.type(within(dialog()).getByLabelText(/Reason/), "Refused by the server");
    await userEvent.click(within(dialog()).getByRole("button", { name: "Mark not applicable" }));
    expect(await within(dialog()).findByText("Explain why this is not applicable (at least 15 characters).")).toBeInTheDocument();
    expect(within(dialog()).getByText("Some fields are not valid.")).toBeInTheDocument();
    await userEvent.click(within(dialog()).getByRole("button", { name: "Cancel" }));

    answer = () => HttpResponse.json({ code: "self_review_forbidden", message: "You cannot review your own KRA month.", fields: {} }, { status: 403 });
    await userEvent.click(screen.getByRole("button", { name: "Submit for review" }));
    await userEvent.click(within(dialog()).getByRole("button", { name: "Submit for review" }));
    expect(await within(dialog()).findByText("You cannot review your own KRA month.")).toBeInTheDocument();
    await userEvent.click(within(dialog()).getByRole("button", { name: "Cancel" }));

    const before = api.gets();
    answer = () => HttpResponse.json({ code: "version_conflict", message: "This record was changed by someone else.", fields: {} }, { status: 409 });
    await userEvent.click(screen.getByRole("button", { name: "Submit for review" }));
    await userEvent.click(within(dialog()).getByRole("button", { name: "Submit for review" }));
    expect(await within(dialog()).findByText(/This record was changed by someone else\. The month has been reloaded/)).toBeInTheDocument();
    await waitFor(() => expect(api.gets()).toBeGreaterThan(before));
  });

  for (const role of ["Employee", "Operations Manager", "Relationship Manager"] as RoleName[]) {
    it(`keeps ${role} out of the review screen`, async () => {
      serve(month());
      server.use(signedInAs(role));
      renderApp("/performance/months/7");
      expect(await screen.findByRole("heading", { name: /access/i })).toBeInTheDocument();
      expect(screen.queryByRole("heading", { name: "KRA month · November 2026" })).toBeNull();
    });
  }
});

describe("Calculate a KRA month from the list", () => {
  const page = { count: 0, next: null, previous: null, results: [] };
  const employee = {
    id: 42, employee_code: "E42", full_name: "Rahul Verma", email: "rahul@example.com", department: { id: 1, code: "OPS", name: "Operations" },
    reporting_manager: null, designation: "", date_of_joining: null, is_active: true, user: null, version: 1, created_at: "", updated_at: "",
  };
  const listHandlers = () => [
    http.get("*/api/v1/performance/months/", () => HttpResponse.json(page)),
    http.get("*/api/v1/departments/", () => HttpResponse.json([])),
    http.get("*/api/v1/employees/", () => HttpResponse.json({
      ...page, count: 2,
      // Asha (the signed-in HR user, id 1) is also an employee: her own month is not offered.
      results: [employee, { ...employee, id: 43, full_name: "Asha Verma", user: { id: 1, email: "asha@example.com", is_active: true } }],
    })),
    http.get("*/api/v1/performance/band-schemes/", () => HttpResponse.json([])),
  ];

  it("HR calculates an employee's month and lands on its review page", async () => {
    const api = serve(month());
    server.use(signedInAs("HR"), ...listHandlers());
    renderApp("/performance/months");
    await userEvent.click(await screen.findByRole("button", { name: "Calculate month" }));
    const box = screen.getByRole("dialog");
    await userEvent.click(within(box).getByRole("combobox", { name: "Employee" }));
    expect(screen.queryByRole("option", { name: "Asha Verma" })).toBeNull(); // no self-review
    await userEvent.click(await screen.findByRole("option", { name: "Rahul Verma" }));
    await userEvent.clear(within(box).getByLabelText("Year"));
    await userEvent.type(within(box).getByLabelText("Year"), "2026");
    await userEvent.click(within(box).getByRole("combobox", { name: "Month" }));
    await userEvent.click(await screen.findByRole("option", { name: "November" }));
    await userEvent.click(within(box).getByRole("button", { name: "Calculate" }));
    expect(await screen.findByRole("heading", { name: "KRA month · November 2026" })).toBeInTheDocument();
    expect(api.calls).toEqual([{ path: "calculate/", body: { employee: 42, year: 2026, month: 11 } }]);
  });

  it("shows the backend's refusal and offers nothing to Admin", async () => {
    server.use(signedInAs("HR"), ...listHandlers(), http.post("*/api/v1/performance/months/calculate/", () => HttpResponse.json(
      { code: "no_kra_plan", message: "No KPI plan applies to this employee on 30 Nov 2026.", fields: {} }, { status: 409 })));
    renderApp("/performance/months");
    await userEvent.click(await screen.findByRole("button", { name: "Calculate month" }));
    const box = screen.getByRole("dialog");
    await userEvent.click(within(box).getByRole("combobox", { name: "Employee" }));
    await userEvent.click(await screen.findByRole("option", { name: "Rahul Verma" }));
    await userEvent.click(within(box).getByRole("button", { name: "Calculate" }));
    expect(await within(box).findByText("No KPI plan applies to this employee on 30 Nov 2026.")).toBeInTheDocument();
  });

  it("defaults the dialog to the current month in IST, not the browser's time zone (N1)", async () => {
    const tz = process.env.TZ;
    process.env.TZ = "America/New_York";
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-10-31T19:30:00Z")); // 1 Nov 2026 01:00 IST; still 31 Oct in New York
    try {
      const api = serve(month());
      server.use(signedInAs("HR"), ...listHandlers());
      renderApp("/performance/months");
      await userEvent.click(await screen.findByRole("button", { name: "Calculate month" }));
      const box = screen.getByRole("dialog");
      await userEvent.click(within(box).getByRole("combobox", { name: "Employee" }));
      await userEvent.click(await screen.findByRole("option", { name: "Rahul Verma" }));
      await userEvent.click(within(box).getByRole("button", { name: "Calculate" }));
      await waitFor(() => expect(api.calls).toEqual([{ path: "calculate/", body: { employee: 42, year: 2026, month: 11 } }]));
    } finally {
      vi.useRealTimers();
      if (tz === undefined) delete process.env.TZ; else process.env.TZ = tz;
    }
  });

  it("Admin (no manage permission) sees no Calculate button", async () => {
    server.use(signedInAs("Admin"), ...listHandlers());
    renderApp("/performance/months");
    await screen.findByRole("table", { name: "KRA months" });
    expect(screen.queryByRole("button", { name: "Calculate month" })).toBeNull();
  });
});

describe("Acknowledgement per finalization (item M, 23 Oct 2026)", () => {
  it("shows that a re-finalized month is not yet acknowledged, with the earlier acknowledgement kept", async () => {
    serve(month({
      status: "FINALIZED", blockers: [], reopen_count: 1, finalized_at: "2026-12-08T10:00:00+05:30",
      current_acknowledged_at: null,
      acknowledgements: [{ finalization_round: 0, acknowledged_at: "2026-12-05T11:00:00+05:30", final_total: "6.800000", band: "Needs Improvement" }],
    }));
    await open();
    const ack = await screen.findByLabelText("Employee acknowledgement");
    expect(ack).toHaveTextContent("Not yet acknowledged by the employee for this finalization.");
    expect(ack).toHaveTextContent(/Earlier finalization 1 acknowledged on 5 Dec 2026, 11:00 am/);
    expect(ack).toHaveTextContent("band Needs Improvement");
  });

  it("shows the current acknowledgement", async () => {
    serve(month({ status: "FINALIZED", blockers: [], current_acknowledged_at: "2026-12-05T11:00:00+05:30",
      acknowledgements: [{ finalization_round: 0, acknowledged_at: "2026-12-05T11:00:00+05:30", final_total: "6.800000", band: "" }] }));
    await open();
    expect(await screen.findByLabelText("Employee acknowledgement")).toHaveTextContent(/Acknowledged by the employee on 5 Dec 2026, 11:00 am/);
  });
});

describe("HR employees' months need the HR review permission on screen (D-03, N1 27 Oct 2026)", () => {
  it("offers a reviewer without that permission no action on an HR employee's month and says why", async () => {
    serve(month({ requires_boss_authority: true }));
    await open("HR", withoutHrAuthority());
    expect(screen.getByText(/Only HR can calculate, score, adjust, deduct, submit, finalize or reopen it/)).toBeInTheDocument();
    expect(actions()).toBeNull();
    for (const name of ["Recalculate", "Submit for review", "Enter score for HR COMPLIANCE", "Mark HR COMPLIANCE not applicable"]) {
      expect(button(name)).toBeNull();
    }
  });

  it("keeps every action for HR (it holds performance.review_hr_performance) on the same month", async () => {
    serve(month({ requires_boss_authority: true }));
    await open("HR");
    expect(actions()).not.toBeNull();
    expect(button("Submit for review")).not.toBeNull();
    expect(button("Recalculate")).not.toBeNull();
    expect(screen.queryByText(/Only HR can calculate/)).toBeNull();
  });

  it("still keeps every action for an old Boss login that holds the same permission", async () => {
    serve(month({ requires_boss_authority: true }));
    await open("Boss");
    expect(actions()).not.toBeNull();
    expect(button("Recalculate")).not.toBeNull();
  });
});
