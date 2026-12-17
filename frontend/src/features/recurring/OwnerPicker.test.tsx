import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import type { Responsibility } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp, renderWithProviders } from "../../test/utils";
import { OwnerPicker } from "./OwnerPicker";

const OPS = { id: 1, code: "OPS", name: "Operations" };

function person(n: number) {
  const id = 1000 + n;
  return { id, full_name: `Person ${String(n).padStart(3, "0")}`, email: `p${n}@example.com`, department: OPS, is_active: true };
}

/** A department of `total` active employees, served with the API's real paging (page, page_size,
 * search); the last employee of each page is repeated on the next page to test de-duplication. */
function employeesApi(total: number, seen: URL[] = []) {
  const all = Array.from({ length: total }, (_, i) => person(i + 1));
  return http.get("*/api/v1/employees/", ({ request }) => {
    const url = new URL(request.url);
    seen.push(url);
    const search = (url.searchParams.get("search") ?? "").toLowerCase();
    const rows = all.filter((p) => p.full_name.toLowerCase().includes(search));
    const size = Number(url.searchParams.get("page_size") ?? 25);
    const page = Number(url.searchParams.get("page") ?? 1);
    const start = (page - 1) * size;
    const slice = rows.slice(Math.max(0, start - (page > 1 ? 1 : 0)), start + size);
    return HttpResponse.json({
      count: rows.length, next: start + size < rows.length ? `http://x/?page=${page + 1}` : null, previous: null, results: slice,
    });
  });
}

function responsibility(): Responsibility {
  return {
    id: 1, code: "FEED_UPLOAD", name: "Feed Upload", description: "", department: OPS,
    category: { id: 3, code: "OPERATIONS", name: "Operations" }, template: null, priority: "MEDIUM",
    is_active: true, current_owner: null, version: 1, created_at: "", updated_at: "",
    active_schedule_count: 1, can_manage: true, can_manage_owner: true,
  };
}

describe("Responsibility owner picker", () => {
  it("lists every active employee of the department, across pages, without duplicates", async () => {
    const seen: URL[] = [];
    server.use(signedInAs("HR"), employeesApi(230, seen));
    renderWithProviders(<OwnerPicker label="New owner" department={1} value="" onChange={() => {}} />);
    expect(await screen.findByText("230 active employees.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("combobox", { name: "New owner" }));
    const options = await screen.findAllByRole("option");
    expect(options).toHaveLength(230);
    expect(screen.getByRole("option", { name: "Person 230 (OPS)" })).toBeInTheDocument();
    expect(seen.map((u) => [u.searchParams.get("page"), u.searchParams.get("page_size")])).toEqual([["1", "200"], ["2", "200"]]);
    // The server is always asked for the department's ACTIVE employees only.
    expect(seen.every((u) => u.searchParams.get("department") === "1" && u.searchParams.get("is_active") === "true")).toBe(true);
  });

  it("searches on the server and keeps the chosen person listed", async () => {
    const seen: URL[] = [];
    let chosen = "";
    function Harness() {
      const [value, setValue] = useState("");
      return <OwnerPicker label="New owner" department={1} value={value} onChange={(v) => { chosen = v; setValue(v); }} />;
    }
    server.use(signedInAs("HR"), employeesApi(60, seen));
    renderWithProviders(<Harness />);
    expect(await screen.findByText("60 active employees.")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search employees"), "Person 050");
    expect(await screen.findByText('1 active employee matching "Person 050".')).toBeInTheDocument();
    expect(seen.at(-1)?.searchParams.get("search")).toBe("Person 050");
    await userEvent.click(screen.getByRole("combobox", { name: "New owner" }));
    await userEvent.click(await screen.findByRole("option", { name: "Person 050 (OPS)" }));
    expect(chosen).toBe("1050");
    await userEvent.clear(screen.getByLabelText("Search employees"));
    await userEvent.type(screen.getByLabelText("Search employees"), "Person 001");
    expect(await screen.findByText('1 active employee matching "Person 001".')).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "New owner" })).toHaveTextContent("Person 050 (OPS)");
  });

  it("starts afresh when the department changes", async () => {
    const seen: URL[] = [];
    function Harness() {
      const [department, setDepartment] = useState(1);
      return (
        <>
          <button type="button" onClick={() => setDepartment(2)}>Switch department</button>
          <OwnerPicker label="Owner" department={department} value="" onChange={() => {}} />
        </>
      );
    }
    server.use(signedInAs("HR"), employeesApi(5, seen));
    renderWithProviders(<Harness />);
    await userEvent.type(await screen.findByLabelText("Search employees"), "Person 002");
    expect(await screen.findByText('1 active employee matching "Person 002".')).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Switch department" }));
    expect(screen.getByLabelText("Search employees")).toHaveValue("");
    await waitFor(() => expect(seen.at(-1)?.searchParams.get("department")).toBe("2"));
    // The new department is never asked with the old search term.
    expect(seen.filter((u) => u.searchParams.get("department") === "2").every((u) => !u.searchParams.get("search"))).toBe(true);
  });

  it("says so when the list had to be cut short", async () => {
    let calls = 0;
    server.use(signedInAs("HR"), http.get("*/api/v1/employees/", () => {
      calls += 1;
      return HttpResponse.json({ count: 99999, next: "http://x/?page=next", previous: null, results: [person(calls)] });
    }));
    renderWithProviders(<OwnerPicker label="Owner" department={1} value="" onChange={() => {}} />);
    expect(await screen.findByText("Showing the first 50 active employees. Search to find others.")).toBeInTheDocument();
    expect(calls).toBe(50);
  });

  it("says when nothing matches", async () => {
    server.use(signedInAs("HR"), employeesApi(3));
    renderWithProviders(<OwnerPicker label="New owner" department={1} value="" onChange={() => {}} />);
    await userEvent.type(await screen.findByLabelText("Search employees"), "nobody");
    expect(await screen.findByText('No active employee of this department matches "nobody".')).toBeInTheDocument();
  });

  it("shows a load error instead of an empty list", async () => {
    server.use(signedInAs("HR"), http.get("*/api/v1/employees/", () => HttpResponse.json(
      { code: "permission_denied", message: "You do not have permission to do this.", fields: {} }, { status: 403 })));
    renderWithProviders(<OwnerPicker label="New owner" department={1} value="" onChange={() => {}} />);
    expect(await screen.findByText("Could not load employees: You do not have permission to do this.")).toBeInTheDocument();
  });

  it("lets HR assign the 30th employee of a department through the owner dialog", async () => {
    let assigned: Record<string, unknown> | null = null;
    server.use(
      signedInAs("HR"),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([responsibility()])),
      employeesApi(30),
      http.post("*/api/v1/responsibilities/1/owners/", async ({ request }) => {
        assigned = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({
          id: 2, employee: person(30), effective_from: "2026-10-12", effective_to: null, note: "",
          assigned_by: { id: 1, email: "", full_name: "" }, created_at: "", transferred_tasks: [], today_generation: [],
        }, { status: 201 });
      }),
    );
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    await userEvent.click(await within(table).findByRole("button", { name: "Change owner" }));
    const dialog = await screen.findByRole("dialog", { name: "Owner of Feed Upload" });
    expect(await within(dialog).findByText("30 active employees. Employees of OPS.")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("combobox", { name: "New owner" }));
    await userEvent.click(await screen.findByRole("option", { name: "Person 030 (OPS)" }));
    await userEvent.type(within(dialog).getByLabelText("Owner from"), "2026-10-12");
    await userEvent.click(within(dialog).getByRole("button", { name: "Assign owner" }));
    await waitFor(() => expect(assigned).toEqual({ employee: 1030, effective_from: "2026-10-12", note: "" }));
  });

  it("reports a deleted task as not available, never as generated", async () => {
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([responsibility()])),
      employeesApi(2),
      http.post("*/api/v1/responsibilities/1/owners/", () => HttpResponse.json({
        id: 2, employee: person(1), effective_from: "2026-10-05", effective_to: null, note: "",
        assigned_by: { id: 1, email: "", full_name: "" }, created_at: "", transferred_tasks: [],
        today_generation: [{ schedule_id: 4, occurrence_date: "2026-10-05", result: "task_deleted",
          detail: "Today's task was generated earlier and has since been deleted. It is not generated again." }],
      }, { status: 201 })),
    );
    renderApp("/responsibilities");
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    await userEvent.click(await within(table).findByRole("button", { name: "Change owner" }));
    const dialog = await screen.findByRole("dialog", { name: "Owner of Feed Upload" });
    await userEvent.click(await within(dialog).findByRole("combobox", { name: "New owner" }));
    await userEvent.click(await screen.findByRole("option", { name: "Person 001 (OPS)" }));
    await userEvent.type(within(dialog).getByLabelText("Owner from"), "2026-10-05");
    await userEvent.click(within(dialog).getByRole("button", { name: "Assign owner" }));
    const notice = await screen.findByText(/has since been deleted/);
    expect(notice).not.toHaveTextContent("was generated for them now");
    expect(notice).toHaveTextContent("It is not generated again.");
    expect(notice.closest("[role='alert']")).toHaveClass("MuiAlert-standardWarning");
  });
});
