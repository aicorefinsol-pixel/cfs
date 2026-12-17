/** Portfolio Package 3: the "no eligible Operations executor" escalation is a signal for the Admin only. */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { access, escalation, task, type Write } from "../../test/portfolioChanges";
import type { Escalation } from "./changesApi";

vi.setConfig({ testTimeout: 60000 });

const executionEscalation = (over: Partial<Escalation> = {}) => escalation({
  id: 6, task_id: 11, reason_code: "NO_ELIGIBLE_EXECUTOR", kind: "EXECUTION", task_status: "PENDING", eligible_executor_exists: false, can_resolve: false, ...over,
});

function serve(items: Escalation[]) {
  const writes: Write[] = [];
  server.use(
    http.get("*/api/v1/portfolio-reviews/access/", () => HttpResponse.json(access({ can_handle_escalations: true }))),
    http.get("*/api/v1/portfolio-escalations/", () => HttpResponse.json({ results: items })),
    http.post("*/api/v1/portfolio-escalations/:id/resolve/", async ({ request }) => {
      writes.push({ method: request.method, path: new URL(request.url).pathname.replace("/api/v1", ""), body: await request.json() });
      return HttpResponse.json(items[0]);
    }),
  );
  return { writes };
}

describe("Escalation: no eligible Operations executor (Admin)", () => {
  it("labels it, explains the task stays pending and offers no Resolve while nobody eligible exists", async () => {
    server.use(signedInAs("Admin"));
    serve([executionEscalation()]);
    renderApp("/portfolio-escalations");
    expect(await screen.findByText("No eligible Operations executor")).toBeInTheDocument();
    expect(screen.getByText(/Task #11 is still pending\. It stays pending until an eligible Operations employee executes it; the Admin cannot execute, claim or assign it\./)).toBeInTheDocument();
    expect(screen.getByText("Task status: Pending")).toBeInTheDocument();
    expect(screen.getByText(/stays open until Operations cover is restored/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resolve" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Execute|Claim|Assign|Record/i })).toBeNull();
  });

  it("shows Resolve once the server allows it and posts the mandatory note with the version", async () => {
    server.use(signedInAs("Admin"));
    const { writes } = serve([executionEscalation({ eligible_executor_exists: true, can_resolve: true })]);
    renderApp("/portfolio-escalations");
    await userEvent.click(await screen.findByRole("button", { name: "Resolve" }));
    expect(await screen.findByText("A resolution note is required.")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Resolution note for escalation 6"), "Operations cover restored");
    await userEvent.click(screen.getByRole("button", { name: "Resolve" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({ path: "/portfolio-escalations/6/resolve/", body: { version: 1, note: "Operations cover restored" } });
    expect(screen.queryByRole("button", { name: /Execute|Claim|Assign/i })).toBeNull();
  });

  it("leaves the reviewer escalation rendering unchanged", async () => {
    server.use(signedInAs("Admin"));
    serve([escalation({ can_resolve: false, eligible_admin_exists: false })]);
    renderApp("/portfolio-escalations");
    expect(await screen.findByText(/You cannot resolve this escalation/)).toHaveTextContent("No eligible Admin exists");
    expect(screen.queryByText(/is still pending/)).toBeNull();
    expect(screen.queryByText("No eligible Operations executor")).toBeNull();
  });

  it("the Operations task page shows a read-only notice and no extra control", async () => {
    server.use(signedInAs("HR"));
    server.use(
      http.get("*/api/v1/portfolio-reviews/access/", () => HttpResponse.json(access({ can_execute: true }))),
      http.get("*/api/v1/portfolio-tasks/:id/", () => HttpResponse.json(task({ can_execute: false, escalation: { id: 6, status: "OPEN", reason_code: "NO_ELIGIBLE_EXECUTOR" } }))),
    );
    renderApp("/portfolio-changes/7");
    expect(await screen.findByText(/the Admin has been notified/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Claim|Assign|Resolve/i })).toBeNull();
  });
});
