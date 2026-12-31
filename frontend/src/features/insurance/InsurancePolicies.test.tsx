import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { InsurancePolicyDetail } from "./clientPolicyApi";
import { CLIENT, TERM1, baseHandlers, capture, err, page, policyWith, type Captured } from "./clientPolicy.fixtures";

const HISTORY = [
  { id: 1, event_type: "CREATED", changes: { values: {} }, actor_name: "Asha Verma", created_at: "2026-01-01T05:00:00Z" },
  { id: 2, event_type: "LAPSED", changes: { fields: { status: { old: "ACTIVE", new: "LAPSED" } } }, actor_name: "Ravi Kumar", created_at: "2026-02-01T05:00:00Z" },
];

function policyHandlers(policy: InsurancePolicyDetail, seen: Captured[] = []) {
  const record = capture(seen);
  return [
    ...baseHandlers(),
    http.get("*/api/v1/insurance/policies/", async (info) => { await record(info); return HttpResponse.json(page([policy])); }),
    http.get("*/api/v1/insurance/policies/40/", () => HttpResponse.json(policy)),
    http.get("*/api/v1/insurance/policies/40/history/", () => HttpResponse.json(HISTORY)),
    http.get("*/api/v1/insurance/clients/", () => HttpResponse.json(page([CLIENT]))),
  ];
}

const setDate = (input: HTMLElement, value: string) => fireEvent.change(input, { target: { value } });

async function choose(dialog: HTMLElement, label: RegExp, option: string) {
  await userEvent.click(within(dialog).getByRole("combobox", { name: label }));
  await userEvent.click(await screen.findByRole("option", { name: option }));
}

describe("Insurance policies: list", () => {
  it("lists policies and sends status and renewal-bucket filters (also from the address)", async () => {
    const seen: Captured[] = [];
    server.use(...policyHandlers(policyWith(), seen));
    renderApp("/insurance/policies?bucket=overdue");
    const table = await screen.findByRole("table", { name: "Insurance policies" });
    expect(await within(table).findByText("SH/2026/0001")).toBeInTheDocument();
    expect(within(table).getByText("₹24,000")).toBeInTheDocument();
    expect(within(table).getByText("31 Dec 2026")).toBeInTheDocument();
    expect(seen[0].url.searchParams.get("bucket")).toBe("overdue");
    await userEvent.click(screen.getByRole("combobox", { name: /^Status/ }));
    await userEvent.click(await screen.findByRole("option", { name: "Lapsed" }));
    await waitFor(() => expect(seen.at(-1)?.url.searchParams.get("status")).toBe("LAPSED"));
  });

  it("shows an empty state and a server error", async () => {
    server.use(...baseHandlers(), http.get("*/api/v1/insurance/policies/", () => HttpResponse.json(page([]))));
    const { unmount } = renderApp("/insurance/policies");
    expect(await screen.findByText(/No policies yet/)).toBeInTheDocument();
    unmount();
    server.use(http.get("*/api/v1/insurance/policies/", () => err(503, "unavailable", "Policies are unavailable right now.")));
    renderApp("/insurance/policies");
    expect(await screen.findByText("Policies are unavailable right now.")).toBeInTheDocument();
  });
});

describe("Insurance policies: create", () => {
  it("validates the term before calling the server", async () => {
    const seen: Captured[] = [];
    server.use(...policyHandlers(policyWith()), http.post("*/api/v1/insurance/policies/", async (info) => { await capture(seen)(info); return HttpResponse.json(policyWith(), { status: 201 }); }));
    renderApp("/insurance/policies");
    await userEvent.click(await screen.findByRole("button", { name: "New policy" }));
    const dialog = await screen.findByRole("dialog", { name: "New policy" });
    await userEvent.type(within(dialog).getByLabelText(/^Policy number/), "AB#12");
    await userEvent.type(within(dialog).getByLabelText(/^Annual total premium/), "25k");
    await userEvent.type(within(dialog).getByLabelText(/^Company URL/), "http://insecure.example.com");
    setDate(within(dialog).getByLabelText(/^Start date/), "2026-06-01");
    setDate(within(dialog).getByLabelText(/^Expiry date/), "2026-05-31");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create policy" }));
    expect(await within(dialog).findByText("Choose the client.")).toBeInTheDocument();
    expect(within(dialog).getByText("Choose the insurance company.")).toBeInTheDocument();
    expect(within(dialog).getByText("Choose the insurance type.")).toBeInTheDocument();
    expect(within(dialog).getByText(/Use letters, digits, spaces/)).toBeInTheDocument();
    expect(within(dialog).getByText(/Enter an amount in rupees/)).toBeInTheDocument();
    expect(within(dialog).getByText("Choose how often the premium is paid.")).toBeInTheDocument();
    expect(within(dialog).getByText("The expiry date cannot be before the start date.")).toBeInTheDocument();
    expect(within(dialog).getByText("Only https:// addresses are allowed.")).toBeInTheDocument();
    expect(seen).toHaveLength(0);
  });

  it("creates a policy for a client and shows a taken number next to the field", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    server.use(...policyHandlers(policyWith()),
      http.get("*/api/v1/insurance/clients/9/", () => HttpResponse.json(CLIENT)),
      http.get("*/api/v1/insurance/clients/9/history/", () => HttpResponse.json([])),
      http.post("*/api/v1/insurance/policies/", async (info) => {
        await record(info);
        if (seen.length === 1) {
          return err(409, "policy_number_in_use", "This policy number is already used by another policy.",
            { policy_number: ["This policy number is already used by another policy (#12)."], conflicting_policy: ["12"] });
        }
        return HttpResponse.json(policyWith(), { status: 201 });
      }));
    renderApp("/insurance/clients/9");
    await userEvent.click(await screen.findByRole("button", { name: "Add policy" }));
    const dialog = await screen.findByRole("dialog", { name: "New policy for Kavita Sharma" });
    expect(within(dialog).queryByLabelText(/^Find client/)).toBeNull();
    await choose(dialog, /^Insurance company/, "Star Health");
    await choose(dialog, /^Insurance type/, "Health");
    await userEvent.type(within(dialog).getByLabelText(/^Policy number/), "sh/2026/0001");
    await userEvent.type(within(dialog).getByLabelText(/^Annual total premium/), "24,000");
    await choose(dialog, /^Premium frequency/, "Monthly");
    await userEvent.type(within(dialog).getByLabelText(/^Sum insured/), "5,00,000");
    setDate(within(dialog).getByLabelText(/^Start date/), "2026-01-01");
    setDate(within(dialog).getByLabelText(/^Expiry date/), "2026-12-31");
    expect(dialog).toHaveTextContent("cannot be changed after the policy is saved");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create policy" }));
    expect(await within(dialog).findByText("This policy number is already used by another policy (#12).")).toBeInTheDocument();
    // A non-manager never sends responsible_employee: the server assigns the caller.
    expect(seen[0].body).toEqual({
      client: 9, company: 3, insurance_type: 12, insurance_type_details: "", policy_number: "sh/2026/0001", premium_amount: "24,000",
      premium_frequency: "MONTHLY", sum_insured: "5,00,000", start_date: "2026-01-01", expiry_date: "2026-12-31",
      renewal_date: null, // CFS ONE: the optional Renewal Date is sent (blank = null, the expiry date is used)
      portal_name: "", portal_url: "",
    });
    const number = within(dialog).getByLabelText(/^Policy number/);
    await userEvent.clear(number);
    await userEvent.type(number, "SH/2026/0002");
    await userEvent.click(within(dialog).getByRole("button", { name: "Create policy" }));
    expect(await screen.findByRole("heading", { name: "Policy SH/2026/0001" })).toBeInTheDocument();
  });
});

describe("Insurance policy: detail, renewal, lifecycle, edit", () => {
  it("shows the current term, every term and the history", async () => {
    const renewed = policyWith({ terms: [TERM1, { ...TERM1, id: 102, sequence: 2, policy_number: "SH/2027/0001", start_date: "2027-01-01", expiry_date: "2027-12-31", renewed_from: 101, renewed_on: "2026-11-10", premium_amount: "26500.00" }] },
      { id: 102, sequence: 2, policy_number: "SH/2027/0001", start_date: "2027-01-01", expiry_date: "2027-12-31", premium_amount: "26500.00" });
    server.use(...policyHandlers(renewed));
    renderApp("/insurance/policies/40");
    expect(await screen.findByRole("heading", { name: "Policy SH/2027/0001" })).toBeInTheDocument();
    expect(screen.getByText("₹26,500 (Annual)")).toBeInTheDocument();
    const terms = screen.getByRole("table", { name: "Policy terms" });
    const rows = within(terms).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("2 (current)");
    expect(rows[2]).toHaveTextContent("SH/2026/0001");
    const history = await screen.findByRole("list", { name: "Policy history" });
    expect(within(history).getByText("Status: Active → Lapsed")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Star partner" })).toHaveAttribute("href", "https://partners.example.com");
  });

  it("renews with a blank number (kept), rejects backdated dates, and allows the same period", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);

    const after = policyWith(
      { version: 4 },
      {
        id: 102,
        sequence: 2,
        start_date: "2026-01-01",
        expiry_date: "2026-12-31",
      },
    );

    server.use(
      ...policyHandlers(policyWith()),
      http.post(
        "*/api/v1/insurance/policies/40/renew/",
        async (info) => {
          await record(info);
          return HttpResponse.json(after);
        },
      ),
    );

    renderApp("/insurance/policies/40");
    await userEvent.click(await screen.findByRole("button", { name: "Renew" }));

    const dialog = await screen.findByRole("dialog", {
      name: "Renew policy SH/2026/0001",
    });

    expect(dialog).toHaveTextContent(
      "Renewing adds term #2. Term #1 (01 Jan 2026 to 31 Dec 2026) is kept unchanged.",
    );

    setDate(within(dialog).getByLabelText(/^Start date/), "2025-12-31");
    await userEvent.type(
      within(dialog).getByLabelText(/^Annual total premium/),
      "26,500",
    );

    await userEvent.click(
      within(dialog).getByRole("button", { name: "Renew policy" }),
    );

    expect(
      await within(dialog).findByText(
        /must not start before the current term's start date \(01 Jan 2026\)/,
      ),
    ).toBeInTheDocument();
    expect(seen).toHaveLength(0);

    setDate(within(dialog).getByLabelText(/^Start date/), "2026-01-01");
    setDate(within(dialog).getByLabelText(/^Expiry date/), "2026-12-31");

    await userEvent.click(
      within(dialog).getByRole("button", { name: "Renew policy" }),
    );

    expect(await screen.findByText("Renewed: term #2 added.")).toBeInTheDocument();

    expect(seen[0].body).toEqual({
      version: 3,
      premium_amount: "26,500",
      premium_frequency: "ANNUAL",
      sum_insured: "5,00,000",
      start_date: "2026-01-01",
      expiry_date: "2026-12-31",
    });
  });

  it("shows a policy-number conflict from the server on renewal", async () => {
    server.use(...policyHandlers(policyWith()), http.post("*/api/v1/insurance/policies/40/renew/", () =>
      err(409, "policy_number_in_use", "This policy number is already used by another policy.",
        { policy_number: ["This policy number is already used by another policy (#12)."], conflicting_policy: ["12"] })));
    renderApp("/insurance/policies/40");
    await userEvent.click(await screen.findByRole("button", { name: "Renew" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText(/^New policy number/), "OTHER-1");
    await userEvent.type(within(dialog).getByLabelText(/^Annual total premium/), "26500");
    await userEvent.click(within(dialog).getByRole("button", { name: "Renew policy" }));
    expect(await within(dialog).findByText("This policy number is already used by another policy (#12).")).toBeInTheDocument();
  });

  it("offers Cancel (not Lapse) before expiry, and cancels only after confirmation", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    server.use(...policyHandlers(policyWith()), http.post("*/api/v1/insurance/policies/40/cancel/", async (info) => {
      await record(info);
      return HttpResponse.json(policyWith({ status: "CANCELLED", status_label: "Cancelled", version: 4 }));
    }));
    renderApp("/insurance/policies/40");
    expect(await screen.findByText("Expires in 51 days")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark lapsed" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Cancel policy" }));
    const confirm = await screen.findByRole("dialog", { name: "Cancel this policy?" });
    expect(confirm).toHaveTextContent("Cancellation is final");
    expect(seen).toHaveLength(0);
    await userEvent.click(within(confirm).getByRole("button", { name: "Cancel policy" }));
    expect(await screen.findByText("Policy cancelled.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 3 });
    expect(screen.getByText(/cannot be renewed or reinstated/)).toBeInTheDocument();
    for (const name of ["Renew", "Mark lapsed", "Cancel policy", "Reinstate"]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
  });

  it("offers Mark lapsed (not Cancel) after expiry; a lapsed policy can only be reinstated", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    const expired = policyWith({}, { start_date: "2025-11-01", expiry_date: "2026-10-31" });
    server.use(...policyHandlers(expired),
      http.post("*/api/v1/insurance/policies/40/lapse/", async (info) => { await record(info); return HttpResponse.json({ ...expired, status: "LAPSED", status_label: "Lapsed", version: 4 }); }),
      http.post("*/api/v1/insurance/policies/40/reinstate/", async (info) => { await record(info); return HttpResponse.json({ ...expired, version: 5 }); }));
    renderApp("/insurance/policies/40");
    expect(await screen.findByText("Expired 10 days ago")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel policy" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Mark lapsed" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Mark this policy lapsed?" })).getByRole("button", { name: "Mark lapsed" }));
    expect(await screen.findByText("Policy marked lapsed.")).toBeInTheDocument();
    expect(screen.getByText("This policy has lapsed. Reinstate it before renewing.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Renew" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Reinstate" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Reinstate this policy?" })).getByRole("button", { name: "Reinstate" }));
    expect(await screen.findByText("Policy reinstated.")).toBeInTheDocument();
    expect(seen.map((s) => [s.url.pathname, s.body])).toEqual([
      ["/api/v1/insurance/policies/40/lapse/", { version: 3 }],
      ["/api/v1/insurance/policies/40/reinstate/", { version: 4 }],
    ]);
  });

  it("keeps the confirm dialog open with the server's refusal or a version conflict", async () => {
    server.use(...policyHandlers(policyWith()), http.post("*/api/v1/insurance/policies/40/cancel/", () =>
      err(409, "invalid_state", "Only an active policy that has not expired can be cancelled.")));
    const { unmount } = renderApp("/insurance/policies/40");
    await userEvent.click(await screen.findByRole("button", { name: "Cancel policy" }));
    let confirm = await screen.findByRole("dialog");
    await userEvent.click(within(confirm).getByRole("button", { name: "Cancel policy" }));
    expect(await within(confirm).findByText("Only an active policy that has not expired can be cancelled.")).toBeInTheDocument();
    unmount();
    server.use(http.post("*/api/v1/insurance/policies/40/cancel/", () => err(409, "version_conflict", "Changed by someone else.")));
    renderApp("/insurance/policies/40");
    await userEvent.click(await screen.findByRole("button", { name: "Cancel policy" }));
    confirm = await screen.findByRole("dialog");
    await userEvent.click(within(confirm).getByRole("button", { name: "Cancel policy" }));
    await userEvent.click(await within(confirm).findByRole("button", { name: "Reload latest version" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("edits only the responsible employee and portal details (D-C)", async () => {
    const seen: Captured[] = [];
    const record = capture(seen);
    server.use(...policyHandlers(policyWith()), http.patch("*/api/v1/insurance/policies/40/", async (info) => {
      await record(info);
      return HttpResponse.json(policyWith({ portal_name: "Agent login", portal_url: "https://agents.example.com", version: 4 }));
    }));
    renderApp("/insurance/policies/40");
    await userEvent.click(await screen.findByRole("button", { name: "Edit details" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit policy details" });
    expect(within(dialog).queryByLabelText(/Policy number|Insurer|Client|premium/i)).toBeNull();
    await userEvent.type(within(dialog).getByLabelText(/^Company name/), "Agent login");
    await userEvent.type(within(dialog).getByLabelText(/^Company URL/), "https://user:pw@agents.example.com");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await within(dialog).findByText("Do not put a username or password in the address.")).toBeInTheDocument();
    const url = within(dialog).getByLabelText(/^Company URL/);
    await userEvent.clear(url);
    await userEvent.type(url, "https://agents.example.com");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Policy details saved.")).toBeInTheDocument();
    expect(seen[0].body).toEqual({ version: 3, portal_name: "Agent login", portal_url: "https://agents.example.com" });
  });
});
