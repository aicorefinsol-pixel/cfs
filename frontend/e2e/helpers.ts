import { expect, type Browser, type Page } from "@playwright/test";

/** The E2E users created by backend/e2e/seed_redemption.py (made-up people, one throw-away database). */
export const PASSWORD = process.env.E2E_PASSWORD ?? "Ledger-E2E-Redemption-2026";
export const USERS = {
  admin: "e2e.admin@example.com", boss: "e2e.boss@example.com", mis: "e2e.mis@example.com",
  ops1: "e2e.ops1@example.com", ops2: "e2e.ops2@example.com", ops3: "e2e.ops3@example.com",
  rm1: "e2e.rm1@example.com", rm2: "e2e.rm2@example.com", hr: "e2e.hr@example.com", plain: "e2e.plain@example.com",
} as const;
export type Who = keyof typeof USERS;
export const CLIENT_NAME = "E2E Client Alpha";

/** Today's business date (IST, YYYY-MM-DD): what the server calls "today". */
export function istToday(offsetDays = 0): string {
  const now = new Date(Date.now() + offsetDays * 86_400_000);
  return now.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
}

/** A business date as the screens print it ("04 Nov 2026"). */
export function businessDate(iso: string): string {
  return new Intl.DateTimeFormat("en-IN", { day: "2-digit", month: "short", year: "numeric", timeZone: "Asia/Kolkata" })
    .format(new Date(`${iso}T12:00:00+05:30`));
}

export async function signIn(page: Page, email: string, password = PASSWORD) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
}

/** A fresh browser context (its own session cookie) signed in as `who`. Close it when done. */
export async function openAs(browser: Browser, who: Who) {
  const context = await browser.newContext();
  const page = await context.newPage();
  await signIn(page, USERS[who]);
  return { page, close: () => context.close() };
}

/** Run `body` as `who`, always closing the session afterwards. */
export async function as<T>(browser: Browser, who: Who, body: (page: Page) => Promise<T>): Promise<T> {
  const session = await openAs(browser, who);
  try {
    return await body(session.page);
  } finally {
    await session.close();
  }
}

/** The status pill of a page header or table (the text is always the label). */
export const chip = (page: Page, label: string | RegExp) => page.locator(".MuiChip-label", { hasText: label }).first();

/** The operational action buttons: none of them may be offered to a read-only role. */
export const ACTION_BUTTONS = ["Approve", "Return", "Reject", "Cancel request", "Close", "Record execution", "Correct and resubmit"];
