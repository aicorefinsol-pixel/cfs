import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { makeMe, server } from "../../test/server";
import { renderApp } from "../../test/utils";
import { makeActivity, makeTask } from "../tasks/testData";
import { CLIENT, COMPANY, baseHandlers, capture, page, policyWith, type Captured } from "./clientPolicy.fixtures";

const INS = { id: 2, code: "INS", name: "Insurance" };
const OPS = { id: 4, code: "OPS", name: "Operations" };
// The Insurance role's grants, as the server reports them: D1-A (accounts 0023) and correction 1
// (accounts 0024: create and assign tasks).
const INSURANCE_ONLY = [
  "insurance.access_prospects", "recurring.view_own_responsibilities", "tasks.view_own_tasks",
  "tasks.create_task", "tasks.assign",
];

function insuranceUser(permissions: string[], roles: string[] = ["Insurance"]) {
  return http.get("*/api/v1/auth/me/", () => HttpResponse.json(makeMe("Insurance", {
    roles: roles as never, permissions, insurance_access: true,
  })));
}

// 4 Nov 2026 (approved plan Parts A-C): Insurance staff use the COMMON Tasks and Responsibilities
// pages; the duplicate "Insurance Tasks" / "Insurance Responsibilities" tabs were removed.
describe("Insurance employee on the common Tasks page", () => {
  it("shows scheduled responsibility tasks and interdepartmental tasks, and the New task button", async () => {
    const seen: Captured[] = [];
    server.use(insuranceUser(INSURANCE_ONLY),
      http.get("*/api/v1/tasks/daily-activities/", () => HttpResponse.json({
        date: "2026-10-05", server_time: "2026-10-05T05:30:00Z",
        activities: [makeActivity({ task_id: 31, responsibility: { id: 4, code: "RENEWAL_TRACKER", name: "Renewal tracker" } })],
      })),
      http.get("*/api/v1/tasks/", async (info) => {
        await capture(seen)(info);
        return HttpResponse.json(page([makeTask({ id: 7, title: "Collect KYC for renewal", department: OPS })]));
      }));
    renderApp("/tasks");
    expect(await screen.findByRole("heading", { name: "Tasks", level: 1 })).toBeInTheDocument();
    const daily = await screen.findByRole("table", { name: "Daily / scheduled responsibilities" });
    expect(await within(daily).findByText("Renewal tracker")).toBeInTheDocument();
    const assigned = screen.getByRole("table", { name: "Assigned tasks" });
    expect(await within(assigned).findByText("Collect KYC for renewal")).toBeInTheDocument();
    await waitFor(() => expect(seen.length).toBeGreaterThan(0));
    const query = seen.at(-1)!.url.searchParams;
    expect(query.get("view")).toBe("received");
    expect(query.get("source")).toBe("manual");
    expect(query.get("department")).toBeNull(); // no department filter: other departments' tasks show
    expect(screen.getByRole("button", { name: "New task" })).toBeInTheDocument(); // correction 1
  });

  it("lists Tasks and Responsibilities once each in the menu, and no Insurance duplicates", async () => {
    server.use(insuranceUser(INSURANCE_ONLY),
      http.get("*/api/v1/insurance/clients/", () => HttpResponse.json(page([]))));
    renderApp("/insurance/clients");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const labels = within(nav).getAllByRole("link").map((link) => link.textContent);
    expect(labels.filter((l) => l === "Tasks")).toHaveLength(1);
    expect(labels.filter((l) => l === "Responsibilities")).toHaveLength(1);
    expect(labels).not.toContain("Insurance Tasks");
    expect(labels).not.toContain("Insurance Responsibilities");
    expect(within(nav).getByRole("link", { name: "Tasks" })).toHaveAttribute("href", "/tasks");
    expect(within(nav).getByRole("link", { name: "Responsibilities" })).toHaveAttribute("href", "/responsibilities");
  });

  it("no longer serves the removed Insurance Tasks and Insurance Responsibilities addresses", async () => {
    server.use(insuranceUser(INSURANCE_ONLY));
    for (const path of ["/insurance/tasks", "/insurance/responsibilities"]) {
      const view = renderApp(path);
      expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
      view.unmount();
    }
  });
});

describe("Insurance employee on the common Responsibilities page", () => {
  it("shows only their own responsibilities, read only", async () => {
    const own = { id: 4, code: "RENEWAL_TRACKER", name: "Renewal tracker", description: "", priority: "MEDIUM", is_active: true,
      department: INS, category: { id: 3, code: "OPERATIONS", name: "Operations" }, my_effective_from: "2026-11-01" };
    server.use(insuranceUser(INSURANCE_ONLY),
      http.get("*/api/v1/responsibilities/", () => HttpResponse.json([own])));
    renderApp("/responsibilities");
    expect(await screen.findByRole("heading", { name: "Responsibilities", level: 1 })).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Responsibilities" });
    expect(await within(table).findByText("Renewal tracker")).toBeInTheDocument();
    expect(within(table).getByText("Mine since")).toBeInTheDocument();
    for (const name of ["Add responsibility", "Edit", "Change owner", "Add schedule", "Deactivate", "History"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
  });
});

describe("Company name and responsible employee on policies", () => {
  it("labels the company field and links to Insurers when none is active", async () => {
    server.use(...baseHandlers());
    server.use(http.get("*/api/v1/insurance/companies/", () => HttpResponse.json([])),
      http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([]))),
      http.get("*/api/v1/insurance/clients/", () => HttpResponse.json(page([CLIENT]))));
    renderApp("/insurance/policies");
    await userEvent.click(await screen.findByRole("button", { name: "New policy" }));
    const dialog = await screen.findByRole("dialog", { name: "New policy" });
    expect(within(dialog).getByRole("combobox", { name: /^Insurance company \(insurer\)/ })).toBeInTheDocument();
    expect(await within(dialog).findByRole("link", { name: "Add one under Insurers" })).toHaveAttribute("href", "/insurance/insurers");
  });

  it("shows a renewed policy as Renewed, and each policy's own company", async () => {
    const renewed = policyWith({ renewal_status: "RENEWED" });
    const other = policyWith({ id: 41, renewal_status: "PENDING", company: { ...COMPANY, id: 9, name: "HDFC Life" } });
    server.use(...baseHandlers());
    server.use(http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([renewed, other]))));
    renderApp("/insurance/policies");
    const table = await screen.findByRole("table", { name: "Insurance policies" });
    await within(table).findByText("HDFC Life");
    const rows = within(table).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Star Health");
    expect(rows[1]).toHaveTextContent("Renewed");
    expect(rows[2]).toHaveTextContent("HDFC Life");
    expect(rows[2]).toHaveTextContent("Renewal pending");
  });
});

// 4 Nov 2026 (D3a-A, D3b-A): label-only rename; the fields (portal_name, portal_url) and data stay.
describe("Insurer Company name and Company URL labels", () => {
  it("uses Company name / Company URL on the insurer list and form, and never says Portal", async () => {
    server.use(...baseHandlers());
    renderApp("/insurance/insurers");
    const table = await screen.findByRole("table", { name: "Insurers" });
    expect(within(table).getByRole("columnheader", { name: "Company URL" })).toBeInTheDocument();
    expect(await within(table).findByRole("link", { name: "Star partner" })).toHaveAttribute("href", "https://partners.example.com");
    await userEvent.click(screen.getByRole("button", { name: "Edit Star Health" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Star Health" });
    expect(within(dialog).getByLabelText(/^Insurer name/)).toHaveValue("Star Health");
    expect(within(dialog).getByLabelText(/^Company name/)).toHaveValue("Star partner");
    expect(within(dialog).getByLabelText(/^Company URL/)).toHaveValue("https://partners.example.com");
    expect(document.body.textContent ?? "").not.toMatch(/portal/i);
  });
});
