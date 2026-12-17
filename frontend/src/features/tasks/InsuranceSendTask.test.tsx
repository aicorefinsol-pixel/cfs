import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { makeMe, server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { makeTask, page } from "./testData";

// 4 Nov 2026 (correction 1, accounts 0024): Insurance staff create ("New task") and send tasks to
// employees of any department through the COMMON Tasks page and form.

const OPS = { id: 1, code: "OPS", name: "Operations" };
const HR = { id: 5, code: "HR", name: "Human Resources" };
const INS = { id: 2, code: "INS", name: "Insurance" };

function handlers() {
  return [
    http.get("*/api/v1/tasks/", () => HttpResponse.json(page([]))),
    http.get("*/api/v1/tasks/daily-activities/", () =>
      HttpResponse.json({ date: "2026-10-05", server_time: "2026-10-05T05:30:00Z", activities: [] })),
    http.get("*/api/v1/tasks/assignees/", () => HttpResponse.json([
      { id: 10, full_name: "Rahul Sharma", department: OPS },
      { id: 11, full_name: "Priya HR", department: HR },
      { id: 12, full_name: "Ina Insurance", department: INS },
    ])),
    http.get("*/api/v1/departments/", () => HttpResponse.json([
      { ...OPS, is_live: true, created_at: "", updated_at: "" },
      { ...HR, is_live: true, created_at: "", updated_at: "" },
      { ...INS, is_live: true, created_at: "", updated_at: "" },
    ])),
    http.get("*/api/v1/task-categories/", () => HttpResponse.json([
      { id: 3, code: "OPERATIONS", name: "Operations", is_active: true, created_at: "", updated_at: "" },
    ])),
    http.get("*/api/v1/employees/", () => HttpResponse.json(page([]))),
    http.get("*/api/v1/task-templates/", () => HttpResponse.json([])),
    http.post("*/api/v1/tasks/sla-preview/", () =>
      HttpResponse.json({ resolution: null, resolution_note: "No SLA configured", acknowledgment: null })),
  ];
}

describe("Send task for Insurance employees (common Tasks page)", () => {
  it("shows New task to an Insurance-only user and sends a task to another department", async () => {
    let body: Record<string, unknown> | null = null;
    server.use(signedInAs("Insurance"), ...handlers());
    server.use(
      http.post("*/api/v1/tasks/", async ({ request }) => {
        body = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json(makeTask({ id: 7, reference: "T-000007", title: "Collect KYC" }), { status: 201 });
      }),
      http.get("*/api/v1/tasks/7/", () => HttpResponse.json(makeTask({ id: 7, reference: "T-000007", title: "Collect KYC" }))),
      http.get("*/api/v1/tasks/7/comments/", () => HttpResponse.json([])),
      http.get("*/api/v1/tasks/7/attachments/", () => HttpResponse.json([])),
    );
    renderApp("/tasks");
    expect(await screen.findByRole("tab", { name: "Sent tasks" })).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    const dialog = await screen.findByRole("dialog", { name: "New task" });
    await userEvent.type(within(dialog).getByLabelText("Title"), "Collect KYC");
    const assignTo = within(dialog).getByRole("combobox", { name: /Assign to/ });
    await waitFor(() => expect(assignTo).not.toHaveAttribute("aria-disabled", "true"));
    await userEvent.click(assignTo);
    expect(await screen.findByRole("option", { name: "Rahul Sharma (OPS)" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Ina Insurance (INS)" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("option", { name: "Priya HR (HR)" }));
    await userEvent.click(within(dialog).getByRole("combobox", { name: /Department/ }));
    await userEvent.click(await screen.findByRole("option", { name: "HR — Human Resources" }));
    await userEvent.click(within(dialog).getByRole("combobox", { name: /Category/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Operations" }));
    await waitFor(() => expect(within(dialog).getByRole("button", { name: "Create Task" })).toBeEnabled());
    await userEvent.click(within(dialog).getByRole("button", { name: "Create Task" }));
    expect(await screen.findByText("Task T-000007 created.")).toBeInTheDocument();
    expect(body).toMatchObject({ title: "Collect KYC", assigned_to: 11, department: 5, category: 3 });
  });

  it("hides New task from a user whose role lacks tasks.create_task", async () => {
    server.use(http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Insurance", {
      permissions: ["insurance.access_prospects", "tasks.view_own_tasks"], insurance_access: true,
    }))), ...handlers());
    renderApp("/tasks");
    expect(await screen.findByRole("heading", { name: "Tasks", level: 1 })).toBeInTheDocument();
    expect(await screen.findByRole("table", { name: "Assigned tasks" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New task" })).toBeNull();
  });
});
