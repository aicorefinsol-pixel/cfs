import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";
import { renderApp } from "../../test/utils";
import { COMPANY, SUMMARY, baseHandlers, capture, err, page, policyWith, qualified, type Captured } from "./clientPolicy.fixtures";

describe("Policy renewal outcomes (moved to /insurance/renewals/outcomes on 3 Nov 2026)", () => {
  it("shows the outcome counts, the due-date buckets, lapsed and renewed figures from the server", async () => {
    server.use(...baseHandlers(), http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([]))));
    renderApp("/insurance/renewals/outcomes"); // 3 Nov 2026: moved from /insurance/renewals
    const outcomes = await screen.findByRole("region", { name: "Renewal outcomes" });
    for (const label of ["Pending: 22", "Declined: 2", "Renewed in November 2026: 7", "Lapsed: 5"]) {
      expect(await within(outcomes).findByRole("group", { name: label })).toBeInTheDocument();
    }
    const tiles = screen.getByRole("region", { name: "Renewals due" });
    expect(within(tiles).getByRole("group", { name: "Overdue: 2" })).toBeInTheDocument();
    for (const label of ["Due today: 1", "1–7 days: 3", "8–15 days: 0", "16–30 days: 4", "30+ days: 12"]) {
      expect(within(tiles).getByRole("group", { name: label })).toBeInTheDocument();
    }
    expect(screen.getByText(/as of 10 Nov 2026 \(IST\)/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View lapsed policies" })).toHaveAttribute("href", "/insurance/policies?status=LAPSED");
    for (const tab of ["Pending (22)", "Declined (2)", "Renewed (7)"]) expect(screen.getByRole("tab", { name: tab })).toBeInTheDocument();
  });

  it("lists pending renewals with client, number, company, type, expiry and status; filters by due bucket and month", async () => {
    const months: (string | null)[] = [];
    const lists: Captured[] = [];
    server.use(qualified(),
      http.get("*/api/v1/insurance/renewals/summary/", ({ request }) => {
        const month = new URL(request.url).searchParams.get("month");
        months.push(month);
        return HttpResponse.json({ ...SUMMARY, month: month ?? SUMMARY.month, renewed_count: month ? 2 : 7 });
      }),
      http.get("*/api/v1/insurance/policies/", async (info) => {
        await capture(lists)(info);
        return HttpResponse.json(page([policyWith({}, { expiry_date: "2026-11-05" })]));
      }));
    renderApp("/insurance/renewals/outcomes"); // 3 Nov 2026: moved from /insurance/renewals
    const table = await screen.findByRole("table", { name: "Renewals: Pending" });
    expect(await within(table).findByText(/Expired 5 days ago/)).toBeInTheDocument();
    const row = within(table).getAllByRole("row")[1];
    for (const text of ["Kavita Sharma", "SH/2026/0001", "Star Health", "Health", "Renewal pending", "Neha INS"]) {
      expect(row).toHaveTextContent(text);
    }
    expect(lists[0].url.searchParams.get("renewal")).toBe("pending");
    expect(lists[0].url.searchParams.has("bucket")).toBe(false);
    await userEvent.click(screen.getByRole("combobox", { name: /^Due/ }));
    await userEvent.click(await screen.findByRole("option", { name: "1–7 days (3)" }));
    await waitFor(() => expect(lists.at(-1)?.url.searchParams.get("bucket")).toBe("days_1_7"));
    expect(lists.at(-1)?.url.searchParams.get("renewal")).toBe("pending");
    fireEvent.change(screen.getByLabelText("Month"), { target: { value: "2026-12" } });
    expect(await screen.findByRole("group", { name: "Renewed in December 2026: 2" })).toBeInTheDocument();
    expect(months).toContain("2026-12");
    expect(months[0]).toBeNull(); // the server's current IST month by default
  });

  it("shows declined renewals with the reason and who recorded it, and renewed policies for the month", async () => {
    const lists: Captured[] = [];
    const declined = policyWith({ id: 41, renewal_status: "DECLINED",
      renewal_declined: { reason: "Premium too high", declined_at: "2026-11-09T06:30:00Z", declined_by_name: "Ravi Kumar" } });
    const renewed = policyWith({ id: 42 }, { id: 102, sequence: 2, start_date: "2026-11-15", expiry_date: "2027-11-14", renewed_from: 101, renewed_on: "2026-11-08" });
    server.use(...baseHandlers(), http.get("*/api/v1/insurance/policies/", async (info) => {
      await capture(lists)(info);
      const outcome = new URL(info.request.url).searchParams.get("renewal");
      return HttpResponse.json(page(outcome === "declined" ? [declined] : outcome === "renewed" ? [renewed] : []));
    }));
    renderApp("/insurance/renewals/outcomes"); // 3 Nov 2026: moved from /insurance/renewals
    expect(await screen.findByText("No pending renewals.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: /^Declined/ }));
    const declinedTable = await screen.findByRole("table", { name: "Renewals: Declined" });
    await within(declinedTable).findByText("Premium too high");
    const row = within(declinedTable).getAllByRole("row")[1];
    for (const text of ["Kavita Sharma", "Star Health", "Renewal declined", "Premium too high", "Ravi Kumar", "Active"]) {
      expect(row).toHaveTextContent(text);
    }
    expect(lists.at(-1)?.url.searchParams.get("renewal")).toBe("declined");
    await userEvent.click(screen.getByRole("tab", { name: /^Renewed/ }));
    const renewedTable = await screen.findByRole("table", { name: "Renewals: Renewed" });
    await within(renewedTable).findByText("08 Nov 2026");
    const renewedRow = within(renewedTable).getAllByRole("row")[1];
    for (const text of ["Renewed", "08 Nov 2026", "#2: 15 Nov 2026 to 14 Nov 2027", "Star Health"]) {
      expect(renewedRow).toHaveTextContent(text);
    }
    expect(lists.at(-1)?.url.searchParams.get("renewal")).toBe("renewed");
    expect(lists.at(-1)?.url.searchParams.get("month")).toBe("2026-11");
  });

  it("shows a server error", async () => {
    server.use(qualified(), http.get("*/api/v1/insurance/renewals/summary/", () => err(500, "server_error", "Renewal counts are unavailable.")),
      http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([]))));
    renderApp("/insurance/renewals/outcomes"); // 3 Nov 2026: moved from /insurance/renewals
    expect(await screen.findByText("Renewal counts are unavailable.")).toBeInTheDocument();
    expect(await screen.findByText("No pending renewals.")).toBeInTheDocument();
  });
});

describe("Insurers", () => {
  it("lists insurers with their portal link", async () => {
    server.use(...baseHandlers());
    renderApp("/insurance/insurers");
    const table = await screen.findByRole("table", { name: "Insurers" });
    expect(await within(table).findByText("Star Health")).toBeInTheDocument();
    expect(within(table).getByRole("link", { name: "Star partner" })).toHaveAttribute("href", "https://partners.example.com");
  });

  it("validates the portal URL, never asks for credentials, and shows a taken name", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    server.use(...baseHandlers(), http.post("*/api/v1/insurance/companies/", async (info) => {
      await record(info);
      return err(409, "insurer_name_in_use", "An insurer with this name already exists.", { name: ["An insurer with this name already exists."] });
    }));
    renderApp("/insurance/insurers");
    await userEvent.click(await screen.findByRole("button", { name: "New insurer" }));
    const dialog = await screen.findByRole("dialog", { name: "New insurer" });
    expect(within(dialog).queryByLabelText(/password|username/i)).toBeNull();
    expect(dialog).toHaveTextContent("Never enter login usernames or passwords");
    await userEvent.type(within(dialog).getByLabelText(/^Insurer name/), "star health");
    await userEvent.type(within(dialog).getByLabelText(/^Company URL/), "http://portal.example.com");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add insurer" }));
    expect(await within(dialog).findByText("Only https:// addresses are allowed.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
    const url = within(dialog).getByLabelText(/^Company URL/);
    await userEvent.clear(url);
    await userEvent.type(url, "https://portal.example.com");
    await userEvent.click(within(dialog).getByRole("button", { name: "Add insurer" }));
    expect(await within(dialog).findByText("An insurer with this name already exists.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ name: "star health", portal_name: "", portal_url: "https://portal.example.com" });
  });

  it("edits only the changed fields", async () => {
    const seen: Captured[] = [];
    server.use(...baseHandlers(), http.patch("*/api/v1/insurance/companies/3/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ ...COMPANY, portal_name: "iPartner" });
    }));
    renderApp("/insurance/insurers");
    await userEvent.click(await screen.findByRole("button", { name: "Edit Star Health" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Star Health" });
    const name = within(dialog).getByLabelText(/^Company name/);
    await userEvent.clear(name);
    await userEvent.type(name, "iPartner");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Saved Star Health.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ portal_name: "iPartner" });
  });

  it("deactivates only after confirmation", async () => {
    const seen: Captured[] = [];
    server.use(...baseHandlers(), http.patch("*/api/v1/insurance/companies/3/", async (info) => {
      await capture(seen)(info);
      return HttpResponse.json({ ...COMPANY, is_active: false });
    }));
    renderApp("/insurance/insurers");
    await userEvent.click(await screen.findByRole("button", { name: "Deactivate Star Health" }));
    const confirm = await screen.findByRole("dialog", { name: "Deactivate Star Health?" });
    expect(seen).toHaveLength(0);
    await userEvent.click(within(confirm).getByRole("button", { name: "Deactivate" }));
    expect(await screen.findByText("Star Health is now inactive.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ is_active: false });
  });
});
