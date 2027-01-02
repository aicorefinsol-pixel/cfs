/** Daily KRA progress for the readers (HR / Admin / Boss): the team list and one employee's day.
 * The API enforces who may read; the screens show a 403 / 404 as a plain message. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { DailyTeamView } from "../../api/types";
import { server, signedInAs, SEEDED_DEPARTMENTS } from "../../test/server";
import { renderApp } from "../../test/utils";
import { closed, DAY, kpi, unsupported, view } from "./fixtures";

const TEAM: DailyTeamView = {
  date: DAY, formula_version: "daily-progress/1",
  employees: [
    {
      employee_id: 5, full_name: "Ravi RM", department: "RM", plan_state: "ACTIVE", unsupported_kpis: 2,
      kpis: [{ kpi_code: "RM_R01", status: "OK", daily_target: "10000.000000", daily_actual: "8000.000000", month_to_date_expected: "130000.000000", month_to_date_actual: "100000.000000", month_to_date_achievement_pct: "76.9231" }],
    },
    { employee_id: 6, full_name: "Neha NoPlan", department: "RM", plan_state: "NO_PLAN", unsupported_kpis: 0, kpis: [] },
  ],
};

const forbidden = () => HttpResponse.json({ code: "permission_denied", message: "You do not have permission to perform this action.", fields: {} }, { status: 403 });

describe("Team daily progress (readers)", () => {
  it("lists the team for the date with each employee's figures and a link to the day", async () => {
    const seen: string[] = [];
    server.use(signedInAs("HR"), http.get("*/api/v1/performance/daily/employees/", ({ request }) => {
      seen.push(new URL(request.url).search);
      return HttpResponse.json(TEAM);
    }));
    renderApp(`/daily-progress/team?date=${DAY}`);
    const table = await screen.findByRole("table", { name: "Team daily progress" });
    expect(within(table).getByRole("link", { name: "Ravi RM" })).toHaveAttribute("href", `/daily-progress/team/5?date=${DAY}`);
    expect(table).toHaveTextContent("8,000");
    expect(table).toHaveTextContent("76.9231%");
    expect(table).toHaveTextContent("No KRA plan"); // Neha: no plan, no figures invented
    expect(seen[0]).toBe(`?date=${DAY}`);
  });

  it("narrows by department with the department filter", async () => {
    const seen: string[] = [];
    server.use(signedInAs("Admin"), http.get("*/api/v1/performance/daily/employees/", ({ request }) => {
      seen.push(new URL(request.url).search);
      return HttpResponse.json(TEAM);
    }));
    renderApp(`/daily-progress/team?date=${DAY}`);
    await screen.findByRole("table", { name: "Team daily progress" });
    const user = userEvent.setup();
    await user.click(screen.getByRole("combobox", { name: "Department" }));
    const rm = SEEDED_DEPARTMENTS.find((d) => d.code === "RM")!;
    await user.click(await screen.findByRole("option", { name: rm.name }));
    await waitFor(() => expect(seen.some((s) => s.includes(`department=${rm.id}`))).toBe(true));
  });

  it("shows a permission message for a 403 even when the route was reached", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/performance/daily/employees/", forbidden));
    renderApp(`/daily-progress/team?date=${DAY}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("You do not have permission to view this daily progress.");
    expect(screen.queryByRole("table", { name: "Team daily progress" })).not.toBeInTheDocument();
  });

  it("shows the server's message when the reader has no team (404)", async () => {
    server.use(signedInAs("HR"), http.get("*/api/v1/performance/daily/employees/", () =>
      HttpResponse.json({ code: "not_found", message: "You have no team in daily progress.", fields: {} }, { status: 404 })));
    renderApp(`/daily-progress/team?date=${DAY}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("You have no team in daily progress.");
  });
});

describe("Employee daily progress (readers)", () => {
  it("shows the employee's day read only, with the live figures and the closed snapshot apart", async () => {
    server.use(signedInAs("HR"), http.get("*/api/v1/performance/daily/employees/5/", () =>
      HttpResponse.json(view({
        kpis: [kpi({ can_remark: false, remark: { id: 1, text: "Client meeting moved", version: 1, updated_at: "2026-11-19T11:00:00+05:30" } })],
        unsupported_kpis: [unsupported(3, "NOT_ADDITIVE_RATIO_OR_PERCENT", { can_remark: false })],
        closed_snapshot: closed({ differs: true, differences: [{ kpi: "RM_R01", field: "daily_actual", closed: "7000.000000", now: "8000.000000" }] }),
      }))));
    renderApp(`/daily-progress/team/5?date=${DAY}`);
    expect(await screen.findByRole("heading", { name: "Daily progress: Ravi RM" })).toBeInTheDocument();
    const live = screen.getByRole("region", { name: "Live figures" });
    expect(live).toHaveTextContent("Client meeting moved");
    expect(within(live).queryByRole("textbox")).not.toBeInTheDocument(); // a reader never remarks
    expect(within(live).queryByRole("button", { name: /Save remark/ })).not.toBeInTheDocument();
    expect(live).toHaveTextContent("A ratio or percentage");
    const panel = screen.getByRole("region", { name: "Closed snapshot" });
    expect(panel).toHaveTextContent("Closed snapshot - revision 2");
    expect(panel).toHaveTextContent("SIP booked: Daily actual");
    expect(screen.getByRole("link", { name: "Back to the team list" })).toHaveAttribute("href", `/daily-progress/team?date=${DAY}`);
  });

  it("shows a permission message for a 403", async () => {
    server.use(signedInAs("Operations Manager"), http.get("*/api/v1/performance/daily/employees/5/", forbidden));
    renderApp(`/daily-progress/team/5?date=${DAY}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("You do not have permission to view this daily progress.");
  });

  it("shows the server's message for a person outside the reader's scope (404)", async () => {
    server.use(signedInAs("HR"), http.get("*/api/v1/performance/daily/employees/99/", () =>
      HttpResponse.json({ code: "not_found", message: "No such employee in your daily progress scope.", fields: {} }, { status: 404 })));
    renderApp(`/daily-progress/team/99?date=${DAY}`);
    expect(await screen.findByRole("alert")).toHaveTextContent("No such employee in your daily progress scope.");
  });
});

describe("Histories for readers", () => {
  it("shows remark and snapshot history read only", async () => {
    server.use(signedInAs("HR"), http.get("*/api/v1/performance/daily/employees/5/", () =>
      HttpResponse.json(view({
        kpis: [kpi({ can_remark: false, remark: { id: 1, text: "v2", version: 2, updated_at: "2026-11-19T12:00:00+05:30" } })],
        closed_snapshot: closed(),
        snapshot_history: [{ revision: 2, captured_at: "2026-11-20T09:00:00+05:30", correction_reason: "Fix", supersedes_revision: 1, digest: "b".repeat(64), formula_version: "daily-progress/1", is_latest: true }],
        remark_history: [
          { kpi_id: 1, version: 1, remark: "v1", previous_remark: null, saved_at: "2026-11-19T11:00:00+05:30" },
          { kpi_id: 1, version: 2, remark: "v2", previous_remark: "v1", saved_at: "2026-11-19T12:00:00+05:30" },
        ],
      }))));
    renderApp(`/daily-progress/team/5?date=${DAY}`);
    expect(await screen.findByRole("list", { name: "Remark history for SIP booked" })).toHaveTextContent("Version 1: v1");
    expect(screen.getByRole("list", { name: "Closed snapshot history" })).toHaveTextContent("Correction: Fix");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });
});
describe("Team task-credit progress", () => {
  it("shows task-credit achievement and task counts without inventing numeric targets", async () => {
    const teamWithTasks: DailyTeamView = {
      ...TEAM,
      employees: TEAM.employees.map((employee) =>
        employee.employee_id === 5
          ? {
            ...employee,
            task_kpis: [
              {
                kpi_code: "HR_TASK_01",
                status: "CALCULATED",
                daily_achievement_pct: "75.0000",
                daily_task_count: 3,
                daily_on_time_count: 2,
                daily_late_count: 1,
                daily_overdue_count: 0,
                month_to_date_achievement_pct: "70.0000",
                month_to_date_task_count: 5,
                month_to_date_on_time_count: 3,
                month_to_date_late_count: 2,
                month_to_date_overdue_count: 0,
              },
            ],
          }
          : employee,
      ),
    };

    server.use(
      signedInAs("HR"),
      http.get("*/api/v1/performance/daily/employees/", () =>
        HttpResponse.json(teamWithTasks),
      ),
    );

    renderApp(`/daily-progress/team?date=${DAY}`);

    const table = await screen.findByRole("table", {
      name: "Team daily progress",
    });

    const taskRow = screen.getByText(
      "HR_TASK_01 (task credits)",
    ).closest("tr");

    expect(taskRow).not.toBeNull();

    const cells = within(taskRow as HTMLTableRowElement).getAllByRole("cell");

    // Numeric daily target is not applicable to a task-credit KPI.
    expect(cells[3]).toHaveTextContent("—");

    expect(cells[4]).toHaveTextContent("75%");
    expect(cells[4]).toHaveTextContent("3 tasks");
    expect(cells[4]).toHaveTextContent("2 on time");
    expect(cells[4]).toHaveTextContent("1 late");

    expect(cells[6]).toHaveTextContent("5 tasks");
    expect(cells[7]).toHaveTextContent("70%");

    expect(table).toHaveTextContent("HR_TASK_01 (task credits)");
  });
});
