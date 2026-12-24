import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { LeadDetail, LeadRow, MyLead } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const ROW: LeadRow = { insurance_type: null, insurance_type_details: "",
  id: 7, ref: "L-000007", name: "Asha Verma", phone: "+91 98765 43210", email: "", city: "Jaipur", product_interest: "",
  stage: "UNASSIGNED", assigned_rm: null, assigned_rm_name: null, rm_inactive_reason: null, version: 1,
  created_at: "2026-10-13T05:00:00Z", source: { code: "META_ADS", label: "Meta Ads", detail: "" },
};
const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const DETAIL: LeadDetail = { ...ROW, marketing_remarks: "", assigned_at: null, events: [], assignments: [], call_history: [], next_followup_at: null };

describe("Leads (Marketing / Admin)", () => {
  it("lists leads from the real endpoint and shows the Source column to a source holder", async () => {
    server.use(signedInAs("Digital Marketing Executive"), http.get("*/api/v1/leads/", () => HttpResponse.json(page([ROW]))));
    renderApp("/leads");
    const table = await screen.findByRole("table", { name: "Leads" });
    expect(await within(table).findByText("L-000007")).toBeInTheDocument();
    expect(within(table).getByText("Meta Ads")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "New lead" })).toBeInTheDocument();
  });

  it("lets Admin filter the view-only Lead Management list by Relationship Manager", async () => {
    const assignedRmQueries: (string | null)[] = [];
    server.use(
      signedInAs("Admin"),
      http.get("*/api/v1/leads/", ({ request }) => {
        const assignedRm = new URL(request.url).searchParams.get("assigned_rm");
        assignedRmQueries.push(assignedRm);
        return HttpResponse.json(page(assignedRm === "5" ? [ROW] : []));
      }),
      http.get("*/api/v1/leads/assignable-rms/", () =>
        HttpResponse.json([{ id: 5, full_name: "Ravi RM" }]),
      ),
      http.get("*/api/v1/leads/closure-requests/", () => HttpResponse.json(page([]))),
    );

    renderApp("/leads");
    const filter = await screen.findByRole("combobox", { name: "Relationship Manager" });
    await userEvent.click(filter);
    await userEvent.click(await screen.findByRole("option", { name: "Ravi RM" }));

    await waitFor(() => expect(assignedRmQueries).toContain("5"));
    expect(await screen.findByRole("table", { name: "Leads" })).toHaveTextContent("L-000007");
  });

  it("shows a duplicate warning from the server and allows an override with a reason", async () => {
    const bodies: Record<string, unknown>[] = [];
    server.use(
      signedInAs("Digital Marketing Executive"),
      http.get("*/api/v1/leads/", () => HttpResponse.json(page([]))),
      http.get("*/api/v1/leads/7/", () => HttpResponse.json(DETAIL)),
      http.post("*/api/v1/leads/", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        if (!body.override_reason) {
          return HttpResponse.json({ code: "duplicate_phone_found", message: "A lead with this phone number already exists.",
            fields: { duplicates: [{ id: 3, ref: "L-000003", name: "Old Asha", stage: "ASSIGNED", assigned_rm: "Ravi RM" }] } }, { status: 409 });
        }
        return HttpResponse.json(DETAIL, { status: 201 });
      }),
    );
    renderApp("/leads");
    await userEvent.click(await screen.findByRole("button", { name: "New lead" }));
    await userEvent.type(screen.getByLabelText(/^Name/), "Asha Verma");
    await userEvent.type(screen.getByLabelText(/^Phone/), "9876543210");
    const createLeadDialog = screen.getByRole("dialog");
    await userEvent.click(within(createLeadDialog).getByRole("combobox", { name: /^Source/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Meta Ads" }));
    await userEvent.click(screen.getByRole("button", { name: "Create lead" }));
    expect(await screen.findByText(/L-000003, Old Asha/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/Reason to continue/), "Different family member");
    await userEvent.click(screen.getByRole("button", { name: "Create lead" }));
    expect(await screen.findByRole("heading", { name: /L-000007/ })).toBeInTheDocument();
    expect(bodies[1].override_reason).toBe("Different family member");
    expect(bodies[0].source).toBe("META_ADS");
  });

  it("assigns an unassigned lead using the server's RM list and current version", async () => {
    let sent: Record<string, unknown> | null = null;
    let currentDetail: LeadDetail = DETAIL;
    server.use(
      signedInAs("Digital Marketing Executive"),
      http.get("*/api/v1/leads/7/", () => HttpResponse.json(currentDetail)),
      http.get("*/api/v1/leads/assignable-rms/", () => HttpResponse.json([{ id: 5, full_name: "Ravi RM" }])),
      http.post("*/api/v1/leads/7/assign/", async ({ request }) => {
        sent = (await request.json()) as Record<string, unknown>;
        currentDetail = {
          ...currentDetail,
          stage: "ASSIGNED",
          assigned_rm: 5,
          assigned_rm_name: "Ravi RM",
          version: 2,
        };
        return HttpResponse.json(currentDetail);
      }),
    );
    renderApp("/leads/7");
    await userEvent.click(await screen.findByRole("button", { name: "Assign" }));
    const assignDialog = screen.getByRole("dialog");
    await userEvent.click(within(assignDialog).getByRole("combobox", { name: "Relationship Manager" }));
    await userEvent.click(await screen.findByRole("option", { name: "Ravi RM" }));
    await userEvent.click(within(assignDialog).getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(sent).toEqual({ rm: 5, version: 1, reason: "" }));
    expect(await screen.findByText("Stage: Assigned")).toBeInTheDocument();
  });

  it("hides the source from an Admin-less, source-less detail and never offers source editing", async () => {
    const { source: _omit, ...noSource } = DETAIL;
    void _omit;
    server.use(signedInAs("Admin"), http.get("*/api/v1/leads/7/", () => HttpResponse.json(noSource)));
    renderApp("/leads/7");
    expect(await screen.findByRole("heading", { name: /L-000007/ })).toBeInTheDocument();
    expect(screen.queryByText("Original source")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Assign" })).not.toBeInTheDocument(); // Admin has view only
    expect(screen.getByText(/No calls recorded yet/)).toBeInTheDocument();
  });
});

describe("My leads (Relationship Manager)", () => {
  const MINE: MyLead = { insurance_type: null, insurance_type_details: "", id: 7, ref: "L-000007", name: "Asha Verma", phone: "9876543210", email: "", city: "Jaipur",
    product_interest: "", stage: "ASSIGNED", assigned_at: "2026-10-13T05:00:00Z", call_history: [], next_followup_at: null };
  it("lists only what /my-leads/ returns and cannot reach the marketing screens", async () => {
    server.use(signedInAs("Relationship Manager"), http.get("*/api/v1/my-leads/", () => HttpResponse.json(page([MINE]))),
      http.get("*/api/v1/my-leads/follow-ups/", () => HttpResponse.json({ as_of: "2026-10-15T05:00:00Z", counts: { overdue: 0, today: 0, upcoming: 0 }, overdue: [], today: [], upcoming: [] })));
    renderApp("/my-leads");
    const table = await screen.findByRole("table", { name: "My leads" });
    expect(await within(table).findByText("L-000007")).toBeInTheDocument();
    expect(screen.queryByText("Source")).not.toBeInTheDocument();
  });
  it("is forbidden from /leads", async () => {
    server.use(signedInAs("Relationship Manager"));
    renderApp("/leads");
    expect(await screen.findByText(/don't have access/i)).toBeInTheDocument();
  });
});

