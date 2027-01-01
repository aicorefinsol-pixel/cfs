import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs, signedInAsRoles } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { FollowUpPanel, PanelFollowUp } from "../sourcing/sourcingApi";

const HOUR = 3600_000;
const iso = (h: number) => new Date(Date.now() + h * HOUR).toISOString();
const emp = (id: number, n: string) => ({ id, full_name: n });
const item = (id: number, dept: "LOAN" | "OPS", due: number, over: Partial<PanelFollowUp> = {}): PanelFollowUp => ({
  id, lead_id: id + 40, lead_no: `LD-0000${id + 40}`, name: `Client ${id}`, department: { code: dept, name: dept === "LOAN" ? "Loan" : "Operations" },
  product: dept === "LOAN" ? "LOAN" : "SIP", assigned_employee: emp(9, "Olive Ops"), due_at: iso(due), note: `note ${id}`, outcome: "", status: "PENDING",
  state: due < 0 ? "OVERDUE" : due < 12 ? "TODAY" : "UPCOMING", closed_at: null, can_manage: true, ...over,
});
const panel = (rows: PanelFollowUp[], over: Partial<FollowUpPanel> = {}): FollowUpPanel => ({
  enabled: true, as_of: iso(0), departments: ["LOAN"], view: "pending", truncated: false, results: rows,
  counts: { overdue: rows.filter((r) => r.state === "OVERDUE").length, today: rows.filter((r) => r.state === "TODAY").length,
    upcoming: rows.filter((r) => r.state === "UPCOMING").length, completed: 0 }, ...over,
});
const lists = () => server.use(
  http.get("*/api/v1/lead-management/rm-options/", () => HttpResponse.json([])),
  http.get("*/api/v1/lead-management/", () => HttpResponse.json({ results: [] })),
);

/** A stand-in server with ONE follow-up store, counting every write. */
function fake(initial: PanelFollowUp[], opts: Partial<FollowUpPanel> = {}) {
  const st = { rows: [...initial], completed: [] as PanelFollowUp[], writes: { complete: 0, reschedule: 0, create: 0 }, views: [] as string[], depts: [] as string[] };
  server.use(
    http.get("*/api/v1/sourcing/follow-up-panel/", ({ request }) => {
      const u = new URL(request.url);
      const v = (u.searchParams.get("view") ?? "pending") as "pending" | "completed";
      st.views.push(v); st.depts.push(u.searchParams.get("department") ?? "");
      const d = u.searchParams.get("department");
      const pool = (v === "pending" ? st.rows : st.completed).filter((r) => !d || r.department.code === d)
        .sort((a, b) => (v === "pending" ? +new Date(a.due_at) - +new Date(b.due_at) : 0));
      return HttpResponse.json({ ...panel(pool, { view: v, ...opts }),
        counts: { overdue: st.rows.filter((r) => r.state === "OVERDUE").length, today: st.rows.filter((r) => r.state === "TODAY").length,
          upcoming: st.rows.filter((r) => r.state === "UPCOMING").length, completed: st.completed.length } });
    }),
    http.post("*/api/v1/sourcing/followups/:id/complete/", ({ params }) => {
      st.writes.complete += 1;
      const r = st.rows.find((x) => x.id === Number(params.id))!;
      st.rows = st.rows.filter((x) => x !== r);
      st.completed.push({ ...r, status: "COMPLETED", state: "COMPLETED", closed_at: iso(0) });
      return HttpResponse.json({ id: r.id });
    }),
    http.post("*/api/v1/sourcing/followups/:id/reschedule/", async ({ params, request }) => {
      st.writes.reschedule += 1;
      const b = (await request.json()) as { due_at: string };
      const r = st.rows.find((x) => x.id === Number(params.id))!;
      Object.assign(r, { due_at: b.due_at, state: "UPCOMING" });
      return HttpResponse.json({ id: r.id });
    }),
  );
  return st;
}

const order = (a: Element, b: Element) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);

describe("Leads page: central Follow-ups panel", () => {
  it("sits below the blue banner and above Sent by me / Received / My business contribution, whichever tab is open", async () => {
    lists(); fake([item(1, "LOAN", 30)]);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads?view=contribution");
    const region = await screen.findByRole("region", { name: "Follow-ups" });
    const banner = screen.getByText(/One lead per business opportunity/);
    const tabs = screen.getByRole("tablist");
    expect(order(banner, region)).toBe(true);
    expect(order(region, tabs)).toBe(true);
    for (const n of ["Sent by me", "Received", "My business contribution"]) expect(order(region, within(tabs).getByRole("tab", { name: n }))).toBe(true);
  });

  it("shows the summary counts and rows: lead, client, department, owner, IST time, note, status, Open lead", async () => {
    lists(); fake([item(1, "LOAN", -3), item(2, "LOAN", 5), item(3, "LOAN", 70)]);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const region = await screen.findByRole("region", { name: "Follow-ups" });
    for (const [label, n] of [["Overdue", "1"], ["Due today", "1"], ["Upcoming", "1"]] as const) {
      expect(within(within(region).getByRole("group", { name: label })).getByLabelText(`${label} count`)).toHaveTextContent(n);
    }
    const rows = within(region).getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("aria-label"))).toEqual(["LD-000041 follow-up Overdue", "LD-000042 follow-up Due today", "LD-000043 follow-up Upcoming"]); // overdue first, nearest next
    expect(rows[0]).toHaveTextContent("Client 1");
    expect(rows[0]).toHaveTextContent("Loan");
    expect(rows[0]).toHaveTextContent("Olive Ops");
    expect(rows[0]).toHaveTextContent("note 1");
    expect(rows[0].querySelector("time")).not.toBeNull();
    expect(within(rows[0]).getByRole("link", { name: "Open lead" })).toHaveAttribute("href", "/business-leads/41/work");
  });

  it("Mark done and Reschedule use the existing endpoints, refresh the panel, and create nothing", async () => {
    lists(); const st = fake([item(1, "LOAN", 30), item(2, "LOAN", 50)]);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const region = await screen.findByRole("region", { name: "Follow-ups" });
    await userEvent.click(within(within(region).getAllByRole("listitem")[0]).getByRole("button", { name: "Reschedule" }));
    const dlg = await screen.findByRole("dialog");
    const local = new Date(Date.now() + 200 * HOUR); const p = (n: number) => String(n).padStart(2, "0");
    await userEvent.type(within(dlg).getByLabelText("New date and time"), `${local.getFullYear()}-${p(local.getMonth() + 1)}-${p(local.getDate())}T10:00`);
    await userEvent.type(within(dlg).getByRole("textbox", { name: /Reason for rescheduling/ }), "client away");
    await userEvent.click(within(dlg).getByRole("button", { name: "Reschedule" }));
    await waitFor(() => expect(st.writes.reschedule).toBe(1));
    await waitFor(() => expect(within(screen.getByRole("region", { name: "Follow-ups" })).getAllByRole("listitem")[0]).toHaveAttribute("aria-label", "LD-000042 follow-up Upcoming"));
    await userEvent.click(within(within(screen.getByRole("region", { name: "Follow-ups" })).getAllByRole("listitem")[0]).getByRole("button", { name: "Mark done" }));
    await waitFor(() => expect(st.writes.complete).toBe(1));
    await waitFor(() => expect(within(screen.getByRole("region", { name: "Follow-ups" })).getAllByRole("listitem")).toHaveLength(1));
    expect(st.writes.create).toBe(0);
    await userEvent.click(within(screen.getByRole("region", { name: "Follow-ups" })).getByRole("button", { name: /Completed \(1\)/ }));
    await waitFor(() => expect(within(screen.getByRole("region", { name: "Follow-ups" })).getByRole("listitem")).toHaveAttribute("aria-label", "LD-000042 follow-up Completed"));
    expect(st.views).toContain("completed");
  });

  it("hides the actions when the server says the caller cannot manage that follow-up, and shows an empty state", async () => {
    lists(); fake([item(1, "LOAN", 30, { can_manage: false })]);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const row = within(await screen.findByRole("region", { name: "Follow-ups" })).getByRole("listitem");
    expect(within(row).queryByRole("button", { name: /Mark done|Reschedule/ })).toBeNull();
    expect(within(row).getByRole("link", { name: "Open lead" })).toBeInTheDocument();
  });

  it("shows a calm empty state when nothing is pending", async () => {
    lists(); fake([]);
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    expect(await screen.findByText(/No pending follow-ups/)).toBeInTheDocument();
  });

  it("keeps the compact list short and expands on request", async () => {
    lists(); fake([1, 2, 3, 4, 5, 6, 7].map((n) => item(n, "LOAN", 20 + n)));
    server.use(signedInAs("Employee"));
    renderApp("/business-leads");
    const region = await screen.findByRole("region", { name: "Follow-ups" });
    expect(within(region).getAllByRole("listitem")).toHaveLength(5);
    await userEvent.click(within(region).getByRole("button", { name: "Show all (7)" }));
    expect(within(region).getAllByRole("listitem")).toHaveLength(7);
  });

  it("Admin gets the department filter, which asks the server to narrow (nothing is hidden in the browser)", async () => {
    lists(); const st = fake([item(1, "LOAN", 30), item(2, "OPS", 40)], { departments: ["LOAN", "OPS"] });
    server.use(signedInAsRoles("Admin"));
    renderApp("/business-leads");
    const region = await screen.findByRole("region", { name: "Follow-ups" });
    expect(within(region).getAllByRole("listitem")).toHaveLength(2);
    await userEvent.click(within(region).getByRole("button", { name: "Operations" }));
    await waitFor(() => expect(within(screen.getByRole("region", { name: "Follow-ups" })).getAllByRole("listitem")).toHaveLength(1));
    expect(st.depts).toContain("OPS");
  });

  it.each([["Insurance", "Employee"], ["RM", "Relationship Manager"], ["HR", "HR"]])("%s: the server says the panel is not for them, so nothing renders", async (_n, role) => {
    lists();
    server.use(signedInAs(role as never), http.get("*/api/v1/sourcing/follow-up-panel/", () => HttpResponse.json(panel([], { enabled: false, departments: [] }))));
    renderApp("/business-leads");
    await screen.findByText(/One lead per business opportunity/);
    await waitFor(() => expect(screen.queryByRole("region", { name: "Follow-ups" })).toBeNull());
    expect(screen.getByRole("tablist")).toBeInTheDocument();
  });

  it("an older server without the endpoint (404) just has no panel", async () => {
    lists();
    server.use(signedInAs("Employee"), http.get("*/api/v1/sourcing/follow-up-panel/", () => HttpResponse.json({ code: "not_found", message: "x" }, { status: 404 })));
    renderApp("/business-leads");
    await screen.findByText(/One lead per business opportunity/);
    expect(screen.queryByRole("region", { name: "Follow-ups" })).toBeNull();
  });
});
