import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { RoleName } from "../../api/types";
import { server, signedInAsRoles } from "../../test/server";
import { renderApp } from "../../test/utils";

const OWN = {
  id: 4, code: "FEED_UPLOAD", name: "Feed upload", description: "", priority: "MEDIUM", is_active: true,
  department: { id: 1, code: "OPS", name: "Operations" }, category: { id: 1, code: "OPERATIONS", name: "Operations" },
  my_effective_from: "2026-07-01",
};
const LEAD_ROLES: RoleName[] = ["Digital Marketing Executive", "Relationship Manager"];

describe.each(LEAD_ROLES)("Responsibilities for %s (own, read-only)", (role) => {
  it("shows only the minimal own list: no owner, schedule, history or management controls", async () => {
    server.use(signedInAsRoles("Employee", role), http.get("*/api/v1/responsibilities/", () => HttpResponse.json([OWN])));
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Feed upload")).toBeInTheDocument();
    expect(within(table).getByText("Mine since")).toBeInTheDocument();
    for (const absent of ["Current owner", "Schedule", "Deadline (SLA)"]) {
      expect(within(table).queryByText(absent)).not.toBeInTheDocument();
    }
    for (const name of ["History", "Edit", "Change owner", "Add schedule", "Deactivate", "Add responsibility"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("shows an empty state when nothing is assigned", async () => {
    server.use(signedInAsRoles("Employee", role), http.get("*/api/v1/responsibilities/", () => HttpResponse.json([])));
    renderApp("/responsibilities");
    expect(await screen.findByText("No responsibilities are currently assigned to you.")).toBeInTheDocument();
  });

  it("is refused at the Schedules route", async () => {
    server.use(signedInAsRoles("Employee", role));
    renderApp("/schedules");
    expect(await screen.findByText(/don't have access/i)).toBeInTheDocument();
  });
});

describe("Other roles still get the full Responsibilities page", () => {
  it("HR sees owner and schedule columns and History", async () => {
    server.use(signedInAsRoles("HR"), http.get("*/api/v1/responsibilities/", () => HttpResponse.json([{
      ...OWN, template: null, current_owner: null, version: 1, created_at: "", updated_at: "", active_schedule_count: 0,
      can_manage: true, can_manage_owner: true, can_manage_deadline: true, deadline_minutes: null,
    }])));
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Current owner")).toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "History" })).toBeInTheDocument();
  });
});
