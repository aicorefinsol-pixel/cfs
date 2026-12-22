/** Dec 2026: the DM opens the RM's attendance sheet from the pamphlet task itself. */
import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { server } from "../../test/server";
import { IapHandoverPanel } from "./IapHandoverPanel";

const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
const HANDOVER = { company: "Acme Hospital", rm_name: "Rita RM", held_on: "2026-12-10", attendee_count: 38, submitted_at: "2026-12-11T10:00:00Z",
  original_filename: "sheet.pdf", size_bytes: 20, download_url: "/api/v1/crm/iap-tasks/7/attendance-sheet/" };

describe("IAP attendance sheet on the pamphlet task", () => {
  it("shows a task-linked download for the pamphlet task", async () => {
    server.use(http.get("*/api/v1/crm/iap-tasks/7/handover/", () => HttpResponse.json(HANDOVER)));
    wrap(<IapHandoverPanel taskId={7} templateCode="HR_IAP_PAMPHLET" />);
    const link = await screen.findByRole("link", { name: /Download attendance sheet sheet.pdf/ });
    expect(link).toHaveAttribute("href", "/api/v1/crm/iap-tasks/7/attendance-sheet/");
    expect(screen.getByText(/38 attendees/)).toBeInTheDocument();
  });

  it("shows nothing when the server refuses or the task is another kind", async () => {
    let calls = 0;
    server.use(http.get("*/api/v1/crm/iap-tasks/8/handover/", () => { calls += 1; return HttpResponse.json({ code: "not_found", message: "Not found." }, { status: 404 }); }));
    const refused = wrap(<IapHandoverPanel taskId={8} templateCode="HR_IAP_PAMPHLET" />);
    await new Promise((r) => setTimeout(r, 300));
    expect(refused.container).toBeEmptyDOMElement();
    refused.unmount();
    const other = wrap(<IapHandoverPanel taskId={9} templateCode="OTHER" />);
    expect(other.container).toBeEmptyDOMElement();
    expect(calls).toBe(1); // another task type never even asks
  });
});
