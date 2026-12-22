import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { Responsibility } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const OPS = { id: 1, code: "OPS", name: "Operations" };

function responsibility(id: number, name: string, ownerId: number | null, ownerName = ""): Responsibility {
  return {
    id, code: `R${id}`, name, description: "", department: OPS,
    category: { id: 3, code: "OPERATIONS", name: "Operations" }, template: null, priority: "MEDIUM",
    is_active: true,
    current_owner: ownerId === null ? null : {
      id: id * 10, employee: { id: ownerId, full_name: ownerName }, effective_from: "2026-12-01", effective_to: null,
      note: "", assigned_by: { id: 1, email: "a@example.com" }, created_at: "",
    } as Responsibility["current_owner"],
    version: 1, created_at: "", updated_at: "", active_schedule_count: 1, can_manage: true,
  };
}

const ALL = [
  responsibility(1, "Feed Upload", 7, "Asha Rao"),
  responsibility(2, "Backup Check", 8, "Vikram Jain"),
  responsibility(3, "Feed Reconcile", 7, "Asha Rao"),
];

describe("Responsibilities owner filter (Dec 2026)", () => {
  it("sends the chosen owner to the server together with the name search", async () => {
    const seen: URL[] = [];
    server.use(
      signedInAs("HR"),
      http.get("*/api/v1/responsibilities/", ({ request }) => {
        const url = new URL(request.url);
        seen.push(url);
        const owner = url.searchParams.get("owner");
        const search = (url.searchParams.get("search") ?? "").toLowerCase();
        return HttpResponse.json(
          ALL.filter((r) => (!owner || String(r.current_owner?.employee.id) === owner) && r.name.toLowerCase().includes(search)),
        );
      }),
    );
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Backup Check")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("combobox", { name: "Filter by owner" }));
    await userEvent.click(await screen.findByRole("option", { name: "Asha Rao" }));
    await waitFor(() => expect(within(table).queryByText("Backup Check")).toBeNull());
    expect(within(table).getByText("Feed Upload")).toBeInTheDocument();
    expect(within(table).getByText("Feed Reconcile")).toBeInTheDocument();
    expect(seen.some((u) => u.searchParams.get("owner") === "7")).toBe(true);

    await new Promise((r) => setTimeout(r, 500)); // let the select menu close
    await userEvent.type(screen.getByRole("searchbox", { name: "Search responsibility name" }), "Reconcile");
    await waitFor(() => expect(seen.at(-1)?.searchParams.get("search")).toBe("Reconcile"), { timeout: 8000 });
    await waitFor(() => expect(within(table).queryByText("Feed Upload")).toBeNull(), { timeout: 8000 });
    expect(within(table).getByText("Feed Reconcile")).toBeInTheDocument();
    const last = seen.at(-1)!;
    expect(last.searchParams.get("owner")).toBe("7");
    expect(last.searchParams.get("search")).toBe("Reconcile");

    await userEvent.click(screen.getByRole("combobox", { name: "Filter by owner" }));
    await userEvent.click(await screen.findByRole("option", { name: "All owners" }));
    await waitFor(() => expect(seen.at(-1)?.searchParams.get("owner")).toBeNull());
  }, 30000);
});
