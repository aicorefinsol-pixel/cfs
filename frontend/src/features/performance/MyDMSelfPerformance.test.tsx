import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

describe("Digital Marketing monthly headline KRA score", () => {
  it("shows only the caller's monthly score, band and state on Home", async () => {
    server.use(signedInAs("Digital Marketing Executive"));
    const requested: string[] = [];
    server.use(
      http.get("*/api/v1/performance/my/kra-scores/", ({ request }) => {
        requested.push(new URL(request.url).pathname);
        return HttpResponse.json([
          {
            id: 10,
            year: 2026,
            month: 12,
            state: "FINALIZED",
            scaled_total: "8.750000",
            band: "Strong Performer",
          },
          {
            id: 9,
            year: 2026,
            month: 11,
            state: "PENDING_REVIEW",
            scaled_total: null,
            band: null,
          },
        ]);
      }),
      http.get("*/api/v1/performance/daily/me/summary/", () =>
        HttpResponse.json({
          date: "2027-01-02",
          tasks: {
            completed_on_day: 0,
            completed_month_to_date: 0,
            open_now: 0,
            overdue_now: 0,
          },
          task_credit_status: "NO_ACTIVE_PLAN",
          task_kpis: [],
        }),
      ),
      http.get("*/api/v1/performance/my/kra-acknowledgements/", () =>
        HttpResponse.json([]),
      ),
    );

    renderApp("/");

    const card = await screen.findByRole("region", { name: "My monthly KRA scores" });
    await within(card).findByText("December 2026");
    expect(within(card).getByText("December 2026")).toBeInTheDocument();
    expect(within(card).getByText("8.75 / 10")).toBeInTheDocument();
    expect(within(card).getByText("Strong Performer")).toBeInTheDocument();
    expect(within(card).getByText("Finalized")).toBeInTheDocument();
    expect(within(card).getByText("November 2026")).toBeInTheDocument();
    expect(within(card).getByText("Under review")).toBeInTheDocument();
    expect(within(card).queryByText("Annual 2026")).not.toBeInTheDocument();
    expect(within(card).queryByRole("table", { name: /KPI/i })).not.toBeInTheDocument();

    expect(requested).toEqual(["/api/v1/performance/my/kra-scores/"]);
    expect(
      screen.getByRole("region", { name: "KRA acknowledgement" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/monthly headline score is shown above/i),
    ).toBeInTheDocument();
  });
});
