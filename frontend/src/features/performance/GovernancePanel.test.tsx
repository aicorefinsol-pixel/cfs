/** N7 (27 Oct 2026): the reviewer sees pending decisions, what a recalculation now would change
 * and transactions changed after finalization - as information only. */
import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { KraGovernance } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderWithProviders } from "../../test/utils";
import { GovernancePanel } from "./GovernancePanel";

const serve = (body: KraGovernance) =>
  server.use(signedInAs("HR"), http.get("*/api/v1/performance/months/7/governance/", () => HttpResponse.json(body)));

describe("KRA month reviewer information (N7)", () => {
  it("lists pending decisions and what a recalculation would change", async () => {
    serve({ status: "UNDER_REVIEW",
      pending_items: [{ kind: "TRANSACTION_UNVERIFIED", count: 2, ids: [5, 6], message: "Business transactions dated in the month are still waiting for verification." }],
      source_changes: { checked: true, reason: "", calculated_at: "2027-01-02T03:30:00Z", changes: [
        { component_id: 3, component: "R01 SIP book", stored_actual: "200000.0000", current_actual: "250000.0000", stored_na_reason: "", current_na_reason: "" }] },
      post_finalize_changes: [] });
    renderWithProviders(<GovernancePanel monthId={7} />);
    expect(await screen.findByText(/does not block finalizing/)).toBeInTheDocument();
    expect(screen.getByText(/still waiting for verification\. \(2\)/)).toBeInTheDocument();
    expect(screen.getByText("R01 SIP book: 200000.0000 → 250000.0000")).toBeInTheDocument();
  });

  it("flags transactions changed after finalization", async () => {
    serve({ status: "FINALIZED", pending_items: [], source_changes: { checked: false, reason: "", changes: [] },
      post_finalize_changes: [
        { kind: "COUNTED_NO_LONGER_VERIFIED", transaction_id: 5, status: "REVERSED", external_ref: "SIP-1", transaction_date: "2026-12-02" },
        { kind: "VERIFIED_AFTER_FINALIZATION", transaction_id: 6, status: "VERIFIED", external_ref: "SIP-2", transaction_date: "2026-12-02" }] });
    renderWithProviders(<GovernancePanel monthId={7} />);
    expect(await screen.findByText("SIP-1 (2026-12-02): counted, now reversed")).toBeInTheDocument();
    expect(screen.getByText("SIP-2 (2026-12-02): verified after finalization, not counted")).toBeInTheDocument();
  });

  it("shows nothing when there is nothing to report", async () => {
    server.use(signedInAs("HR"));
    const { container } = renderWithProviders(<GovernancePanel monthId={7} />);
    await new Promise((r) => setTimeout(r, 50));
    expect(container).toBeEmptyDOMElement();
  });
});
