/** Daily KRA progress: the employee's own page (figures, eligible days, unsupported lines, remarks,
 * closed snapshot vs live). The API is mocked with the real response shapes of
 * backend/apps/performance/daily_progress.py. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type {
  DailyCalendar,
  DailyClosedSnapshot,
  DailyKpiLine,
  DailyTaskKpiLine,
} from "../../api/types";
import { istToday } from "../../app/businessDate";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import {
  calendar,
  closed,
  closedTaskKpi,
  DAY,
  kpi,
  REASONS,
  serveMe,
  taskKpi,
  unsupported,
  view,
} from "./fixtures";

const open = (date = DAY) => renderApp(`/daily-progress?date=${date}`);

describe("My daily progress", () => {
  it("shows the DM-safe personal summary rather than the full KRA daily view", async () => {
    server.use(signedInAs("Digital Marketing Executive"));
    const requested: string[] = [];
    server.use(http.get("*/api/v1/performance/daily/me/summary/", ({ request }) => {
      requested.push(new URL(request.url).pathname);
      return HttpResponse.json({
        date: DAY,
        tasks: { completed_on_day: 1, completed_month_to_date: 5, overdue_now: 1, open_now: 3 },
        task_credit_status: "NO_TASK_CREDIT_KPIS",
        task_kpis: [],
      });
    }));
    open();
    const card = await screen.findByRole("region", { name: "My daily task performance" });
    await within(card).findByText("Completed on date");
    expect(within(card).getByText("Completed on date")).toBeInTheDocument();
    expect(within(card).getByText("Pending now")).toBeInTheDocument();
    expect(within(card).getByText("Overdue now")).toBeInTheDocument();
    expect(requested).toContain("/api/v1/performance/daily/me/summary/");
    expect(requested).not.toContain("/api/v1/performance/daily/me/");
  });

  it("defaults to today's IST business date", async () => {
    const seen: string[] = [];
    serveMe(view({ is_today: true, date: istToday() }), seen);
    renderApp("/daily-progress");
    await screen.findByRole("heading", { name: "My daily progress" });
    await waitFor(() => expect(seen).toContain(istToday()));
  });

  it("shows the day target, achievement, month-to-date expected vs actual and the backend's rounded strings", async () => {
    serveMe(view());
    open();
    const card = await screen.findByRole("region", { name: "KPI SIP booked" });
    const day = within(card).getByRole("table", { name: "Day figures for SIP booked" });
    expect(within(day).getByText("Daily target").nextSibling).toHaveTextContent("₹ 10,000");
    expect(within(day).getByText("Daily achievement").nextSibling).toHaveTextContent("₹ 8,000");
    expect(within(day).getByText("Daily achievement %").nextSibling).toHaveTextContent("80%");
    const mtd = within(card).getByRole("table", { name: "Month to date figures for SIP booked" });
    expect(within(mtd).getByText("Month-to-date expected").nextSibling).toHaveTextContent("₹ 1,30,000");
    expect(within(mtd).getByText("Month-to-date actual").nextSibling).toHaveTextContent("₹ 1,00,000");
    expect(within(mtd).getByText("Month-to-date achievement %").nextSibling).toHaveTextContent("76.9231%");
    expect(within(card).getByText("Calculated")).toBeInTheDocument();
    expect(within(card).getByText("Live")).toBeInTheDocument();
    const eligible = screen.getByRole("region", { name: "Eligible days" });
    expect(eligible).toHaveTextContent("Eligibility of this day: 1");
    expect(eligible).toHaveTextContent("Total eligible days in the month: 22");
    expect(eligible).toHaveTextContent("Ordinary working day: counts as 1 eligible day.");
  });

  it.each<[string, Partial<DailyCalendar>, string]>([
    ["half-day leave", { day_kind: "HALF_DAY_LEAVE", weight: "0.500000", total_eligible_units: "21.500000", leave_on_date: [{ source: "LEAVE_REQUEST_DAY", id: 4, request_id: 12, date: DAY, slot: "FIRST_HALF", status: "RESERVED", reduction: "0.5" }] },
      "Approved half-day leave: counts as 0.5 eligible day"],
    ["full-day leave", { day_kind: "FULL_DAY_LEAVE", weight: "0.000000", is_working_day: true, leave_on_date: [{ source: "LEAVE_REQUEST_DAY", id: 5, request_id: 13, date: DAY, slot: "FULL", status: "TAKEN", reduction: "1" }] },
      "Approved full-day leave: counts as 0 eligible days"],
    ["company holiday", { day_kind: "NON_WORKING_DAY", calendar_class: "PUBLIC_HOLIDAY", weight: "0.000000", is_working_day: false },
      "Not a working day (company holiday): counts as 0"],
    ["weekly off", { day_kind: "NON_WORKING_DAY", calendar_class: "WEEKLY_OFF", weight: "0.000000", is_working_day: false },
      "Not a working day (weekly off): counts as 0"],
    ["non-working Saturday", { day_kind: "NON_WORKING_DAY", calendar_class: "NON_WORKING_SATURDAY", weight: "0.000000", is_working_day: false },
      "Not a working day (non-working Saturday): counts as 0"],
  ])("explains %s from what the API returned", async (_name, cal, text) => {
    serveMe(view({ calendar: calendar(cal) }));
    open();
    const eligible = await screen.findByRole("region", { name: "Eligible days" });
    expect(eligible).toHaveTextContent(text);
    if (cal.leave_on_date) {
      expect(within(eligible).getByRole("list", { name: "Approved leave on this date" })).toHaveTextContent(/Approved leave \((first half|full day)\)/);
    }
  });

  it("shows the half-day weight as 0.5 and the total eligible units the API returned", async () => {
    serveMe(view({ calendar: calendar({ day_kind: "HALF_DAY_LEAVE", weight: "0.500000", total_eligible_units: "21.500000" }) }));
    open();
    const eligible = await screen.findByRole("region", { name: "Eligible days" });
    expect(eligible).toHaveTextContent("Eligibility of this day: 0.5");
    expect(eligible).toHaveTextContent("Total eligible days in the month: 21.5");
  });

  it("shows NO_ELIGIBLE_UNITS as not applicable, with no invented figures", async () => {
    serveMe(view({
      calendar: calendar({ total_eligible_units: "0.000000", weight: "0.000000", cumulative_units: "0.000000", day_kind: "FULL_DAY_LEAVE" }),
      kpis: [kpi({
        status: "NO_ELIGIBLE_UNITS", total_eligible_units: "0.000000", weight: "0.000000", daily_unit_target: null,
        daily: { target: null, actual: "0.000000", achievement_pct: null, variance: null, na_reason: null },
        month_to_date: { expected: null, actual: "0.000000", achievement_pct: null, variance: null, na_reason: null },
      })],
    }));
    open();
    const card = await screen.findByRole("region", { name: "KPI SIP booked" });
    expect(within(card).getByText("Not applicable")).toBeInTheDocument();
    expect(card).toHaveTextContent("there are no eligible working days left in this month");
    expect(within(card).getByText("Daily target").nextSibling).toHaveTextContent("-");
  });

  it.each([
    ["TARGET_NOT_CONFIGURED", "Target not set", "not configured in the approved KRA plan"],
    ["ACTUAL_NOT_AVAILABLE", "Actual not available", "verified actual for this line is not available"],
  ] as const)("explains the %s line status", async (status, chip, text) => {
    serveMe(view({ kpis: [kpi({ status, ...(status === "TARGET_NOT_CONFIGURED" ? { daily: undefined, month_to_date: undefined } : {}) })] }));
    open();
    const card = await screen.findByRole("region", { name: "KPI SIP booked" });
    expect(within(card).getByText(chip)).toBeInTheDocument();
    expect(card).toHaveTextContent(text);
  });

  it("explains every unsupported reason code in plain words", async () => {
    serveMe(view({ unsupported_kpis: REASONS.map(([code], i) => unsupported(i + 1, code)) }));
    open();
    for (const [i, [code, words]] of REASONS.entries()) {
      const card = await screen.findByRole("region", { name: `Unsupported KPI Unsupported line ${i + 1}` });
      expect(card).toHaveTextContent(words);
      expect(card).toHaveTextContent(`backend sentence for ${code}`);
    }
  });

  it("explains a missing plan instead of showing figures", async () => {
    serveMe(view({ plan: { state: "NO_PLAN", name: null, version: null, reason: "No KRA plan is active for this role." }, calendar: null, kpis: [], unsupported_kpis: [] }));
    open();
    expect(await screen.findByText(/No KRA plan: No KRA plan is active for this role\./)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Live figures" })).not.toBeInTheDocument();
  });
});

describe("Remarks", () => {
  it("saves a new remark (no version), then shows the saved version", async () => {
    let remark: DailyKpiLine["remark"] = null;
    const bodies: unknown[] = [];
    serveMe(() => view({ kpis: [kpi({ remark })] }));
    server.use(http.put("*/api/v1/performance/daily/me/remarks/", async ({ request }) => {
      const body = (await request.json()) as { remark: string };
      bodies.push(body);
      remark = { id: 1, text: body.remark, version: 1, updated_at: "2026-11-19T11:00:00+05:30" };
      return HttpResponse.json({ id: 1, business_date: DAY, kpi: 1, remark: body.remark, version: 1, updated_at: remark.updated_at });
    }));
    open();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Remark for SIP booked"), "Client meeting moved");
    await user.click(screen.getByRole("button", { name: "Save remark for SIP booked" }));
    expect(await screen.findByText("Saved remark, version 1")).toBeInTheDocument();
    expect(bodies).toEqual([{ date: DAY, kpi: 1, remark: "Client meeting moved", version: null }]);
  });

  it("sends the version when editing, and on a stale answer says so and loads the latest remark", async () => {
    let current = { id: 1, text: "Edited elsewhere", version: 2, updated_at: "2026-11-19T11:00:00+05:30" };
    let served = { ...current, text: "Old text", version: 1 };
    const bodies: unknown[] = [];
    serveMe(() => view({ kpis: [kpi({ remark: served })] }));
    server.use(http.put("*/api/v1/performance/daily/me/remarks/", async ({ request }) => {
      bodies.push(await request.json());
      served = current;
      return HttpResponse.json({ code: "stale", message: "The remark changed meanwhile; reload.", fields: {} }, { status: 409 });
    }));
    open();
    const user = userEvent.setup();
    const box = await screen.findByLabelText("Remark for SIP booked");
    expect(box).toHaveValue("Old text");
    await user.clear(box);
    await user.type(box, "My change");
    await user.click(screen.getByRole("button", { name: "Save remark for SIP booked" }));
    expect(await screen.findByText(/This remark was changed meanwhile/)).toBeInTheDocument();
    expect(bodies).toEqual([{ date: DAY, kpi: 1, remark: "My change", version: 1 }]);
    await waitFor(() => expect(screen.getByLabelText("Remark for SIP booked")).toHaveValue("Edited elsewhere"));
    expect(screen.getByText("Saved remark, version 2")).toBeInTheDocument();
    current = { ...current };
  });

  it("shows the finalized-month lock when the save is refused, and then no remark box", async () => {
    let locked = false;
    serveMe(() => view({ month_locked: locked, kpis: [kpi({ can_remark: !locked })] }));
    server.use(http.put("*/api/v1/performance/daily/me/remarks/", () => {
      locked = true;
      return HttpResponse.json({ code: "month_finalized", message: "This month's KRA is finalized; its remarks can no longer change.", fields: {} }, { status: 409 });
    }));
    open();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Remark for SIP booked"), "Late note");
    await user.click(screen.getByRole("button", { name: "Save remark for SIP booked" }));
    expect(await screen.findByText(/KRA is finalized, so remarks can no longer be added or changed/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByLabelText("Remark for SIP booked")).not.toBeInTheDocument());
    expect(screen.getAllByText(/finalized/).length).toBeGreaterThan(0);
  });

  it("shows a locked month read-only with the saved remark", async () => {
    serveMe(view({ month_locked: true, kpis: [kpi({ can_remark: false, remark: { id: 1, text: "Saved before the close", version: 1, updated_at: "2026-11-19T11:00:00+05:30" } })] }));
    open();
    expect(await screen.findByText("Saved before the close")).toBeInTheDocument();
    expect(screen.queryByLabelText("Remark for SIP booked")).not.toBeInTheDocument();
    expect(screen.getByText("This month's KRA is finalized. Remarks are locked.")).toBeInTheDocument();
  });

  it("lets the employee remark an unsupported line too", async () => {
    serveMe(view({ unsupported_kpis: [unsupported(7, "MONTH_ONLY_MEASURE")] }));
    open();
    expect(await screen.findByLabelText("Remark for Unsupported line 7")).toBeInTheDocument();
  });
});

describe("Closed snapshot and live figures", () => {
  it("labels live figures as live and has no snapshot panel content for an open day", async () => {
    serveMe(view({ is_today: true, date: istToday() }));
    renderApp("/daily-progress");
    const live = await screen.findByRole("region", { name: "Live figures" });
    expect(live).toHaveTextContent("Live figures");
    const panel = screen.getByRole("region", { name: "Closed snapshot" });
    expect(panel).toHaveTextContent("Today is still open, so there is no closed snapshot yet");
    expect(within(panel).queryByText(/revision/)).not.toBeInTheDocument();
  });

  it("shows the closed snapshot as its own labelled, frozen panel with its own numbers", async () => {
    serveMe(view({ closed_snapshot: closed() }));
    open();
    const panel = await screen.findByRole("region", { name: "Closed snapshot" });
    expect(within(panel).getByRole("heading", { level: 2 })).toHaveTextContent(/^Closed snapshot - revision 2, closed 19 Nov 2026/);
    expect(within(panel).getByText("Frozen record, not live")).toBeInTheDocument();
    expect(within(panel).getByText("The live figures match this closed snapshot.")).toBeInTheDocument();
    const closedTable = within(panel).getByRole("table", { name: "Closed snapshot figures" });
    expect(closedTable).toHaveTextContent("₹ 7,000"); // the closed daily actual, not the live 8,000
    expect(closedTable).toHaveTextContent("₹ 99,000");
    // the live card is outside the closed panel and still shows its own, different numbers
    const live = screen.getByRole("region", { name: "Live figures" });
    expect(within(live).getByText("Daily achievement").nextSibling).toHaveTextContent("₹ 8,000");
    expect(live).not.toContainElement(panel);
    expect(within(live).queryByText(/Closed snapshot/)).not.toBeInTheDocument();
  });

  it("lists the readable differences when the live figures differ from the closed snapshot", async () => {
    serveMe(view({
      closed_snapshot: closed({
        differs: true,
        differences: [
          { kpi: "RM_R01", field: "mtd_actual", closed: "99000.000000", now: "100000.000000" },
          { kpi: null, field: "date_weight", date: "2026-11-10", closed: { weight: "1.000000", kind: "WORKING_DAY" }, now: { weight: "0.000000", kind: "FULL_DAY_LEAVE" } },
        ],
      }),
    }));
    open();
    const panel = await screen.findByRole("region", { name: "Closed snapshot" });
    expect(panel).toHaveTextContent("The live figures now differ from this closed snapshot");
    expect(panel).toHaveTextContent("The snapshot has not been rewritten");
    const list = within(panel).getByRole("list", { name: "Differences from the closed snapshot" });
    expect(list).toHaveTextContent("SIP booked: Month-to-date actual");
    expect(list).toHaveTextContent("Closed: 99000; now: 100000");
    expect(list).toHaveTextContent("Eligibility of a date in the month on 2026-11-10");
    expect(list).toHaveTextContent("Closed: weight 1 (WORKING_DAY); now: weight 0 (FULL_DAY_LEAVE)");
  });

  it("says a past date without a snapshot is not closed yet, never inventing one", async () => {
    serveMe(view());
    open();
    const panel = await screen.findByRole("region", { name: "Closed snapshot" });
    expect(panel).toHaveTextContent("No closed snapshot has been recorded for this date");
  });
});

describe("Errors", () => {
  it("shows a permission message for a 403 even though the route was reached", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/performance/daily/me/", () =>
      HttpResponse.json({ code: "permission_denied", message: "You do not have permission.", fields: {} }, { status: 403 })));
    open();
    expect(await screen.findByRole("alert")).toHaveTextContent("You do not have permission to view this daily progress.");
  });

  it("shows the server's message when no employee record is linked (404)", async () => {
    server.use(signedInAs("Admin"), http.get("*/api/v1/performance/daily/me/", () =>
      HttpResponse.json({ code: "not_in_daily_progress", message: "No employee record is linked to this login.", fields: {} }, { status: 404 })));
    open();
    expect(await screen.findByRole("alert")).toHaveTextContent("No employee record is linked to this login.");
  });
});

describe("Histories", () => {
  it("lists every closed-snapshot revision with its correction reason, inside the closed region only", async () => {
    serveMe(view({
      closed_snapshot: closed({ revision: 2, correction_reason: "Leave approved late" }),
      snapshot_history: [
        { revision: 1, captured_at: "2026-11-19T00:05:00+05:30", correction_reason: "", supersedes_revision: null, digest: "a".repeat(64), formula_version: "daily-progress/1", is_latest: false },
        { revision: 2, captured_at: "2026-11-20T09:00:00+05:30", correction_reason: "Leave approved late", supersedes_revision: 1, digest: "b".repeat(64), formula_version: "daily-progress/1", is_latest: true },
      ],
    }));
    open();
    const panel = await screen.findByRole("region", { name: "Closed snapshot" });
    const list = within(panel).getByRole("list", { name: "Closed snapshot history" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Revision 1, closed");
    expect(items[0]).toHaveTextContent("First close of the day");
    expect(items[0]).not.toHaveTextContent("(latest)");
    expect(items[1]).toHaveTextContent("Revision 2, closed");
    expect(items[1]).toHaveTextContent("(latest)");
    expect(items[1]).toHaveTextContent("replaces revision 1");
    expect(items[1]).toHaveTextContent("Correction: Leave approved late");
    expect(within(screen.getByRole("region", { name: "Live figures" })).queryByText(/Revision/)).not.toBeInTheDocument();
  });

  it("shows no snapshot history list when the day has no closed snapshot", async () => {
    serveMe(view());
    open();
    await screen.findByRole("region", { name: "Closed snapshot" });
    expect(screen.queryByRole("list", { name: "Closed snapshot history" })).not.toBeInTheDocument();
  });

  it("shows every remark version per KPI line, and an empty state", async () => {
    serveMe(view({
      kpis: [kpi({ remark: { id: 1, text: "Second", version: 2, updated_at: "2026-11-19T12:00:00+05:30" } }), kpi({ kpi_id: 2, kpi_code: "RM_R02", kpi_name: "Lumpsum" })],
      remark_history: [
        { kpi_id: 1, version: 1, remark: "First", previous_remark: null, saved_at: "2026-11-19T11:00:00+05:30" },
        { kpi_id: 1, version: 2, remark: "Second", previous_remark: "First", saved_at: "2026-11-19T12:00:00+05:30" },
      ],
    }));
    open();
    const list = await screen.findByRole("list", { name: "Remark history for SIP booked" });
    const items = within(list).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Version 1: First");
    expect(items[1]).toHaveTextContent("Version 2: Second");
    expect(items[1]).toHaveTextContent("replaced: First");
    expect(screen.getByRole("region", { name: "KPI Lumpsum" })).toHaveTextContent("No remark history for this day.");
  });
});
describe("Daily task-credit progress", () => {
  it("shows daily and month-to-date task credit figures and component breakdown", async () => {
    serveMe(
      view({
        task_kpis: [taskKpi()],
      }),
    );

    open();

    const card = await screen.findByRole("region", {
      name: "Task-credit KPI HR task completion",
    });

    expect(card).toHaveTextContent("Calculated from task credits");
    expect(card).toHaveTextContent("Daily task progress");
    expect(card).toHaveTextContent("Month-to-date task progress");

    expect(card).toHaveTextContent("Credit achievement");
    expect(card).toHaveTextContent("75%");
    expect(card).toHaveTextContent("70%");

    expect(card).toHaveTextContent("3 (2 on time, 1 late)");
    expect(card).toHaveTextContent("2.250000");
    expect(card).toHaveTextContent("Component breakdown");
  });

  it("allows the employee to save a remark on a task-credit KPI", async () => {
    let remark: DailyTaskKpiLine["remark"] = null;
    const bodies: unknown[] = [];

    serveMe(() =>
      view({
        task_kpis: [taskKpi({ remark })],
      }),
    );

    server.use(
      http.put(
        "*/api/v1/performance/daily/me/remarks/",
        async ({ request }) => {
          const body = (await request.json()) as {
            remark: string;
          };

          bodies.push(body);

          remark = {
            id: 9,
            text: body.remark,
            version: 1,
            updated_at: "2026-11-19T11:00:00+05:30",
          };

          return HttpResponse.json({
            id: 9,
            business_date: DAY,
            kpi: 9,
            remark: body.remark,
            version: 1,
            updated_at: remark.updated_at,
          });
        },
      ),
    );

    open();

    const user = userEvent.setup();

    await user.type(
      await screen.findByLabelText("Remark for HR task completion"),
      "Completed pending HR checks",
    );

    await user.click(
      screen.getByRole("button", {
        name: "Save remark for HR task completion",
      }),
    );

    expect(
      await screen.findByText("Saved remark, version 1"),
    ).toBeInTheDocument();

    expect(bodies).toEqual([
      {
        date: "2026-11-18",
        kpi: 9,
        remark: "Completed pending HR checks",
        version: null,
      },
    ]);
  });

  it("shows the closed task-credit snapshot separately from live task figures", async () => {
    const base = closed();

    const snapshot: DailyClosedSnapshot = {
      ...base,
      results: {
        ...base.results,
        task_kpis: [closedTaskKpi()],
      },
    };

    serveMe(
      view({
        task_kpis: [taskKpi()],
        closed_snapshot: snapshot,
      }),
    );

    open();

    const panel = await screen.findByRole("region", {
      name: "Closed snapshot",
    });

    const closedTaskFigures = within(panel).getByRole("region", {
      name: "Closed task-credit figures",
    });

    expect(closedTaskFigures).toHaveTextContent("Closed daily task progress");
    expect(closedTaskFigures).toHaveTextContent("50%");
    expect(closedTaskFigures).toHaveTextContent("60%");

    const live = screen.getByRole("region", {
      name: "Live figures",
    });

    const liveTaskCard = within(live).getByRole("region", {
      name: "Task-credit KPI HR task completion",
    });

    expect(liveTaskCard).toHaveTextContent("75%");
    expect(liveTaskCard).toHaveTextContent("70%");
  });
});