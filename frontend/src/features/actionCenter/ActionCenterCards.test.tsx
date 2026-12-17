/** N6 (27 Oct 2026): the RM Daily Action Center cards are behind VITE_ACTION_CENTER (off by
 * default: Home sends no new request) and the server flag (404 = hidden); RM-only; each card
 * loads on its own. */
import { screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AwaitingFirstCall, MyWork } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const FIRST: AwaitingFirstCall = { limit_seconds: 7200, counts: { total: 2, due: 1, overdue: 1 }, results: [
  { lead: 31, name: "Meera Shah", assigned_at: "2026-11-02T04:30:00Z", due_at: "2026-11-02T06:30:00Z", state: "OVERDUE" },
  { lead: 32, name: "Karan Joshi", assigned_at: "2026-11-02T08:00:00Z", due_at: "2026-11-02T10:00:00Z", state: "DUE" },
] };
const COUNTS = { total: 4, completed: 1, pending: 3, overdue: 2, completed_late: 0 };
const WORK: MyWork = { date: "2026-11-02", responsibilities: COUNTS, tasks: { ...COUNTS, total: 2, pending: 2, overdue: 1, completed: 0 } };

function track() {
  const urls: string[] = [];
  server.events.on("request:start", ({ request }) => { if (request.url.includes("/action-center/")) urls.push(request.url); });
  return urls;
}

afterEach(() => { vi.unstubAllEnvs(); server.events.removeAllListeners(); });

describe("RM Daily Action Center (N6)", () => {
  it("is off by default: Home sends no Action Center request", async () => {
    const urls = track();
    server.use(signedInAs("Relationship Manager"));
    renderApp("/");
    expect(await screen.findByRole("heading", { name: /Welcome/ })).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 50));
    expect(urls).toEqual([]);
    expect(screen.queryByRole("heading", { name: "Awaiting first call" })).toBeNull();
  });

  it("with the flag on, shows the RM's first calls and work", async () => {
    vi.stubEnv("VITE_ACTION_CENTER", "true");
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/action-center/awaiting-first-call/", () => HttpResponse.json(FIRST)),
      http.get("*/api/v1/action-center/my-work/", () => HttpResponse.json(WORK)));
    renderApp("/");
    const first = (await screen.findByRole("heading", { name: "Awaiting first call" })).closest("section") as HTMLElement;
    expect(await within(first).findByText("1 overdue")).toBeInTheDocument();
    expect(within(first).getByText("Meera Shah")).toBeInTheDocument();
    expect(within(first).getAllByRole("link", { name: "Open" })[0]).toHaveAttribute("href", "/my-leads/31");
    const work = screen.getByRole("heading", { name: "My work today" }).closest("section") as HTMLElement;
    expect(await within(work).findByText("1 of 4 done · 3 pending · 2 overdue")).toBeInTheDocument();
    expect(within(work).getByText("2 open · 1 overdue · 0 completed today")).toBeInTheDocument();
  });

  it("stays hidden while the server flag is off", async () => {
    vi.stubEnv("VITE_ACTION_CENTER", "true");
    const notFound = () => HttpResponse.json({ code: "not_found", message: "Not found.", fields: {} }, { status: 404 });
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/action-center/awaiting-first-call/", notFound),
      http.get("*/api/v1/action-center/my-work/", notFound));
    const urls = track();
    renderApp("/");
    await waitFor(() => expect(urls).toHaveLength(2));
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole("heading", { name: "Awaiting first call" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "My work today" })).toBeNull();
  });

  it("one failing card never blanks the other", async () => {
    vi.stubEnv("VITE_ACTION_CENTER", "true");
    server.use(signedInAs("Relationship Manager"),
      http.get("*/api/v1/action-center/awaiting-first-call/", () =>
        HttpResponse.json({ code: "error", message: "Something went wrong.", fields: {} }, { status: 500 })),
      http.get("*/api/v1/action-center/my-work/", () => HttpResponse.json(WORK)));
    renderApp("/");
    const first = (await screen.findByRole("heading", { name: "Awaiting first call" })).closest("section") as HTMLElement;
    expect(await within(first).findByRole("alert", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(await screen.findByText("1 of 4 done · 3 pending · 2 overdue")).toBeInTheDocument();
  });

  it("is RM-only even with the flag on", async () => {
    vi.stubEnv("VITE_ACTION_CENTER", "true");
    const urls = track();
    server.use(signedInAs("Admin"));
    renderApp("/");
    expect(await screen.findByRole("heading", { name: /Welcome/ })).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 50));
    expect(urls).toEqual([]);
  });
});
