import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { InsuranceClient } from "./clientPolicyApi";
import {
  CLIENT, CLIENT_HISTORY, baseHandlers, capture, err, page, policyWith, type Captured,
} from "./clientPolicy.fixtures";

function clientHandlers(seen: Captured[] = [], list: InsuranceClient[] = [CLIENT]) {
  const record = capture(seen);
  return [
    ...baseHandlers(),
    http.get("*/api/v1/insurance/clients/", async (info) => { await record(info); return HttpResponse.json(page(list)); }),
    http.get("*/api/v1/insurance/clients/9/", () => HttpResponse.json(CLIENT)),
    http.get("*/api/v1/insurance/clients/9/history/", () => HttpResponse.json(CLIENT_HISTORY)),
    http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([policyWith()]))),
  ];
}

describe("Insurance clients: access (UI mirrors the server rule)", () => {
  it("sends a user without Insurance access to the 403 page, even by direct URL", async () => {
    server.use(signedInAs("Admin"));
    renderApp("/insurance/clients");
    expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Insurance clients" })).toBeNull();
  });

  it.each(["/insurance/clients/9", "/insurance/policies", "/insurance/policies/40", "/insurance/renewals", "/insurance/insurers"])(
    "refuses the Insurance role alone at %s when the server says access is not granted", async (path) => {
      server.use(signedInAs("Insurance"));
      renderApp(path);
      expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
    });

  it("shows the four new navigation items only with Insurance access", async () => {
    server.use(...clientHandlers());
    renderApp("/insurance/clients");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const labels = within(nav).getAllByRole("link").map((l) => l.textContent);
    expect(labels).toEqual(expect.arrayContaining(["Insurance Clients", "Insurance Policies", "Insurance Renewals", "Insurers"]));
  });
});

describe("Insurance clients: list", () => {
  it("lists clients and sends search and status filters to the server", async () => {
    const seen: Captured[] = [];
    server.use(...clientHandlers(seen));
    renderApp("/insurance/clients");
    const table = await screen.findByRole("table", { name: "Insurance clients" });
    expect(await within(table).findByText("Kavita Sharma")).toBeInTheDocument();
    expect(within(table).getByText("98765 43210")).toBeInTheDocument();
    expect(seen[0].url.searchParams.get("active")).toBe("true");
    await userEvent.type(screen.getByLabelText("Search name or mobile"), "kav");
    await userEvent.click(screen.getByRole("combobox", { name: /^Status/ }));
    await userEvent.click(await screen.findByRole("option", { name: "All clients" }));
    await waitFor(() => {
      const last = seen[seen.length - 1].url.searchParams;
      expect(last.get("q")).toBe("kav");
      expect(last.has("active")).toBe(false);
    });
  });

  it("shows an empty state and a server error", async () => {
    server.use(...clientHandlers([], []));
    const { unmount } = renderApp("/insurance/clients");
    expect(await screen.findByText(/No insurance clients yet/)).toBeInTheDocument();
    unmount();
    server.use(http.get("*/api/v1/insurance/clients/", () => err(500, "server_error", "The server could not load clients.")));
    renderApp("/insurance/clients");
    expect(await screen.findByText("The server could not load clients.")).toBeInTheDocument();
  });
});

async function openNewClient() {
  await userEvent.click(await screen.findByRole("button", { name: "New client" }));
  return screen.findByRole("dialog", { name: "New insurance client" });
}

describe("Insurance clients: create", () => {
  it("validates name, mobile and email before calling the server", async () => {
    const seen: Captured[] = [];
    server.use(...clientHandlers(), http.post("*/api/v1/insurance/clients/", async (info) => { await capture(seen)(info); return HttpResponse.json(CLIENT, { status: 201 }); }));
    renderApp("/insurance/clients");
    const dialog = await openNewClient();
    await userEvent.type(within(dialog).getByLabelText(/^Mobile/), "98765x");
    await userEvent.type(within(dialog).getByLabelText(/^Email/), "not-an-email");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create client" }));
    expect(await within(dialog).findByText("Enter the client's name.")).toBeInTheDocument();
    expect(within(dialog).getByText(/Use digits only/)).toBeInTheDocument();
    expect(within(dialog).getByText("Enter a valid email address.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
  });

  it("warns about a duplicate, lists the matches and saves only after explicit confirmation", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    server.use(...clientHandlers(), http.post("*/api/v1/insurance/clients/", async (info) => {
      await record(info);
      if (!seen[seen.length - 1].body?.confirm_duplicate) {
        return err(409, "duplicate_client_found", "An Insurance client with the same name or mobile number already exists.", {
          duplicates: [{ id: 4, name: "Kavita Sharma", mobile: "9876543210", is_active: false, matched_on: ["name", "mobile"] }],
        });
      }
      return HttpResponse.json(CLIENT, { status: 201 });
    }));
    renderApp("/insurance/clients");
    const dialog = await openNewClient();
    await userEvent.type(within(dialog).getByLabelText(/^Client name/), "Kavita Sharma");
    await userEvent.type(within(dialog).getByLabelText(/^Mobile/), "+91 98765 43210");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create client" }));
    const matches = await within(dialog).findByRole("list", { name: "Possible duplicates" });
    expect(matches).toHaveTextContent("Kavita Sharma, 9876543210 (inactive) (same name and mobile)");
    const save = within(dialog).getByRole("button", { name: "Create client" });
    expect(save).toBeDisabled();
    expect(seen[0].body).not.toHaveProperty("confirm_duplicate");
    await userEvent.click(within(dialog).getByRole("checkbox", { name: /different client/ }));
    await userEvent.click(save);
    expect(await screen.findByRole("heading", { name: "Kavita Sharma" })).toBeInTheDocument();
    expect(seen[1].body).toMatchObject({ name: "Kavita Sharma", mobile: "+91 98765 43210", confirm_duplicate: true });
  });

  it("needs a fresh confirmation when the name or mobile changes after a warning", async () => {
    server.use(...clientHandlers(), http.post("*/api/v1/insurance/clients/", () =>
      err(409, "duplicate_client_found", "Duplicate.", { duplicates: [{ id: 4, name: "K", mobile: "9876543210", is_active: true, matched_on: ["mobile"] }] })));
    renderApp("/insurance/clients");
    const dialog = await openNewClient();
    await userEvent.type(within(dialog).getByLabelText(/^Client name/), "K");
    await userEvent.type(within(dialog).getByLabelText(/^Mobile/), "9876543210");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create client" }));
    await userEvent.click(await within(dialog).findByRole("checkbox", { name: /different client/ }));
    await userEvent.type(within(dialog).getByLabelText(/^Mobile/), "1");
    expect(within(dialog).queryByRole("checkbox", { name: /different client/ })).toBeNull();
  });

  it("shows a server field error next to the field", async () => {
    server.use(...clientHandlers(), http.post("*/api/v1/insurance/clients/", () =>
      err(400, "validation_error", "Check the highlighted fields.", { responsible_employee: ["Choose an active employee."] })));
    renderApp("/insurance/clients");
    const dialog = await openNewClient();
    await userEvent.type(within(dialog).getByLabelText(/^Client name/), "A");
    await userEvent.type(within(dialog).getByLabelText(/^Mobile/), "9876543210");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create client" }));
    expect(await within(dialog).findByText("Choose an active employee.")).toBeInTheDocument();
  });
});

describe("Insurance client: detail, edit, activation, prospect link", () => {
  it("shows details, policies and the history with old and new values", async () => {
    server.use(...clientHandlers());
    renderApp("/insurance/clients/9");
    expect(await screen.findByRole("heading", { name: "Kavita Sharma" })).toBeInTheDocument();
    expect(screen.getByText("12 MI Road, Jaipur")).toBeInTheDocument();
    const policies = await screen.findByRole("table", { name: "Policies of Kavita Sharma" });
    expect(await within(policies).findByText("SH/2026/0001")).toBeInTheDocument();
    const history = await screen.findByRole("list", { name: "Client history" });
    expect(within(history).getByText("Address: Old address → 12 MI Road, Jaipur")).toBeInTheDocument();
    expect(within(history).getByText("Client created")).toBeInTheDocument();
  });

  it("shows a 404 from the server", async () => {
    server.use(...baseHandlers(), http.get("*/api/v1/insurance/clients/999/", () => err(404, "not_found", "Insurance client not found.")),
      http.get("*/api/v1/insurance/clients/999/history/", () => err(404, "not_found", "Insurance client not found.")),
      http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([]))));
    renderApp("/insurance/clients/999");
    expect(await screen.findByText("Insurance client not found.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to Insurance clients" })).toBeInTheDocument();
  });

  it("edits only the changed fields with the loaded version; a duplicate on edit also needs confirmation", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    server.use(...clientHandlers(), http.patch("*/api/v1/insurance/clients/9/", async (info) => {
      await record(info);
      if (!seen[seen.length - 1].body?.confirm_duplicate) {
        return err(409, "duplicate_client_found", "Duplicate.", { duplicates: [{ id: 4, name: "Other", mobile: "9000000001", is_active: true, matched_on: ["mobile"] }] });
      }
      return HttpResponse.json({ ...CLIENT, mobile: "9000000001", version: 3 });
    }));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Edit client" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Kavita Sharma" });
    const mobile = within(dialog).getByLabelText(/^Mobile/);
    await userEvent.clear(mobile);
    await userEvent.type(mobile, "9000000001");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await userEvent.click(await within(dialog).findByRole("checkbox", { name: /different client/ }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Client saved.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 2, mobile: "9000000001" });
    expect(seen[1].body).toEqual({ version: 2, mobile: "9000000001", confirm_duplicate: true });
  });

  it("explains a version conflict and offers to reload", async () => {
    server.use(...clientHandlers(), http.patch("*/api/v1/insurance/clients/9/", () =>
      err(409, "version_conflict", "This record was changed by someone else. Reload and try again.")));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Edit client" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Kavita Sharma" });
    await userEvent.type(within(dialog).getByLabelText(/^Remarks/), "New note");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText(/changed by someone else/)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Save changes" })).toBeDisabled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Reload latest version" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("refuses to save an unchanged form without calling the server", async () => {
    const seen: Captured[] = [];
    server.use(...clientHandlers(), http.patch("*/api/v1/insurance/clients/9/", async (info) => { await capture(seen)(info); return HttpResponse.json(CLIENT); }));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Edit client" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Kavita Sharma" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("Nothing was changed.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
  });

  it("deactivates only after confirmation, and shows the server's refusal when policies are active", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    server.use(...clientHandlers(), http.post("*/api/v1/insurance/clients/9/active/", async (info) => {
      await record(info);
      return err(409, "invalid_state", "A client with active policies cannot be deactivated.");
    }));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Deactivate" }));
    const confirm = await screen.findByRole("dialog", { name: "Deactivate Kavita Sharma?" });
    expect(confirm).toHaveTextContent("1 active policy");
    expect(seen).toHaveLength(0);
    await userEvent.click(within(confirm).getByRole("button", { name: "Deactivate" }));
    expect(await within(confirm).findByText("A client with active policies cannot be deactivated.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 2, active: false });
    await userEvent.click(within(confirm).getByRole("button", { name: "Go back" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("reactivates an inactive client", async () => {
    const inactive = { ...CLIENT, is_active: false, active_policy_count: 0 };
    server.use(...clientHandlers());
    // Registered separately (later), so it takes precedence over the default detail handler.
    server.use(http.get("*/api/v1/insurance/clients/9/", () => HttpResponse.json(inactive)),
      http.post("*/api/v1/insurance/clients/9/active/", () => HttpResponse.json({ ...CLIENT, version: 3 })));
    renderApp("/insurance/clients/9");
    expect(await screen.findByText("Inactive")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add policy" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Reactivate" }));
    await userEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Reactivate" }));
    expect(await screen.findByText("Client reactivated.")).toBeInTheDocument();
  });

  it("links only a converted prospect, and unlinks after confirmation", async () => {
    const prospectQueries: URLSearchParams[] = [];
    const seen: Captured[] = [];
    const record = capture(seen);
    const linked = { ...CLIENT, version: 3, source_prospect: { id: 7, serial: "IP-000007", name: "Kavita Sharma", status: "CONVERTED" } };
    // the record is read again after each write, so the server's answer follows what was saved
    let saved: unknown = CLIENT;
    let rereads = 0;
    server.use(
      http.get("*/api/v1/insurance/clients/9/", () => { rereads += 1; return HttpResponse.json(saved as typeof CLIENT); }),
      ...clientHandlers(),
      http.get("*/api/v1/insurance/prospects/", ({ request }) => {
        prospectQueries.push(new URL(request.url).searchParams);
        return HttpResponse.json(page([{ id: 7, serial: "IP-000007", name: "Kavita Sharma", status: "CONVERTED" }]));
      }),
      http.post("*/api/v1/insurance/clients/9/link-prospect/", async (info) => { await record(info); saved = linked; return HttpResponse.json(linked); }),
      http.post("*/api/v1/insurance/clients/9/unlink-prospect/", async (info) => { await record(info); saved = { ...CLIENT, version: 4 }; return HttpResponse.json(saved as typeof CLIENT); }));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Link a converted prospect" }));
    const dialog = await screen.findByRole("dialog", { name: "Link a converted prospect" });
    await waitFor(() => expect(prospectQueries.at(-1)?.get("status")).toBe("CONVERTED"));
    expect(within(dialog).getByRole("button", { name: "Link prospect" })).toBeDisabled();
    await userEvent.click(within(dialog).getByRole("combobox", { name: /Converted prospect/ }));
    await userEvent.click(await screen.findByRole("option", { name: "IP-000007 · Kavita Sharma" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Link prospect" }));
    expect(await screen.findByText("Prospect linked.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 2, prospect: 7 });
    await waitFor(() => expect(rereads).toBeGreaterThan(1));  // the record was read again
    expect(screen.getByRole("link", { name: "IP-000007 · Kavita Sharma" })).toHaveAttribute("href", "/insurance/prospects/7");

    await userEvent.click(screen.getByRole("button", { name: "Unlink" }));
    const confirm = await screen.findByRole("dialog", { name: "Unlink the prospect?" });
    expect(confirm).toHaveTextContent("The prospect is not changed");
    await userEvent.click(within(confirm).getByRole("button", { name: "Unlink" }));
    expect(await screen.findByText("Prospect unlinked.")).toBeInTheDocument();
    expect(seen[1].body).toEqual({ version: 3 });
  });
});
