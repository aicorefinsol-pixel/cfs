import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { Responsibility } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const OPS = { id: 1, code: "OPS", name: "Operations" };

function responsibility(id: number, name: string, overrides: Partial<Responsibility> = {}): Responsibility {
  return {
    id, code: `R_${id}`, name, description: "", department: OPS,
    category: { id: 3, code: "OPERATIONS", name: "Operations" }, template: null, priority: "MEDIUM",
    is_active: true, current_owner: null, version: 4, created_at: "", updated_at: "",
    active_schedule_count: 1, can_manage: true, ...overrides,
  };
}

function handlers(all: Responsibility[], seen: { searches: (string | null)[]; deletes: string[] }) {
  return [
    http.get("*/api/v1/responsibilities/", ({ request }) => {
      const search = new URL(request.url).searchParams.get("search");
      seen.searches.push(search);
      const needle = (search ?? "").toLowerCase();
      return HttpResponse.json(all.filter((r) => r.name.toLowerCase().includes(needle)));
    }),
    http.delete("*/api/v1/responsibilities/:id/", ({ params }) => {
      seen.deletes.push(String(params.id));
      return HttpResponse.json({ ...all[0], is_active: false, deleted_at: "2026-12-05T00:00:00Z" });
    }),
    http.get("*/api/v1/departments/", () => HttpResponse.json([])),
  ];
}

async function table() {
  return screen.findByRole("table", { name: "Responsibilities" });
}

describe("Responsibility Delete (Admin only) and name search", () => {
  it("shows Delete only when the server says can_delete, and confirms before deleting", async () => {
    const seen = { searches: [], deletes: [] as string[] };
    const rows = [responsibility(1, "Alpha", { can_delete: true }), responsibility(2, "Beta", { can_delete: false })];
    server.use(signedInAs("Admin"), ...handlers(rows, seen));
    renderApp("/responsibilities");
    const t = await table();
    const alpha = (await within(t).findByText("Alpha")).closest("tr") as HTMLElement;
    const beta = (await within(t).findByText("Beta")).closest("tr") as HTMLElement;
    expect(within(beta).queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
    await userEvent.click(within(alpha).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete Alpha?" });
    expect(within(dialog).getByText(/KPI history are kept/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(seen.deletes).toHaveLength(0);
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());  // the page is hidden from the a11y tree while the dialog closes
    await userEvent.click(within(alpha).getByRole("button", { name: "Delete" }));
    const confirm = await screen.findByRole("dialog", { name: "Delete Alpha?" });
    await userEvent.click(within(confirm).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(seen.deletes).toEqual(["1"]));
  });

  it("a non-admin never sees Delete", async () => {
    const seen = { searches: [], deletes: [] as string[] };
    server.use(signedInAs("HR"), ...handlers([responsibility(1, "Alpha")], seen));
    renderApp("/responsibilities");
    const row = ((await within(await table()).findByText("Alpha")).closest("tr")) as HTMLElement;
    expect(within(row).queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  });

  it("searches on the server by name and restores the full set when cleared", async () => {
    const seen = { searches: [] as (string | null)[], deletes: [] as string[] };
    const rows = Array.from({ length: 30 }, (_, i) => responsibility(i + 1, `Quarterly review ${i + 1}`))
      .concat([responsibility(99, "Zebra filing")]);
    server.use(signedInAs("Admin"), ...handlers(rows, seen));
    renderApp("/responsibilities");
    await within(await table()).findByText("Quarterly review 1");
    await userEvent.type(screen.getByRole("searchbox", { name: "Search responsibility name" }), "zebra");
    await within(await table()).findByText("Zebra filing");
    await waitFor(() => expect(seen.searches).toContain("zebra"));
    await userEvent.clear(screen.getByRole("searchbox", { name: "Search responsibility name" }));
    await within(await table()).findByText("Quarterly review 1");
    expect(seen.searches[seen.searches.length - 1]).toBeNull();
  });
});
