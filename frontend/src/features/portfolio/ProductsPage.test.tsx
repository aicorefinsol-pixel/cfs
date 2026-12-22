/** Portfolio Product Master (Phase 1): shown only when the SERVER's access answer says so. A Boss
 * holds Admin's permissions in /me, yet the server answers can_manage = false, so nothing is shown
 * and no product request is made. Changes need a reason and send only what changed. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs, signedInAsRoles } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { PortfolioProduct, ProductEvent } from "./productsApi";

const PRODUCT = (over: Partial<PortfolioProduct> = {}): PortfolioProduct => ({
  id: 1, code: "EXAMPLE_FUND_A", name: "Example Fund A", product_type: "MUTUAL_FUND", category: 3, category_code: "LUMPSUM_MF",
  category_name: "Mutual fund lump sum", provider: "Example AMC", plan: "REGULAR", option: "GROWTH", exit_load_disclosure: "Example text",
  is_active: true, version: 1, created_by_name: "Asha Admin", created_at: "2026-11-14T10:00:00Z", updated_by_name: "Asha Admin",
  updated_at: "2026-11-14T10:00:00Z", last_reason: "Initial entry", ...over,
});
const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const NOT_FOUND = { code: "not_found", message: "Not found.", fields: {} };

// The create dialog has nine controlled MUI fields, two of them auto-sizing textareas, and each
// typed key re-renders all of them: about 65 ms per key, and 4.5 s for the first 14 keys when the
// file starts cold. The two journeys that fill the whole form (58 and 66 characters) took 4.0 to
// 6.1 s in the full runs and the duplicate-code one timed out at 10 s before its request was sent.
// What they test is the server's answer, not keystroke handling, so they paste each value: the
// same controlled value arrives with one input event per field.
async function fill(field: HTMLElement, text: string) {
  await userEvent.click(field);
  await userEvent.paste(text);
}

type Seen = { method: string; url: string; body?: unknown };

function serve(access: { can_manage: boolean } | "off", products: PortfolioProduct[] = [PRODUCT()]) {
  const seen: Seen[] = [];
  server.use(
    http.get("*/api/v1/portfolio-products/access/", () =>
      access === "off" ? HttpResponse.json(NOT_FOUND, { status: 404 }) : HttpResponse.json(access)),
    http.get("*/api/v1/portfolio-products/", ({ request }) => {
      seen.push({ method: "GET", url: new URL(request.url).search });
      return HttpResponse.json(page(products));
    }),
    http.get("*/api/v1/crm/options/categories/", () => HttpResponse.json([
      { id: 3, code: "LUMPSUM_MF", name: "Mutual fund lump sum", kpi_bucket: "LUMPSUM", sort_order: 1, is_active: true },
    ])),
    http.post("*/api/v1/portfolio-products/", async ({ request }) => {
      seen.push({ method: "POST", url: "create", body: await request.json() });
      return HttpResponse.json(PRODUCT({ id: 2, code: "NEW_FUND" }), { status: 201 });
    }),
    http.patch("*/api/v1/portfolio-products/:id/", async ({ request }) => {
      seen.push({ method: "PATCH", url: "update", body: await request.json() });
      return HttpResponse.json(PRODUCT({ version: 2, name: "Renamed" }));
    }),
    http.post("*/api/v1/portfolio-products/:id/deactivate/", async ({ request }) => {
      seen.push({ method: "POST", url: "deactivate", body: await request.json() });
      return HttpResponse.json(PRODUCT({ is_active: false, version: 2 }));
    }),
    http.post("*/api/v1/portfolio-products/:id/reactivate/", async ({ request }) => {
      seen.push({ method: "POST", url: "reactivate", body: await request.json() });
      return HttpResponse.json(PRODUCT({ is_active: true, version: 3 }));
    }),
  );
  return seen;
}

describe("Portfolio Product Master access", () => {
  it("Dec 2026: the menu entry is hidden from an Admin even when the server says they can manage products (hide only)", async () => {
    server.use(signedInAs("Admin"));
    serve({ can_manage: true });
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    await within(nav).findByRole("link", { name: "Home" });
    await new Promise((r) => setTimeout(r, 300)); // give the access answer time to arrive
    expect(within(nav).queryByRole("link", { name: "Portfolio products" })).toBeNull();
  });

  it("the page itself still opens for that Admin: nothing was removed", async () => {
    server.use(signedInAs("Admin"));
    serve({ can_manage: true });
    renderApp("/admin/portfolio-products");
    expect(await screen.findByRole("table", { name: "Portfolio products" })).toBeInTheDocument();
  });

  it("shows no entry and no product request to a Boss whose permission list contains the Admin grant", async () => {
    server.use(signedInAsRoles("Admin", "Boss")); // a Boss also holds Admin: manage_products is in /me
    const seen = serve({ can_manage: false });
    renderApp("/admin/portfolio-products");
    expect(await screen.findByText("The Product Master is not available to you.")).toBeInTheDocument();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Portfolio products" })).toBeNull();
    expect(seen.filter((s) => s.method === "GET")).toEqual([]); // the list was never asked for
  });

  it("shows nothing while the baseline flag is off (the access endpoint answers 404)", async () => {
    server.use(signedInAs("Admin"));
    const seen = serve("off");
    renderApp("/admin/portfolio-products");
    expect(await screen.findByText("The Product Master is not available to you.")).toBeInTheDocument();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Portfolio products" })).toBeNull();
    expect(seen).toEqual([]);
  });

  it("is hidden by default in every other screen (the shared handler answers 404)", async () => {
    server.use(signedInAs("Admin"));
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Portfolio products" })).toBeNull();
  });

  /** Requests to the access endpoint while the home screen is shown to this person. */
  async function accessRequests(who: ReturnType<typeof signedInAs>, answer = { can_manage: true }) {
    let asked = 0;
    server.use(
      who,
      http.get("*/api/v1/portfolio-products/access/", () => {
        asked += 1;
        return HttpResponse.json(answer);
      }),
    );
    renderApp("/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    return { asked: () => asked, nav };
  }

  it.each(["Employee", "HR", "Operations Manager", "MIS Executive"] as const)(
    "makes no access request for a %s: only an Admin or a Boss can be told yes or no",
    async (role) => {
      const { asked, nav } = await accessRequests(signedInAs(role));
      await new Promise((r) => setTimeout(r, 300)); // give a wrongly enabled query time to fire
      expect(asked()).toBe(0);
      expect(within(nav).queryByRole("link", { name: "Portfolio products" })).toBeNull();
    },
  );

  it("still asks the server for an Admin, but the entry stays hidden from the Admin menu", async () => {
    const { asked, nav } = await accessRequests(signedInAs("Admin"));
    await waitFor(() => expect(asked()).toBeGreaterThan(0));
    expect(within(nav).queryByRole("link", { name: "Portfolio products" })).toBeNull();
  });

  it("still asks the server for a Boss, and the server's no hides the entry", async () => {
    const { asked, nav } = await accessRequests(signedInAsRoles("Admin", "Boss"), { can_manage: false });
    await waitFor(() => expect(asked()).toBeGreaterThan(0));
    expect(within(nav).queryByRole("link", { name: "Portfolio products" })).toBeNull();
  });

  it("asks for a role list that holds only Boss as well", async () => {
    const { asked } = await accessRequests(signedInAsRoles("Boss"), { can_manage: false });
    await waitFor(() => expect(asked()).toBeGreaterThan(0));
  });
});

describe("Portfolio Product Master (Admin)", () => {
  it("lists products with their identity, status and actions", async () => {
    server.use(signedInAs("Admin"));
    serve({ can_manage: true }, [PRODUCT(), PRODUCT({ id: 2, code: "FUND_TWO", name: "Fund Two", is_active: false, plan: "", option: "" })]);
    renderApp("/admin/portfolio-products");
    const table = await screen.findByRole("table", { name: "Portfolio products" });
    const one = (await within(table).findByText("EXAMPLE_FUND_A")).closest("tr") as HTMLElement;
    expect(one).toHaveTextContent("MUTUAL_FUND");
    expect(one).toHaveTextContent("Mutual fund lump sum");
    expect(one).toHaveTextContent("REGULAR / GROWTH");
    expect(within(one).getByText("Active")).toBeInTheDocument();
    const two = within(table).getByText("FUND_TWO").closest("tr") as HTMLElement;
    expect(within(two).getByText("Inactive")).toBeInTheDocument();
    expect(within(two).getByRole("button", { name: "Reactivate" })).toBeInTheDocument();
    expect(within(one).getByRole("button", { name: "Deactivate" })).toBeInTheDocument();
  });

  it("filters by search and status through the server", async () => {
    server.use(signedInAs("Admin"));
    const seen = serve({ can_manage: true });
    renderApp("/admin/portfolio-products");
    await screen.findByRole("table", { name: "Portfolio products" });
    await userEvent.type(screen.getByLabelText("Search code or name"), "flex");
    await waitFor(() => expect(seen.some((s) => s.url.includes("q=flex"))).toBe(true));
    await userEvent.click(screen.getByRole("combobox", { name: "Status" }));
    await userEvent.click(await screen.findByRole("option", { name: "Inactive" }));
    await waitFor(() => expect(seen.some((s) => s.url.includes("active=0"))).toBe(true));
  });

  it("creates a product only with the required fields and a reason, and sends exactly them", async () => {
    server.use(signedInAs("Admin"));
    const seen = serve({ can_manage: true });
    renderApp("/admin/portfolio-products");
    await userEvent.click(await screen.findByRole("button", { name: "New product" }));
    const dialog = within(await screen.findByRole("dialog"));
    const create = dialog.getByRole("button", { name: "Create product" });
    expect(create).toBeDisabled();
    await fill(dialog.getByLabelText(/^Code/), "NEW_FUND");
    await fill(dialog.getByLabelText(/^Name/), "New Fund");
    await fill(dialog.getByLabelText(/^Product type/), "MUTUAL_FUND");
    await userEvent.click(dialog.getByRole("combobox", { name: /Category/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Mutual fund lump sum" }));
    await fill(dialog.getByLabelText(/^Provider/), "Example AMC");
    expect(create).toBeDisabled(); // no reason yet
    await fill(dialog.getByLabelText(/^Reason for this entry/), "Added from the approved list");
    await userEvent.click(create);
    await waitFor(() => expect(seen.find((s) => s.url === "create")?.body).toEqual({
      code: "NEW_FUND", name: "New Fund", product_type: "MUTUAL_FUND", category: 3, provider: "Example AMC", plan: "", option: "",
      exit_load_disclosure: "", reason: "Added from the approved list",
    }));
  });

  it("offers only active categories when creating a product (D-09)", async () => {
    server.use(signedInAs("Admin"));
    serve({ can_manage: true });
    server.use(http.get("*/api/v1/crm/options/categories/", () => HttpResponse.json([
      { id: 3, code: "LUMPSUM_MF", name: "Mutual fund lump sum", kpi_bucket: "LUMPSUM", sort_order: 1, is_active: true },
      { id: 4, code: "OLD_BUCKET", name: "Retired category", kpi_bucket: "NONE", sort_order: 2, is_active: false },
    ])));
    renderApp("/admin/portfolio-products");
    await userEvent.click(await screen.findByRole("button", { name: "New product" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("combobox", { name: /Category/ }));
    expect(await screen.findByRole("option", { name: "Mutual fund lump sum" })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Retired category" })).not.toBeInTheDocument();
  });

  it("shows the server's field error on a duplicate code", async () => {
    server.use(signedInAs("Admin"));
    serve({ can_manage: true });
    server.use(http.post("*/api/v1/portfolio-products/", () =>
      HttpResponse.json({ code: "duplicate_code", message: "A product with this code already exists.", fields: {} }, { status: 409 })));
    renderApp("/admin/portfolio-products");
    await userEvent.click(await screen.findByRole("button", { name: "New product" }));
    const dialog = within(await screen.findByRole("dialog"));
    await fill(dialog.getByLabelText(/^Code/), "EXAMPLE_FUND_A");
    await fill(dialog.getByLabelText(/^Name/), "Again");
    await fill(dialog.getByLabelText(/^Product type/), "MUTUAL_FUND");
    await userEvent.click(dialog.getByRole("combobox", { name: /Category/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Mutual fund lump sum" }));
    await fill(dialog.getByLabelText(/^Provider/), "Example AMC");
    await fill(dialog.getByLabelText(/^Reason for this entry/), "Duplicate attempt");
    await userEvent.click(dialog.getByRole("button", { name: "Create product" }));
    expect(await dialog.findByText("A product with this code already exists.")).toBeInTheDocument();
  });

  it("edits only name and disclosure, needs a reason, and sends only what changed with the version", async () => {
    server.use(signedInAs("Admin"));
    const seen = serve({ can_manage: true });
    renderApp("/admin/portfolio-products");
    const table = await screen.findByRole("table", { name: "Portfolio products" });
    await userEvent.click(within((await within(table).findByText("EXAMPLE_FUND_A")).closest("tr") as HTMLElement).getByRole("button", { name: "Edit" }));
    const dialog = within(await screen.findByRole("dialog"));
    // identity fields are not inputs
    for (const label of ["Code", "Product type", "Category", "Provider", "Plan", "Option"]) {
      expect(dialog.queryByLabelText(new RegExp(`^${label}`))).toBeNull();
    }
    expect(dialog.getByText(/These identity fields cannot be changed/)).toBeInTheDocument();
    const save = dialog.getByRole("button", { name: "Save change" });
    expect(save).toBeDisabled(); // nothing changed yet
    await userEvent.clear(dialog.getByLabelText("Name"));
    await userEvent.type(dialog.getByLabelText("Name"), "Renamed");
    expect(save).toBeDisabled(); // no reason yet
    await userEvent.type(dialog.getByLabelText(/^Reason for this change/), "Corrected after the factsheet");
    await userEvent.click(save);
    await waitFor(() => expect(seen.find((s) => s.url === "update")?.body).toEqual({
      version: 1, reason: "Corrected after the factsheet", name: "Renamed",
    }));
  });

  it("shows a stale-version refusal from the server", async () => {
    server.use(signedInAs("Admin"));
    serve({ can_manage: true });
    server.use(http.patch("*/api/v1/portfolio-products/:id/", () =>
      HttpResponse.json({ code: "version_conflict", message: "The product changed since you opened it. Reload and try again.", fields: {} }, { status: 409 })));
    renderApp("/admin/portfolio-products");
    const table = await screen.findByRole("table", { name: "Portfolio products" });
    await userEvent.click(within((await within(table).findByText("EXAMPLE_FUND_A")).closest("tr") as HTMLElement).getByRole("button", { name: "Edit" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText("Exit-load disclosure"), " more");
    await userEvent.type(dialog.getByLabelText(/^Reason for this change/), "Update");
    await userEvent.click(dialog.getByRole("button", { name: "Save change" }));
    expect(await dialog.findByText(/changed since you opened it/)).toBeInTheDocument();
  });

  it("deactivates and reactivates only with a reason and the version", async () => {
    server.use(signedInAs("Admin"));
    const seen = serve({ can_manage: true }, [PRODUCT(), PRODUCT({ id: 2, code: "FUND_TWO", name: "Fund Two", is_active: false, version: 2 })]);
    renderApp("/admin/portfolio-products");
    const table = await screen.findByRole("table", { name: "Portfolio products" });
    await userEvent.click(within((await within(table).findByText("EXAMPLE_FUND_A")).closest("tr") as HTMLElement).getByRole("button", { name: "Deactivate" }));
    let dialog = within(await screen.findByRole("dialog"));
    const go = dialog.getByRole("button", { name: "Deactivate" });
    expect(go).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/^Reason for this change/), "Closed to new business");
    await userEvent.click(go);
    await waitFor(() => expect(seen.find((s) => s.url === "deactivate")?.body).toEqual({ version: 1, reason: "Closed to new business" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    await userEvent.click(within(within(table).getByText("FUND_TWO").closest("tr") as HTMLElement).getByRole("button", { name: "Reactivate" }));
    dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/^Reason for this change/), "Reopened");
    await userEvent.click(dialog.getByRole("button", { name: "Reactivate" }));
    await waitFor(() => expect(seen.find((s) => s.url === "reactivate")?.body).toEqual({ version: 2, reason: "Reopened" }));
  });

  it("shows the product's history with its reasons and what changed", async () => {
    server.use(signedInAs("Admin"));
    serve({ can_manage: true });
    const events: ProductEvent[] = [
      { id: 1, version: 1, action: "CREATED", actor_name: "Asha Admin", reason: "Initial entry", snapshot_old: null,
        snapshot_new: { name: "Example Fund A", is_active: true }, created_at: "2026-11-14T10:00:00Z" },
      { id: 2, version: 2, action: "UPDATED", actor_name: "Asha Admin", reason: "Corrected after the factsheet",
        snapshot_old: { name: "Example Fund A", is_active: true }, snapshot_new: { name: "Renamed", is_active: true }, created_at: "2026-11-14T11:00:00Z" },
    ];
    server.use(http.get("*/api/v1/portfolio-products/:id/history/", () => HttpResponse.json(events)));
    renderApp("/admin/portfolio-products");
    const table = await screen.findByRole("table", { name: "Portfolio products" });
    await userEvent.click(within((await within(table).findByText("EXAMPLE_FUND_A")).closest("tr") as HTMLElement).getByRole("button", { name: "History" }));
    const list = await screen.findByRole("list", { name: "Product history" });
    expect(list).toHaveTextContent("Created · version 1");
    expect(list).toHaveTextContent("Updated · version 2");
    expect(list).toHaveTextContent("Corrected after the factsheet");
    expect(list).toHaveTextContent("name: Example Fund A → Renamed");
  });
});
