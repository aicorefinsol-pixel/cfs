import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { Responsibility } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const OPS = { id: 1, code: "OPS", name: "Operations" };
const HR = { id: 2, code: "HR", name: "Human Resources" };

function responsibility(id: number, name: string, department: typeof OPS): Responsibility {
  return {
    id, code: `R${id}`, name, description: "", department,
    category: { id: 3, code: "OPERATIONS", name: "Operations" }, template: null, priority: "MEDIUM",
    is_active: true, current_owner: null, version: 1, created_at: "", updated_at: "",
    active_schedule_count: 1, can_manage: true,
  };
}

describe("Responsibilities department filter", () => {
  it("filters only the rows the server returned, with no extra request", async () => {
    const requested: string[] = [];
    server.use(
      signedInAs("HR"),
      http.get("*/api/v1/departments/", ({ request }) => { requested.push(request.url); return HttpResponse.json([]); }),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([
        responsibility(1, "Feed Upload", OPS), responsibility(2, "Payroll Run", HR), responsibility(3, "Backup Check", OPS),
      ])),
    );
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Feed Upload")).toBeInTheDocument();
    expect(within(table).getByText("Payroll Run")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("combobox", { name: "Filter by department" }));
    await userEvent.click(await screen.findByRole("option", { name: "HR — Human Resources" }));
    expect(within(table).getByText("Payroll Run")).toBeInTheDocument();
    expect(within(table).queryByText("Feed Upload")).toBeNull();
    expect(within(table).queryByText("Backup Check")).toBeNull();

    await userEvent.click(screen.getByRole("combobox", { name: "Filter by department" }));
    await userEvent.click(await screen.findByRole("option", { name: "All departments" }));
    expect(within(table).getByText("Feed Upload")).toBeInTheDocument();
    expect(requested).toEqual([]); // options come from the authorized rows, not a department list call
  }, 30000);

  it("offers no filter when every returned row is in one department", async () => {
    server.use(
      signedInAs("HR"),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([responsibility(1, "Feed Upload", OPS)])),
    );
    renderApp("/responsibilities");
    expect(await screen.findByText("Feed Upload")).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Filter by department" })).toBeNull();
  });
});
