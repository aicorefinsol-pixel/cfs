import { expect, test, type Page } from "@playwright/test";

import { as, istToday } from "./helpers";

const NOTE = "E2E activity note: wants a SIP top-up";
const API = "/api/v1/operations/employee-activity/";
const PARTS = ["", "calls/", "meetings/", "follow-ups/", "pipeline/", "clients/", "reviews/", "export/excel/"];

/** The status of every endpoint, asked for directly over HTTP with the page's own session. */
async function statuses(page: Page, id: number) {
  const urls = [API, ...PARTS.map((part) => `${API}${id}/${part}`)];
  return Promise.all(urls.map(async (url) => (await page.request.get(url)).status()));
}

test("Admin follows an RM's client call from the CFS Monitor; the RM and HR cannot", async ({ browser }) => {
  let rmId = 0;
  await as(browser, "admin", async (page) => {
    const body = await (await page.request.get(API)).json();
    rmId = body.employees.find((r: { employee: { full_name: string } }) => r.employee.full_name === "E2E RM One").employee.id;
    expect(await statuses(page, rmId)).toEqual(Array(9).fill(200));
  });

  // the RM logs a real client call through the application's own API
  await as(browser, "rm1", async (page) => {
    const status = await page.evaluate(async (notes) => {
      const token = /csrftoken=([^;]+)/.exec(document.cookie)?.[1] ?? "";
      const clients = await (await fetch("/api/v1/clients/")).json();
      const response = await fetch("/api/v1/crm/activities/", {
        method: "POST", headers: { "Content-Type": "application/json", "X-CSRFToken": token },
        body: JSON.stringify({ client: clients.results[0].id, kind: "PHONE_CALL", outcome: "Spoke", notes }),
      });
      return response.status;
    }, NOTE);
    expect(status).toBe(201);
    expect(await statuses(page, rmId)).toEqual(Array(9).fill(403)); // even their own record
  });
  await as(browser, "rm2", async (page) => expect(await statuses(page, rmId)).toEqual(Array(9).fill(403)));

  await as(browser, "admin", async (page) => {
    await page.goto("/admin/operations");
    const overview = page.getByRole("table", { name: "Employee activity overview" });
    await overview.getByRole("link", { name: "E2E RM One" }).click();
    await expect(page.getByRole("heading", { name: "E2E RM One" })).toBeVisible();
    await expect(page.getByLabel("From date")).toHaveValue(istToday());
    await page.getByRole("tab", { name: "Calls" }).click();
    const row = page.getByRole("table", { name: "Calls" }).getByRole("row", { name: new RegExp(NOTE) });
    await expect(row).toContainText("Existing client");
    await expect(row).toContainText("E2E RM One");

    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export Excel" }).click();
    expect((await download).suggestedFilename()).toMatch(/^employee-activity-\d+-.*\.xlsx$/);

    await page.getByRole("button", { name: "Yesterday" }).click();
    await expect(page.getByText("No calls in these dates")).toBeVisible();
    await page.getByRole("tab", { name: "Portfolio" }).click();
    await expect(page.getByRole("link", { name: "E2E Client Alpha" })).toBeVisible();

    // no Admin Review column, button or status control on either screen
    for (const url of [page.url(), "/admin/operations"]) {
      await page.goto(url);
      await expect(page.getByRole("table", { name: /Daily activity|Employee activity overview/ })).toBeVisible();
      await expect(page.getByText(/admin review|reviewed/i)).toHaveCount(0);
      await expect(page.locator("main").getByRole("button", { name: /review/i })).toHaveCount(0);
      await expect(page.getByRole("columnheader", { name: /admin|^review$/i })).toHaveCount(0);
    }
  });

  await as(browser, "hr", async (page) => {
    expect(await statuses(page, rmId)).toEqual(Array(9).fill(403));
    await page.goto("/admin/operations/activity/1");
    await expect(page.getByRole("heading", { name: /don't have access/i })).toBeVisible();
  });
});
