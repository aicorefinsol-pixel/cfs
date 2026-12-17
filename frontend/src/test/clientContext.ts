import { http, HttpResponse } from "msw";

/** Phase 4: the review page now also reads the client's history (all GET, all scoped). Tests that render
 * the review page for something else answer those four requests with empty lists. */
export function clientHistoryHandlers() {
  const page = { count: 0, next: null, previous: null, results: [] };
  return [
    http.get("*/api/v1/clients/:id/portfolio/changes/", () => HttpResponse.json([])),
    http.get("*/api/v1/clients/:id/reviews/", () => HttpResponse.json([])),
    http.get("*/api/v1/crm/activities/", () => HttpResponse.json(page)),
    http.get("*/api/v1/crm/opportunities/", () => HttpResponse.json(page)),
  ];
}
