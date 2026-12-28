import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { LoginHistoryEntry } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const ROWS: LoginHistoryEntry[] = [
  { id: 3, occurred_at: "2026-12-18T04:30:00Z", outcome: "FAILED", email: "priya@example.com", user_id: 5, ip: "10.0.0.8", user_agent: "Firefox" },
  { id: 2, occurred_at: "2026-12-18T04:00:00Z", outcome: "SUCCESS", email: "priya@example.com", user_id: 5, ip: "10.0.0.7", user_agent: "Chrome" },
  { id: 1, occurred_at: "2026-12-17T10:00:00Z", outcome: "SIGN_OUT", email: "meera@example.com", user_id: 6, ip: null, user_agent: "" },
];

describe("Login history page (Dec 2026)", () => {
  it("lists the sign-in trail and sends the chosen filters to the server", async () => {
    const seen: URL[] = [];
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/login-history/", ({ request }) => {
        const url = new URL(request.url);
        seen.push(url);
        const outcome = url.searchParams.get("outcome");
        const results = ROWS.filter((r) => !outcome || r.outcome === outcome);
        return HttpResponse.json({ count: results.length, next: null, previous: null, results });
      }),
    );
    renderApp("/admin/login-history");
    expect(await screen.findByRole("heading", { name: "Login history" })).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Login history" });
    expect(await within(table).findByText("Failed attempt")).toBeInTheDocument();
    expect(within(table).getByText("Signed in")).toBeInTheDocument();
    expect(within(table).getByText("Signed out")).toBeInTheDocument();
    expect(within(table).getByText("meera@example.com")).toBeInTheDocument();
    expect(within(table).getAllByText("not recorded").length).toBeGreaterThan(0);

    await userEvent.click(screen.getByRole("combobox", { name: "Outcome" }));
    await userEvent.click(await screen.findByRole("option", { name: "Failed attempt" }));
    await waitFor(() => expect(seen.at(-1)?.searchParams.get("outcome")).toBe("FAILED"));
    await waitFor(() => expect(within(table).queryByText("Signed out")).toBeNull());
  }, 30000);

  it("appears in the menu for a person with audit access and not for an Employee", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    await within(nav).findByRole("link", { name: "Home" });
    expect(within(nav).queryByRole("link", { name: "Login history" })).toBeNull();
  });

  it("is reachable from the menu for an Admin", async () => {
    server.use(signedInAs("Admin"));
    // 25 Dec 2026: the Admin Panel lists it as a tab under Settings
    renderApp("/settings");
    const nav = await screen.findByRole("navigation", { name: "Settings tabs" });
    expect(await within(nav).findByRole("link", { name: "Login history" })).toHaveAttribute("href", "/admin/login-history");
  });
});
