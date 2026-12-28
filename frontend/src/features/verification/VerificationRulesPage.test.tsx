/** P2 (27 Oct 2026): Admin -> Verification rules. Reads the persisted rules, changes them only
 * with a reason, shows the server's refusals (lockout guard, eligibility) and keeps non-Admins
 * out. The server enforces everything. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { VerificationRule } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

const rule = (category: string, label: string, dept: string, extra: Partial<VerificationRule> = {}): VerificationRule => ({
  category, label, protected_departments: [{ code: dept, name: dept === "OPS" ? "Operations" : dept }], mode: "DEPARTMENT",
  version: 1, updated_by: null, updated_at: null, last_reason: "", current_verifiers: [{ employee: 5, name: "Alice Ops", department: dept }],
  assignments: [], role_note: "", ...extra });
const RULES = [rule("SIP", "SIP transactions", "OPS"), rule("INSURANCE", "Insurance policies and premium", "INS", { current_verifiers: [] })];

function serve(overrides: Parameters<typeof server.use> = []) {
  const posts: { url: string; body: unknown }[] = [];
  server.use(
    signedInAs("Admin"),
    http.get("*/api/v1/verification-rules/", () => HttpResponse.json(RULES)),
    http.get("*/api/v1/verification-rules/history/", () => HttpResponse.json([])),
    http.get("*/api/v1/verification-rules/SIP/candidates/", () => HttpResponse.json([{ employee: 7, name: "Bob Ops", department: "OPS" }])),
    http.post("*/api/v1/verification-rules/SIP/assignments/", async ({ request }) => {
      posts.push({ url: "assign", body: await request.json() });
      return HttpResponse.json(RULES[0], { status: 201 });
    }),
    http.patch("*/api/v1/verification-rules/SIP/", async ({ request }) => {
      posts.push({ url: "mode", body: await request.json() });
      return HttpResponse.json({ code: "would_leave_no_verifier", message: "Assign at least one eligible verifier before limiting this category to assigned members.", fields: {} }, { status: 409 });
    }),
    ...overrides,
  );
  return posts;
}

describe("Verification rules (Admin, P2)", () => {
  it("is in the Admin menu and lists every rule with its department and verifiers", async () => {
    serve();
    renderApp("/admin/verification-rules");
    // 25 Dec 2026: in the Admin Panel it is a Settings tab
    const nav = await screen.findByRole("navigation", { name: "Settings tabs" });
    expect(within(nav).getByRole("link", { name: "Verification rules" })).toBeInTheDocument();
    const table = await screen.findByRole("table", { name: "Verification rules" });
    const ins = (await within(table).findByText("Insurance policies and premium")).closest("tr") as HTMLElement;
    expect(within(ins).getByText("None")).toBeInTheDocument();
    expect(within(table).getByText("1: Alice Ops")).toBeInTheDocument();
  });

  it("needs a reason, assigns a verifier and shows the lockout refusal", async () => {
    const posts = serve();
    renderApp("/admin/verification-rules");
    const table = await screen.findByRole("table", { name: "Verification rules" });
    const sip = (await within(table).findByText("SIP transactions")).closest("tr") as HTMLElement;
    await userEvent.click(within(sip).getByRole("button", { name: "Manage" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("combobox", { name: /Add a verifier/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Bob Ops (OPS)" }));
    expect(dialog.getByRole("button", { name: "Assign" })).toBeDisabled(); // no reason yet
    await userEvent.type(dialog.getByLabelText(/Reason for the change/), "Second verifier");
    await userEvent.click(dialog.getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(posts).toEqual([{ url: "assign", body: { employee: 7, reason: "Second verifier" } }]));

    await userEvent.type(dialog.getByLabelText(/Reason for the change/), "Only named people");
    await userEvent.click(dialog.getByLabelText("Only the assigned members"));
    await userEvent.click(dialog.getByRole("button", { name: "Save rule" }));
    expect(await dialog.findByText(/Assign at least one eligible verifier/)).toBeInTheDocument();
    expect(posts[1]).toEqual({ url: "mode", body: { mode: "ASSIGNED", version: 1, reason: "Only named people" } });
  });

  it("keeps everyone else out", async () => {
    server.use(signedInAs("HR"));
    renderApp("/admin/verification-rules");
    expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
  });
});
