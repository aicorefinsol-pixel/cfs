import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { RoleName } from "../../api/types";
import { makeMe, server, signedInAsRoles } from "../../test/server";
import { renderApp } from "../../test/utils";
import { makeActivity, makeTask, page } from "./testData";

// Step 1: an RM or a Digital Marketing Executive reaches their own Tasks, Daily Activities and
// overdue cases without the Employee role (held WITHOUT Employee here on purpose). Since
// accounts migration 0013 the role itself also holds tasks.create_task and tasks.assign.

const ROLE_ITEM: Record<string, string> = {
  "Relationship Manager": "Leads",
  "Digital Marketing Executive": "Lead Management",
};
// Items added by the 18 Oct implementation (own clients / CRM / incentives; lead import).
const EXTRA_18_OCT: Record<string, string[]> = {
  "Relationship Manager": ["Clients", "Review schedule", "My pipeline", "IAPs", "My dashboard", "My schedule", "Incentives"], // P3: My schedule; 31 Oct 2026: Review schedule
  "Digital Marketing Executive": ["Lead Rotation", "Source analytics"],
};

function ownWorkHandlers(role: RoleName) {
  return [
    signedInAsRoles(role),
    http.get("*/api/v1/tasks/", () => HttpResponse.json(page([makeTask()]))),
    http.get("*/api/v1/tasks/daily-activities/", () => HttpResponse.json({
      date: "2026-10-05", server_time: "2026-10-05T05:30:00Z", activities: [makeActivity()],
    })),
    http.get("*/api/v1/tasks/1/", () => HttpResponse.json(makeTask())),
    http.get("*/api/v1/tasks/1/comments/", () => HttpResponse.json([])),
    http.get("*/api/v1/tasks/1/attachments/", () => HttpResponse.json([])),
    http.get("*/api/v1/overdue-cases/", () => HttpResponse.json(page([]))),
    http.get("*/api/v1/employees/me/", () => HttpResponse.json({ id: 42, full_name: "Rahul Verma" })),
  ];
}

describe.each(Object.keys(ROLE_ITEM) as RoleName[])("%s without the Employee role", (role) => {
  it("sees Tasks and My overdue cases in the navigation, and no admin or team items", async () => {
    server.use(...ownWorkHandlers(role));
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const labels = within(nav).getAllByRole("link").map((link) => link.textContent);
    expect(labels).toEqual(["Home", "My profile", "Tasks", "My overdue cases", "Responsibilities", ROLE_ITEM[role], ...EXTRA_18_OCT[role], ...(role === "Relationship Manager" ? [] : ["CFS Leads"])]);
    for (const absent of ["Operations monitor", "Command center", "Schedules", "Overdue review queue", "Employees"]) {
      expect(labels).not.toContain(absent);
    }
  });

  it("opens Tasks with Daily Activities and can create tasks, but cannot see all or team tasks", async () => {
    server.use(...ownWorkHandlers(role));
    renderApp("/tasks");
    expect(await screen.findByRole("heading", { name: "Tasks" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Daily / scheduled responsibilities" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "New task" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "All permitted tasks" })).not.toBeInTheDocument();
  });

  it("opens one of their own task pages", async () => {
    server.use(...ownWorkHandlers(role));
    renderApp("/tasks/1");
    expect(await screen.findByLabelText("Task actions", {}, { timeout: 5000 })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "You don't have access to this page" })).not.toBeInTheDocument();
  });

  it("opens My overdue cases", async () => {
    server.use(...ownWorkHandlers(role));
    renderApp("/overdue-cases");
    expect(await screen.findByRole("heading", { name: "My overdue cases" })).toBeInTheDocument();
  });

  it("is still refused the Operations Monitor, Command center and the review queue", async () => {
    for (const path of ["/admin/operations", "/admin/command-center", "/overdue-cases/review"]) {
      server.use(...ownWorkHandlers(role));
      const { unmount } = renderApp(path);
      expect(
        await screen.findByRole("heading", { name: "You don't have access to this page" }),
      ).toBeInTheDocument();
      unmount();
    }
  });
});

describe("Tasks route without any task permission", () => {
  it("is still refused (view_own_tasks is what opens it, not just being signed in)", async () => {
    server.use(
      http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Employee", { permissions: [] }))),
    );
    renderApp("/tasks");
    expect(
      await screen.findByRole("heading", { name: "You don't have access to this page" }),
    ).toBeInTheDocument();
  });
});
