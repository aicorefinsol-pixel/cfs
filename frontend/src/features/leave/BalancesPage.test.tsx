import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { PERM } from "../../api/types";
import { server, signedInAs, signedInWithPerms } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { LeaveType } from "./api";
import type { MyEntitlement } from "./entitlementApi";
import type { Balance, LedgerEntry, LedgerEntryDetail, MyLedgerEntry } from "./ledgerApi";

const TYPES: LeaveType[] = [
  { id: 1, code: "CL", name: "Casual Leave", generates_balance: true, is_active: true, sort_order: 1 },
  { id: 4, code: "LWP", name: "Leave Without Pay", generates_balance: false, is_active: true, sort_order: 4 },
];

const BALANCE: Balance = {
  employee: 7, employee_name: "Asha Rao", employee_code: "E-7", leave_type: "CL", leave_type_name: "Casual Leave",
  year_start: "2027-04-01", year_end: "2028-03-31", credited: "12.00", reserved: "2.00", consumed: "3.00", expired: "0.00", available: "7.00",
};

const entry = (o: Partial<LedgerEntry>): LedgerEntry => ({
  id: 1, employee: 7, employee_name: "Asha Rao", employee_code: "E-7", leave_type: 1, leave_type_code: "CL",
  year_start: "2027-04-01", year_end: "2028-03-31", entry_type: "CREDIT", label: "Credit", days: "12.00", effective_date: "2027-04-01",
  entitlement: 5, reference_entry: null, source_type: "ENTITLEMENT", source_id: 5, idempotency_key: "entitlement:5:credit",
  policy_version: 2, policy_version_number: 2, policy_digest: "d".repeat(64), reason: "", evidence: "", created_by: 3, created_by_name: "Adi Admin",
  verified_by: null, verified_by_name: null, created_at: "2027-03-01T10:00:00+05:30", entry_digest: "e".repeat(64), ...o,
});
const ENTRIES: LedgerEntry[] = [
  entry({ id: 3, entry_type: "CONSUME", label: "Leave taken", days: "3.00", reference_entry: 2, source_type: "LEAVE_REQUEST", source_id: 40, idempotency_key: "leave_request:40:consume" }),
  entry({ id: 2, entry_type: "RESERVE", label: "Reserved", days: "5.00", source_type: "LEAVE_REQUEST", source_id: 40, idempotency_key: "leave_request:40:reserve" }),
  entry({ id: 1 }),
];
const DETAIL: LedgerEntryDetail = {
  ...ENTRIES[2], reason: "", evidence: "",
  audit: [{ id: 9, action: "leave.ledger_credit", actor: "Adi Admin", occurred_at: "2027-03-01T10:00:00+05:30", old_value: null, new_value: {} }],
};

function serve(opts: { balances?: Balance[]; mine?: MyEntitlement; myLedger?: MyLedgerEntry[] } = {}) {
  const queries: string[] = [];
  server.use(
    http.get("*/api/v1/leave/types/", () => HttpResponse.json(TYPES)),
    http.get("*/api/v1/leave/balances/", ({ request }) => { queries.push(new URL(request.url).search); return HttpResponse.json(opts.balances ?? [BALANCE]); }),
    http.get("*/api/v1/leave/ledger/mine/", () => HttpResponse.json(opts.myLedger ?? [])),
    http.get("*/api/v1/leave/ledger/:id/", () => HttpResponse.json(DETAIL)),
    http.get("*/api/v1/leave/ledger/", () => HttpResponse.json(ENTRIES)),
    http.get("*/api/v1/leave/entitlements/mine/", () => HttpResponse.json(opts.mine ?? { employee: null, as_of: "2027-10-15", leave_year: null, entitlements: [] })),
  );
  return queries;
}

describe("Leave balances: access", () => {
  it("shows the nav item and the page only with the separately registered balance permission", async () => {
    server.use(signedInWithPerms([PERM.viewLeaveBalance]));
    serve();
    const { unmount } = renderApp("/");
    expect(await screen.findByRole("link", { name: "Leave balances" })).toHaveAttribute("href", "/leave/balances");
    unmount();

    server.use(signedInWithPerms([PERM.viewEmployeeEntitlement, PERM.enterEmployeeEntitlement, PERM.verifyEmployeeEntitlement, PERM.viewLeaveConfiguration, PERM.activateLeavePolicy]));
    renderApp("/leave/balances");
    expect(await screen.findByRole("heading", { name: /access/i })).toBeInTheDocument(); // not an entitlement or config permission
  });

  it("gives an ordinary employee neither the menu item nor the page", async () => {
    server.use(signedInAs("Employee"));
    serve();
    const { unmount } = renderApp("/");
    await screen.findByRole("link", { name: "Home" });
    expect(screen.queryByRole("link", { name: "Leave balances" })).not.toBeInTheDocument();
    unmount();
    renderApp("/leave/balances");
    expect(await screen.findByRole("heading", { name: /access/i })).toBeInTheDocument();
  });

  it("does not give the correction permission a page (there is no correction screen yet)", async () => {
    server.use(signedInWithPerms([PERM.correctConsumedLeave]));
    serve();
    renderApp("/leave/balances");
    expect(await screen.findByRole("heading", { name: /access/i })).toBeInTheDocument();
  });
});

describe("Leave balances: HR and Admin", () => {
  it("shows credited, reserved, consumed and available per bucket and explains that nothing is stored", async () => {
    server.use(signedInWithPerms([PERM.viewLeaveBalance]));
    serve();
    renderApp("/leave/balances");
    const row = within(await screen.findByRole("row", { name: /Asha Rao/ }));
    for (const value of ["12.00", "2.00", "3.00", "7.00"]) expect(row.getByText(value)).toBeInTheDocument();
    expect(screen.getByText(/sum of the\s+append-only ledger/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /correct|post|edit/i })).not.toBeInTheDocument();
  });

  it("lists leave types that generate a balance only, and filters the server query", async () => {
    server.use(signedInWithPerms([PERM.viewLeaveBalance]));
    const queries = serve();
    renderApp("/leave/balances");
    await screen.findByRole("row", { name: /Asha Rao/ });
    await userEvent.click(screen.getByLabelText("Leave type"));
    expect(await screen.findByRole("option", { name: /CL - Casual Leave/ })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /LWP/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("option", { name: /CL - Casual Leave/ }));
    await screen.findByRole("row", { name: /Asha Rao/ });
    expect(queries.some((q) => q.includes("leave_type=CL"))).toBe(true);
  });

  it("opens the ledger of a bucket and the full audit detail of an entry", async () => {
    server.use(signedInWithPerms([PERM.viewLeaveBalance]));
    serve();
    renderApp("/leave/balances");
    await userEvent.click(await screen.findByRole("button", { name: "Ledger of Asha Rao CL" }));
    const ledger = within(await screen.findByRole("dialog"));
    expect(await ledger.findByText("Leave taken")).toBeInTheDocument();
    expect(ledger.getByText("Reserved")).toBeInTheDocument();
    await userEvent.click(ledger.getByRole("button", { name: "Details of entry 1" }));
    const detail = within(await screen.findByRole("dialog", { name: /Ledger entry 1/ }));
    expect(await detail.findByText(/Posted by Adi Admin/)).toBeInTheDocument();
    expect(detail.getByText(/Policy version 2/)).toBeInTheDocument();
    expect(detail.getByText(/entry digest e{64}/)).toBeInTheDocument();
    expect(detail.getByRole("list", { name: "Audit trail" })).toHaveTextContent("leave.ledger_credit");
  });

  it("says plainly when there are no ledger entries yet", async () => {
    server.use(signedInWithPerms([PERM.viewLeaveBalance]));
    serve({ balances: [] });
    renderApp("/leave/balances");
    expect(await screen.findByText(/No ledger entries to show yet/)).toBeInTheDocument();
  });
});

describe("My leave entitlement: balance and own ledger", () => {
  const mine: MyEntitlement = {
    employee: { id: 7, full_name: "Asha Rao" }, as_of: "2027-10-15",
    leave_year: { state: "CONFIGURED", message: "", start: "2027-04-01", end: "2028-03-31" },
    entitlements: [
      { credited: "12.00", reserved: "2.00", consumed: "3.00", available: "7.00", leave_type: "CL", leave_type_name: "Casual Leave", verified: true, method: "ANNUAL_UPFRONT", days: "12.00", effective_from: "2027-04-01", policy_version: 2, months_counted: null, accrued_to_date: null },
      { credited: "0.00", reserved: "0.00", consumed: "0.00", available: "0.00", leave_type: "SL", leave_type_name: "Sick Leave", verified: true, method: "MONTHLY_ACCRUAL", days: "1.50", effective_from: "2027-04-01", policy_version: 2, months_counted: 6, accrued_to_date: "9.00" },
    ],
  };
  const history: MyLedgerEntry[] = [
    { id: 3, leave_type: "CL", leave_type_name: "Casual Leave", year_start: "2027-04-01", year_end: "2028-03-31", entry_type: "CONSUME", label: "Leave taken", days: "3.00", effective_date: "2027-06-10", created_at: "2027-06-11T10:00:00+05:30" },
    { id: 1, leave_type: "CL", leave_type_name: "Casual Leave", year_start: "2027-04-01", year_end: "2028-03-31", entry_type: "CREDIT", label: "Credit", days: "12.00", effective_date: "2027-04-01", created_at: "2027-03-01T10:00:00+05:30" },
  ];

  it("shows credited, reserved, consumed and available, and labels monthly accrual as not yet posted", async () => {
    server.use(signedInAs("Employee"));
    serve({ mine, myLedger: history });
    renderApp("/leave/my-entitlement");
    const cl = within(await screen.findByRole("row", { name: /CL - Casual Leave/ }));
    for (const value of ["12.00", "2.00", "3.00", "7.00"]) expect(cl.getAllByText(value).length).toBeGreaterThan(0);
    expect(screen.getByRole("columnheader", { name: "Accrued, not yet posted" })).toBeInTheDocument();
    const sl = within(screen.getByRole("row", { name: /SL - Sick Leave/ }));
    expect(sl.getByText(/9.00 days \(6 complete months\)/)).toBeInTheDocument(); // read-time figure, not a credit
  });

  it("lists the employee's own ledger history without any reason, evidence or administrator", async () => {
    server.use(signedInAs("Employee"));
    serve({ mine, myLedger: history });
    renderApp("/leave/my-entitlement");
    const table = within(await screen.findByRole("table", { name: "My ledger history" }));
    expect(table.getByText("Leave taken")).toBeInTheDocument();
    expect(table.getByText("Credit")).toBeInTheDocument();
    expect(screen.queryByText(/Adi Admin|reason|evidence|digest/i)).not.toBeInTheDocument();
  });

  it("says plainly when nothing has been posted yet", async () => {
    server.use(signedInAs("Employee"));
    serve({ mine, myLedger: [] });
    renderApp("/leave/my-entitlement");
    expect(await screen.findByText(/Nothing has been posted to your leave ledger yet/)).toBeInTheDocument();
  });
});
