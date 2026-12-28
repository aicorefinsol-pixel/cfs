import { readFileSync } from "node:fs";
import { inflateRawSync } from "node:zlib";

import { expect, test, type Page } from "@playwright/test";

import { as, businessDate, istToday, signIn } from "./helpers";

// The synthetic employees and their work come from backend/e2e/seed_employee_activity.py. The figures
// below are what that script recorded through the application, not what the screen under test reports.
const API = "/api/v1/operations/employee-activity/all/";
const COMMON = ["Summary", "Duties"];
const END = ["Pending", "KRA"];
interface Department { name: string; department: string; tabs: string[]; figures: Record<string, number>; shows: [tab: string, text: string][]; sheets: string[] }
const DEPARTMENTS: Record<string, Department> = {
  HR: {
    name: "Kavya Menon", department: "Human Resources", tabs: ["Hiring", "IAPs", "Login & Attendance"],
    figures: { "Hiring stages done": 2, "IAPs held": 1, "Outreach calls": 2, "Open requirements": 2, "IAPs to be held": 1 },
    shows: [["Hiring", "Relationship Manager, Jaipur"], ["IAPs", "Northwind Textiles"]], sheets: ["Hiring requirements", "IAP events", "Login record"],
  },
  Loan: {
    name: "Rohit Deshmukh", department: "Loans", tabs: ["Loan Leads", "Cases", "Communications"],
    figures: { "Leads assigned": 3, Communications: 6, "Open cases": 3 },
    shows: [["Loan Leads", "Lakeview Interiors"], ["Communications", "Checklist sent to client"]], sheets: ["Loan leads", "Loan cases", "Client and RM contacts"],
  },
  Insurance: {
    name: "Farah Qureshi", department: "Insurance", tabs: ["Insurance Leads", "Quotations & Policies", "Renewals", "RM Meetings & Contacts"],
    figures: { "Leads assigned": 2, "Client contacts": 2, "Quotations prepared": 1, "Open renewal tasks": 3 },
    shows: [["Insurance Leads", "Oakline Logistics"], ["Renewals", "Insurance renewal case"], ["Pending", "Follow-up"]], sheets: ["Insurance leads", "Quotations", "Renewal tasks", "Client contacts"],
  },
  "Digital Marketing": {
    name: "Tara Iyer", department: "Digital Marketing", tabs: ["Content Work", "Campaign Leads", "Lead Handover"],
    figures: { "Leads added": 4, "Waiting for an RM": 1 },
    shows: [["Content Work", "Edit the retirement reel"], ["Campaign Leads", "Omar Sheikh"], ["Lead Handover", "Called by RM"]], sheets: ["Content work", "Leads added", "Leads given to RMs"],
  },
  Operations: {
    name: "Nikhil Rao", department: "Operations", tabs: ["Service Requests", "Transactions", "Documents"],
    figures: { "Requests assigned": 2, "Transactions checked": 2, "Documents collected": 2, "Open requests": 2 },
    shows: [["Service Requests", "Harish Gowda"], ["Transactions", "Arjun Kapoor"], ["Documents", "PAN card"]], sheets: ["Service requests", "Transactions checked", "Documents and KYC"],
  },
};
const RM = "Arjun Kapoor";
const RM_TABS = ["Calls", "Meetings", "Follow-ups", "Pipeline", "Portfolio"];
const RANGE = { date_from: istToday(-13), date_to: istToday() }; // holds every seeded working day

const PRIVATE = /SECRET-POLICY|Private Insurance Client|98765 ?4000|Sample portal/;

const get = async (page: Page, path: string, query: Record<string, string> = RANGE) => {
  const response = await page.request.get(`${path}?${new URLSearchParams(query)}`);
  expect(response.status(), path).toBe(200);
  return response.json();
};
const idOf = async (page: Page, name: string): Promise<number> =>
  (await get(page, API)).employees.find((r: { employee: { full_name: string } }) => r.employee.full_name === name).employee.id;

/** The text of every XML part of an .xlsx file (a zip archive), read without another package. */
function workbook(path: string): Record<string, string> {
  const zip = readFileSync(path);
  const parts: Record<string, string> = {};
  let at = zip.readUInt32LE(zip.lastIndexOf(Buffer.from("PK\x05\x06", "latin1")) + 16);
  while (zip.readUInt32LE(at) === 0x02014b50) {
    const [method, size, name, extra, comment, local] = [zip.readUInt16LE(at + 10), zip.readUInt32LE(at + 20), zip.readUInt16LE(at + 28), zip.readUInt16LE(at + 30), zip.readUInt16LE(at + 32), zip.readUInt32LE(at + 42)];
    const start = local + 30 + zip.readUInt16LE(local + 26) + zip.readUInt16LE(local + 28);
    const body = zip.subarray(start, start + size);
    parts[zip.toString("utf8", at + 46, at + 46 + name)] = (method === 8 ? inflateRawSync(body) : body).toString("utf8");
    at += 46 + name + extra + comment;
  }
  return parts;
}
async function exported(page: Page) {
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export Excel" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^employee-activity-.*\.xlsx$/);
  const parts = workbook(await file.path());
  return { sheets: [...parts["xl/workbook.xml"].matchAll(/<sheet [^>]*?name="([^"]+)"/g)].map((m) => m[1].replace("&amp;", "&")), text: Object.values(parts).join("\n") };
}

/** From the CFS Monitor, below Daily Responsibilities, to the employee's page over the seeded dates. */
async function openEmployee(page: Page, name: string, department: string) {
  await page.goto("/admin/operations");
  const heading = page.getByRole("heading", { name: "Employee Activity" });
  await heading.scrollIntoViewIfNeeded();
  await page.getByRole("table", { name: /Employee activity overview/ }).getByRole("link", { name }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.locator("main").getByText(department, { exact: true }).first()).toBeVisible();
  await page.getByLabel("From date").fill(RANGE.date_from);
  await page.getByLabel("To date").fill(RANGE.date_to);
}

for (const [role, d] of Object.entries(DEPARTMENTS)) {
  test(`Admin reviews ${role}: figures, every tab, dates and the workbook`, async ({ browser }) => {
    await as(browser, "admin", async (page) => {
      const failed: string[] = [];
      page.on("response", (r) => { if (r.url().includes("/employee-activity/") && !r.ok()) failed.push(`${r.status()} ${r.url()}`); });
      await openEmployee(page, d.name, d.department);
      const id = await idOf(page, d.name);
      await expect(page.getByRole("tab")).toHaveText([...COMMON, ...d.tabs, ...END]);
      for (const [label, value] of Object.entries(d.figures)) await expect(page.getByRole("group", { name: `${label}: ${value}`, exact: true })).toBeVisible();

      const detail = await get(page, `${API}${id}/`);
      await expect(page.getByRole("group", { name: `Pending items: ${detail.pending.open}`, exact: true })).toBeVisible();
      await expect(page.getByRole("group", { name: `Overdue items: ${detail.pending.overdue}`, exact: true })).toBeVisible();
      for (const tab of detail.tabs) {
        await page.getByRole("tab", { name: tab.label, exact: true }).click();
        for (const view of tab.views) {
          if (tab.views.length > 1) await page.getByRole("button", { name: view.label, exact: true }).click();
          const records = await get(page, `${API}${id}/records/${tab.key}/${view.key}/`);
          const table = page.getByRole("table", { name: view.label });
          if (records.count) await expect(table.locator("tbody tr")).toHaveCount(records.results.length);
          else await expect(page.getByText(view.empty)).toBeVisible();
        }
      }
      for (const [tab, text] of d.shows) {
        await page.getByRole("tab", { name: tab, exact: true }).click();
        await expect(page.locator("main table").getByText(text).first()).toBeVisible();
      }
      await page.getByRole("tab", { name: "KRA" }).click();
      const kra = await get(page, `${API}${id}/kra/`);
      if (kra.plan) await expect(page.getByText(/^Actuals calculated through/)).toContainText(businessDate(istToday()));
      if (kra.plan) for (const line of kra.lines) await expect(page.getByRole("cell", { name: line.name }).first()).toBeVisible();
      else await expect(page.getByText(kra.plan_reason)).toBeVisible();

      const { sheets, text } = await exported(page);
      expect(sheets[0]).toBe("Summary");
      expect(sheets).toEqual(expect.arrayContaining(["Scheduled duties", "Pending items", expect.stringMatching(/^KRA /), ...d.sheets]));
      expect(text).toContain(d.name);
      expect(text).toContain("Selected dates");
      if (kra.plan) expect(text).toContain("Actuals calculated through");
      for (const [, value] of d.shows) expect(text).toContain(value.replace("&", "&amp;"));

      // the shortcut asks the server for that day only
      const asked = page.waitForRequest((r) => r.url().includes(`${API}${id}/?`) && r.url().includes(`date_from=${istToday(-1)}`));
      await page.getByRole("button", { name: "Yesterday" }).click();
      expect((await asked).url()).toContain(`date_to=${istToday(-1)}`);
      await page.getByRole("tab", { name: "Summary" }).click();
      const daily = page.getByRole("table", { name: "Daily activity" }).locator("tbody tr");
      await expect(daily).toHaveCount(1);
      await expect(daily).toContainText(businessDate(istToday(-1)));
      await expect(page.getByText(/admin review/i)).toHaveCount(0);
      expect(failed).toEqual([]);
    });
  });
}

test("The RM page keeps its own tabs beside the shared ones", async ({ browser }) => {
  await as(browser, "admin", async (page) => {
    await openEmployee(page, RM, "Relationship Management");
    await expect(page.getByRole("tab")).toHaveText([...COMMON, ...RM_TABS, ...END]);
    await page.getByRole("tab", { name: "Calls" }).click();
    await expect(page.getByRole("table", { name: "Calls" }).getByText("Will start a SIP in January")).toBeVisible();
    await page.getByRole("tab", { name: "Portfolio" }).click();
    await expect(page.getByRole("link", { name: "Sample Client Household" })).toBeVisible();
    const { sheets } = await exported(page);
    expect(sheets).toEqual(expect.arrayContaining(["Calls", "Meetings", "Follow-ups", "Scheduled duties", "Pending items", expect.stringMatching(/^KRA /)]));
  });
});

test("A login is only ever called a login", async ({ browser }) => {
  await as(browser, "admin", async (page) => {
    await openEmployee(page, "Kavya Menon", "Human Resources");
    await page.getByRole("tab", { name: "Login & Attendance" }).click();
    await expect(page.getByRole("button", { name: /^Logged in \d+$/ })).toBeVisible();
    await expect(page.locator("main table").getByText("Not recorded").first()).toBeVisible();
    await expect(page.locator("main").getByText(/^(Done|Completed|Present)\b/)).toHaveCount(0);
  });
});

test("Private insurance details and evidence files stay closed", async ({ browser, playwright }) => {
  await as(browser, "admin", async (page) => {
    const id = await idOf(page, "Farah Qureshi");
    const detail = await get(page, `${API}${id}/`);
    const views = detail.tabs.flatMap((t: { key: string; views: { key: string }[] }) => t.views.map((v) => `${API}${id}/records/${t.key}/${v.key}/`));
    const seen = JSON.stringify([detail, ...(await Promise.all(views.map((path: string) => get(page, path))))]);
    expect(seen).not.toMatch(PRIVATE);
    for (const path of ["prospects", "clients", "policies", "renewal-cases"]) expect((await page.request.get(`/api/v1/insurance/${path}/`)).status(), path).toBe(403);
    await openEmployee(page, "Farah Qureshi", "Insurance");
    const book = await exported(page);
    expect(book.text).not.toMatch(PRIVATE);
    expect(book.sheets).not.toEqual(expect.arrayContaining([expect.stringMatching(/polic|prospect|renewal case|RM business/i)]));

    await openEmployee(page, "Tara Iyer", "Digital Marketing");
    await page.getByRole("tab", { name: "Content Work" }).click();
    const href = await page.getByRole("link", { name: "content-1.pdf" }).getAttribute("href");
    expect((await page.request.get(href!)).status()).toBe(200);
    const anonymous = await playwright.request.newContext({ baseURL: new URL(page.url()).origin });
    expect([401, 403]).toContain((await anonymous.get(href!)).status());
    expect([401, 403]).toContain((await anonymous.get(API)).status());
    await anonymous.dispose();
  });
});

test("Nobody but an Admin reads any department's activity", async ({ browser }) => {
  let id = 0;
  await as(browser, "admin", async (page) => { id = await idOf(page, "Kavya Menon"); });
  const paths = [API, `${API}${id}/`, `${API}${id}/records/duties/scheduled/`, `${API}${id}/kra/`, `${API}${id}/export/excel/`];
  for (const email of ["activity.hr", "activity.insm", "activity.dm", "activity.ops", "e2e.rm1"]) {
    const context = await browser.newContext();
    const page = await context.newPage();
    await signIn(page, `${email}@example.com`);
    for (const path of paths) expect((await page.request.get(path)).status(), `${email} ${path}`).toBe(403);
    if (email === "activity.hr") {
      await page.goto(`/admin/operations/activity/${id}`);
      await expect(page.getByRole("heading", { name: /don't have access/i })).toBeVisible();
    }
    await context.close();
  }
});
