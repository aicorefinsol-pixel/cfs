import { expect, test, type Page } from "@playwright/test";

import { ACTION_BUTTONS, as, businessDate, chip, CLIENT_NAME, istToday } from "./helpers";

/**
 * Redemption module, end to end in a real browser (Phase 5, packages 1-9). It needs the E2E stack:
 * Django on :8000 with `DJANGO_SETTINGS_MODULE=config.settings.e2e` and a throw-away database whose
 * name contains "e2e" (migrated, then seeded with `python e2e/seed_redemption.py`), and the frontend
 * on :5173. It never touches a development or production database. The scenarios run in order and
 * share the records they create; each user signs in in their own browser context.
 *
 * Repeatable: the reference is derived from the new request's number, so the suite can run again on
 * the same database after a complete run (the earlier run's records stay).
 *
 * Retry-safe: on CI a failure retries the WHOLE serial chain from A on the same database, so an
 * interrupted earlier attempt can leave its own verified redemption (still counted in the client's
 * outflows) and its pending item (in the same open portfolio update). Each check therefore names this
 * run's item by its unique reference, the client-wide outflow figures are compared with a baseline read
 * before this run's execution, and C also declares an earlier attempt's pending item so the update can
 * resolve.
 *
 * A review an interrupted attempt left open blocks a new one (one open review per client). C resumes
 * it only when it can prove this journey owns it: a submitted Summary carries REVIEW_MARKER in its
 * reason, a draft can carry this journey's item declaration, or it is still the untouched empty draft
 * between creation and the first declaration. A submitted one goes back through normal governance:
 * the Admin returns it with a reason, and the RM starts a correction.
 *
 * Roles: rm1 owns the client; ops1 approves, ops2 records, ops3 verifies (three different people, so
 * no single-person exception is involved); admin accepts the portfolio review.
 */
let REFERENCE = ""; // "UTR E2E-<request number>": unique per run, set in scenario A
const AMOUNT = "100000";
const EXECUTED = "40000";
const EVIDENCE = "E2E call note 1";
let officialAumBefore: string[] = []; // AUM row cells; a Nothing Changes review must leave them unchanged

test.describe.configure({ mode: "serial" });

let requestId = "";
let executionId = "";
let reviewId = "";
let clientId = "";
let obligationId = "";
let correctionId = "";
let earlierPending: string[] = []; // references of an interrupted earlier attempt's pending items
let outflowsBefore = { count: 0, total: 0, start: "", end: "" }; // verified outflows before this run's execution, and their window

const idFrom = (url: string, pattern: RegExp) => pattern.exec(url)?.[1] ?? "";
const rupees = (n: number) => new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 }).format(n);
const redemptions = (n: number) => `${n} verified redemption${n === 1 ? "" : "s"}`;
/** A reference matched exactly: "UTR E2E-1" must not also match "UTR E2E-12". */
const exactRef = (reference: string) => new RegExp(`${reference}(?!\\d)`);

async function expectAumUnchanged(page: Page) {
  const aumRow = page.getByRole("table", { name: "Portfolio values" }).getByRole("row", { name: /AUM/ });
  await expect(aumRow.getByRole("cell")).toHaveText(officialAumBefore);
}

/** The client's verified redemption outflows over EXACTLY the window the review's Client Context panel
 * counts by default: its last 12 months, from `monthsBack(istToday(), 12)` to `istToday()`, both days
 * included (the server filters execution_date >= start and <= end). The window is computed in the
 * signed-in browser page with the panel's own steps (src/features/clients/ClientContextPanel.tsx),
 * because `setMonth` works in the browser's local zone; the figures are read through the same API. */
async function clientOutflows(page: Page, client: string) {
  const { start, end } = await page.evaluate(() => {
    const ist = (d: Date) => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(d); // istToday()
    const today = ist(new Date());
    const d = new Date(`${today}T12:00:00+05:30`); // monthsBack(today, 12)
    d.setMonth(d.getMonth() - 12);
    return { start: ist(d), end: today };
  });
  const response = await page.request.get(`/api/v1/crm/flows/?client=${client}&start_date=${start}&end_date=${end}`);
  expect(response.ok()).toBe(true);
  const { outflows } = (await response.json()) as { outflows: { count?: number | null; total: string | null } };
  return { count: outflows.count ?? 0, total: Number(outflows.total ?? 0), start, end };
}

/** Written into the reviewer notes of every review this journey creates: the proof that it owns it. */
const REVIEW_MARKER = "E2E Redemption journey (test-owned review)";
const RM1_NAME = "E2E RM One"; // seed_redemption.py
const OPEN_REVIEW = ["DRAFT", "SUBMITTED", "RECOMMENDED", "RETURNED"];

interface ReviewFacts {
  id: number; client: number; status: string; proposer_name: string;
  revisions: { status: string; notes: string; lines: unknown[]; summary?: { reason?: string } | null }[];
}

async function getJson<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(path);
  expect(response.ok(), `GET ${path}`).toBe(true);
  return (await response.json()) as T;
}

/** The client's open review if an earlier attempt of THIS journey left it, else null. An open review
 * this journey cannot prove it owns is never reused: the run stops instead of touching it. */
async function journeyOpenReview(page: Page, client: string): Promise<ReviewFacts | null> {
  const open = (await getJson<{ id: number; status: string }[]>(page, `/api/v1/clients/${client}/reviews/`))
    .filter((r) => OPEN_REVIEW.includes(r.status));
  if (open.length === 0) return null;
  expect(open, "the server allows one open review per client").toHaveLength(1);
  const review = await getJson<ReviewFacts>(page, `/api/v1/clients/reviews/${open[0].id}/`);
  const items = await getJson<{ items: { reference: string; declared: boolean }[] }>(
    page, `/api/v1/redemptions/reviews/${review.id}/items/`
  );
  const marked = review.revisions.some((r) => r.notes.includes(REVIEW_MARKER)
    || Boolean(r.summary?.reason?.includes(REVIEW_MARKER)));
  const journeyReferences = [REFERENCE, ...earlierPending];
  const declaredByJourney = items.items.some((item) => item.declared && journeyReferences.includes(item.reference));
  const untouched = review.status === "DRAFT" && review.revisions.length === 1 && review.revisions[0].lines.length === 0
    && !review.revisions[0].notes && !review.revisions[0].summary?.reason && !items.items.some((i) => i.declared);
  if (String(review.client) !== client || review.proposer_name !== RM1_NAME || !(marked || declaredByJourney || untouched)) {
    throw new Error(`Review #${review.id} is open on client ${client} but is not provably this E2E journey's own `
      + `(proposer ${review.proposer_name}, marked ${marked}, declared ${declaredByJourney}); it is left untouched.`);
  }
  return review;
}

/** Prepares the current Summary draft; its reason (including the ownership marker) persists on submit. */
async function prepareJourneyReview(page: Page) {
  const proposal = page.getByRole("region", { name: "Proposed Changes" });
  await proposal.getByRole("checkbox", { name: /Nothing changes/ }).check();
  await proposal.getByLabel(/Date – As of/).fill(istToday());
  await proposal.getByLabel(/Reason for Nothing Changes/).fill(
    `${REVIEW_MARKER}: The verified redemption is reconciled; no further portfolio changes are proposed.`
  );
  await proposal.getByLabel("Attachment").setInputFiles({
    name: "e2e-redemption-support.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"),
  });
}

test("A. the RM creates and submits a request; Operations approves it", async ({ browser }) => {
  await as(browser, "rm1", async (page) => {
    await page.goto("/redemptions");
    await expect(page.getByRole("heading", { name: "Redemptions", level: 1 })).toBeVisible();
    await page.getByRole("button", { name: "New request" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("combobox", { name: /Client/ }).click();
    await dialog.getByRole("combobox", { name: /Client/ }).fill("E2E Client");
    await page.getByRole("option", { name: new RegExp(CLIENT_NAME) }).click();
    await dialog.getByRole("combobox", { name: /Product/ }).click();
    await page.getByRole("option", { name: "Lumpsum mutual fund" }).click();
    await dialog.getByRole("textbox", { name: /Requested amount/ }).fill(AMOUNT);
    await dialog.getByRole("button", { name: "Submit request" }).click();
    await expect(page).toHaveURL(/\/redemptions\/requests\/\d+$/);
    requestId = idFrom(page.url(), /requests\/(\d+)/);
    REFERENCE = `UTR E2E-${requestId}`;
    await expect(chip(page, "Awaiting approval")).toBeVisible();
    await expect(page.getByText("This request is waiting for Operations approval.")).toBeVisible();
    await expect(page.getByRole("region", { name: "History" })).toContainText("Request submitted");
    for (const name of ["Approve", "Return", "Reject", "Record execution"]) { // an RM never gets Operations actions
      await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
    }
    // the client's verified outflows before this run's execution exists (the baseline for C and D)
    await page.goto("/clients");
    await page.getByRole("row", { name: new RegExp(CLIENT_NAME) }).getByRole("button", { name: "Open" }).click();
    clientId = idFrom(page.url(), /clients\/(\d+)/);
    outflowsBefore = await clientOutflows(page, clientId);
  });

  await as(browser, "ops1", async (page) => {
    await page.goto("/redemptions");
    const row = page.getByRole("row", { name: new RegExp(`#${requestId}\\b`) });
    await expect(row).toContainText(CLIENT_NAME);
    await expect(row).toContainText("Awaiting approval");
    await row.getByRole("button", { name: "Open" }).click();
    await page.getByRole("button", { name: "Approve", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByRole("textbox", { name: /Approved amount/ })).toHaveValue(/^100000/);
    await dialog.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(chip(page, /^Approved$/)).toBeVisible();
    const history = page.getByRole("region", { name: "History" });
    await expect(history).toContainText("Request submitted");
    await expect(history).toContainText("Approved");
  });
});

test("B. Operations records and verifies an execution; the RM sees the portfolio update", async ({ browser }) => {
  await as(browser, "ops2", async (page) => {
    await page.goto(`/redemptions/requests/${requestId}`);
    await page.getByRole("button", { name: "Record execution" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("textbox", { name: /Amount/ }).fill(EXECUTED);
    await dialog.getByLabel(/Execution date/).fill(istToday());
    await dialog.getByRole("textbox", { name: /Reference/ }).fill(REFERENCE);
    await dialog.getByRole("button", { name: "Record execution" }).click();
    const executions = page.getByRole("table", { name: "Executions of this request" });
    const row = executions.getByRole("row", { name: new RegExp(REFERENCE) });
    await expect(row).toContainText("₹40,000");
    await expect(row).toContainText("Awaiting verification");
    await row.getByRole("link", { name: "Open" }).click();
    await expect(page).toHaveURL(/\/redemptions\/executions\/\d+$/);
    executionId = idFrom(page.url(), /executions\/(\d+)/);
    // the recorded amount, business date and reference are shown on the execution
    const facts = page.getByRole("region", { name: "Execution" });
    await expect(facts).toContainText("₹40,000");
    await expect(facts).toContainText(businessDate(istToday()));
    await expect(facts).toContainText(REFERENCE);
  });

  await as(browser, "ops3", async (page) => {
    await page.goto(`/redemptions/executions/${executionId}`);
    await expect(page.getByText("This execution is waiting for verification.")).toBeVisible();
    await page.getByRole("button", { name: "Verify", exact: true }).click();
    await page.getByRole("dialog").getByRole("button", { name: "Verify", exact: true }).click();
    await expect(chip(page, /^Verified$/)).toBeVisible();
    await expect(page.getByRole("region", { name: "History" })).toContainText("Execution verified");
  });

  await as(browser, "rm1", async (page) => {
    await page.goto("/portfolio-updates");
    const row = page.getByRole("row").filter({ hasText: CLIENT_NAME }).filter({ hasText: "Redemption" }).first();
    await expect(row).toContainText("Redemption");
    await row.getByRole("button", { name: "Open" }).click();
    obligationId = idFrom(page.url(), /portfolio-updates\/(\d+)/);
    // The client has one open redemption update that collects every pending item, so its total also
    // counts an interrupted earlier attempt's item (a retry replays A and B): check THIS run's item.
    const items = page.getByRole("table", { name: "Redemption items" });
    const item = items.getByRole("row", { name: exactRef(REFERENCE) });
    await expect(item).toContainText("₹40,000");
    await expect(item).toContainText("Pending");
    await expect(chip(page, /^Pending$/)).toBeVisible();
    const others = await items.getByRole("row").filter({ hasText: "Pending" }).filter({ hasNotText: exactRef(REFERENCE) }).allInnerTexts();
    earlierPending = others.flatMap((text) => text.match(/UTR E2E-\d+/g) ?? []);
    // The update's own totals. Its pending items are exactly this journey's (this run's and any an
    // interrupted earlier attempt left), each found by its exact reference; the Summary's count and
    // outstanding amount must equal those rows, each counted once (amounts as inr() prints them,
    // src/features/redemptions/labels.ts; the first column of "Redemption items" is the amount).
    const journey = [REFERENCE, ...earlierPending];
    await expect(items.getByRole("row").filter({ hasText: "Pending" })).toHaveCount(journey.length);
    let outstanding = 0;
    for (const reference of journey) {
      const pending = items.getByRole("row", { name: exactRef(reference) });
      await expect(pending).toContainText("Pending");
      outstanding += Number((await pending.getByRole("cell").first().innerText()).replace(/[₹,\s]/g, ""));
    }
    const summary = page.getByRole("region", { name: "Summary" });
    await expect(summary).toContainText(` · ${journey.length} pending · `);
    const outstandingText = `outstanding ₹${outstanding.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
    await expect(summary).toContainText(new RegExp(`${outstandingText.replace(/[.]/g, "\\.")}(?![\\d.,])`));
  });
});

test("C. the RM declares the item in a portfolio review; the Admin's approval covers it", async ({ browser }) => {
  await as(browser, "rm1", async (page) => {
    await page.goto("/clients");
    await page.getByRole("row", { name: new RegExp(CLIENT_NAME) }).getByRole("button", { name: "Open" }).click();
    clientId = idFrom(page.url(), /clients\/(\d+)/);
    await page.getByRole("tab", { name: /Portfolio/ }).click();
    // The redemption is a recorded outflow, not an automatic portfolio-value deduction.
    const aumRow = page.getByRole("table", { name: "Portfolio values" }).getByRole("row", { name: /AUM/ });
    officialAumBefore = await aumRow.getByRole("cell").allInnerTexts();
    const earlier = await journeyOpenReview(page, clientId);
    if (earlier === null) {
      // The IST business-date boundary: at 00:30 IST the browser's UTC date is still the previous day.
      // The review must carry the IST date (the client was onboarded today, IST, when the suite was
      // seeded); a UTC date would fall before the onboarding date and the server would refuse it.
      await page.clock.setFixedTime(new Date(`${istToday()}T00:30:00+05:30`));
      expect(await page.evaluate(() => new Date().toISOString().slice(0, 10))).toBe(istToday(-1));
      await page.getByRole("button", { name: "Start a review / propose changes" }).click();
      await expect(page).toHaveURL(/\/clients\/reviews\/\d+$/);
      reviewId = idFrom(page.url(), /reviews\/(\d+)/);
      test.info().annotations.push({ type: "review", description: `created #${reviewId}` });
    } else {
      // an interrupted attempt left this journey's own review open: resume it, never a second one
      reviewId = String(earlier.id);
      test.info().annotations.push({ type: "review", description: `resumed #${reviewId} (${earlier.status})` });
      await expect(page.getByRole("button", { name: "Start a review / propose changes" })).toHaveCount(0);
      if (earlier.status === "SUBMITTED" || earlier.status === "RECOMMENDED") {
        // a submitted round is read-only: only the Admin can send it back (with a reason and a suggestion)
        await as(browser, "admin", async (admin) => {
          await admin.goto(`/clients/reviews/${reviewId}`);
          await admin.getByRole("button", { name: "Return for changes" }).click();
          const dialog = admin.getByRole("dialog");
          await dialog.getByLabel(/Reason for returning/).fill("E2E retry: the interrupted round is redone");
          // Summary reviews are returned with a reason only; the older metric-line flow also needs a suggestion.
          if (!earlier.revisions.some((revision) => Boolean(revision.summary))) {
            await dialog.getByLabel(/Suggested correction for/).first().fill("Propose this run's value");
          }
          await dialog.getByRole("button", { name: "Return for changes" }).click();
          await expect(dialog).toHaveCount(0);
        });
      }
      await page.goto(`/clients/reviews/${reviewId}`);
      if (earlier.status !== "DRAFT") { // returned: the RM opens a correction round (its own draft)
        await page.getByRole("button", { name: "Start a correction" }).click();
      }
    }
    await prepareJourneyReview(page);

    // the redemption item appears with its category, date, amount and reference
    const section = page.getByRole("region", { name: "Redemption portfolio updates" });
    const item = section.getByRole("listitem").filter({ hasText: exactRef(REFERENCE) }); // an earlier run may have left others
    await expect(item).toContainText("₹40,000");
    await expect(item).toContainText("Lumpsum mutual fund");
    await expect(item).toContainText(`Reference ${REFERENCE}`);
    await item.getByRole("button", { name: "Declare" }).click();
    await expect(item.getByText("The evidence reference is required.")).toBeVisible(); // nothing is sent without it
    await item.getByRole("textbox", { name: /Evidence reference/ }).fill(EVIDENCE);
    await item.getByRole("button", { name: "Declare" }).click();
    await expect(item.getByText("Declared on this round")).toBeVisible();
    // an interrupted earlier attempt's pending item sits in the same open update: declare it too, so
    // the Admin's acceptance can resolve the update (none on a first attempt). A resumed draft round
    // may already declare it; a correction round declares everything again.
    for (const reference of earlierPending) {
      const leftover = section.getByRole("listitem").filter({ hasText: exactRef(reference) });
      await expect(leftover).toHaveCount(1);
      if (await leftover.getByText("Declared on this round").count()) continue;
      await leftover.getByRole("textbox", { name: /Evidence reference/ }).fill(EVIDENCE);
      await leftover.getByRole("button", { name: "Declare" }).click();
      await expect(leftover.getByText("Declared on this round")).toBeVisible();
    }

    // Submit a Nothing Changes summary: Admin acceptance covers the declared redemption without
    // inventing a portfolio-value change. The marker is persisted in the submitted summary reason.
    await page.getByRole("region", { name: "Proposed Changes" })
      .getByRole("button", { name: "Submit to the Admin…" }).click();
    await page.getByRole("dialog", { name: "Submit this proposal?" }).getByRole("button", { name: "Submit" }).click();
    await expect(chip(page, /Submitted/)).toBeVisible();
    // submitted: the declaration is read-only at once (no reload), with its evidence still shown
    await expect(item.getByText(`Evidence: ${EVIDENCE}`)).toBeVisible();
    await expect(item.getByRole("button", { name: "Update declaration" })).toHaveCount(0);
    await expect(item.getByRole("button", { name: "Withdraw" })).toHaveCount(0);
    await expect(item.getByRole("textbox")).toHaveCount(0);

    // the Client Context shows this run's verified ₹40,000 outflow (on top of any an earlier attempt
    // left verified), the Net Flow and the recording coverage, over the window the baseline used
    const panelWindow = `Verified transactions dated ${businessDate(outflowsBefore.start)} to ${businessDate(outflowsBefore.end)}`;
    await expect(page.getByRole("region", { name: "Client context" })).toContainText(panelWindow);
    const outflows = page.locator('[aria-label="Outflows"]');
    const after = rupees(outflowsBefore.total + Number(EXECUTED));
    await expect(outflows).toContainText(after);
    await expect(outflows).toContainText(redemptions(outflowsBefore.count + 1));
    await expect(outflows).toContainText("Coverage: Recorded for the whole period");
    await expect(page.locator('[aria-label="Net Flow"]')).toContainText(new RegExp(`Verified investment inflows ₹0 [−-] verified redemption outflows ${after}`));
  });

  await as(browser, "admin", async (page) => {
    await page.goto(`/clients/reviews/${reviewId}`);
    const submitted = page.getByRole("region", { name: "Redemption portfolio updates" }).getByRole("listitem").filter({ hasText: exactRef(REFERENCE) });
    await expect(submitted).toContainText(`Evidence: ${EVIDENCE}`);
    await page.getByRole("button", { name: "Accept", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel(/Remarks/).fill("Reviewed against the statement");
    await dialog.getByRole("button", { name: "Accept", exact: true }).click();
    await expect(chip(page, /^Accepted$/)).toBeVisible();
  });

  await as(browser, "rm1", async (page) => {
    await page.goto(`/portfolio-updates/${obligationId}`);
    // this run's item, and any an interrupted attempt left in the same update, are covered
    const items = page.getByRole("table", { name: "Redemption items" });
    for (const reference of [REFERENCE, ...earlierPending]) {
      await expect(items.getByRole("row", { name: exactRef(reference) })).toContainText("Covered");
    }
    await expect(chip(page, /^Resolved$/)).toBeVisible();
    await page.goto(`/clients/${clientId}`);
    await page.getByRole("tab", { name: /Portfolio/ }).click();
    await expectAumUnchanged(page);
  });
});

test("D. a void after coverage opens a correction and leaves the approved review and the portfolio alone", async ({ browser }) => {
  await as(browser, "ops1", async (page) => {
    await page.goto(`/redemptions/executions/${executionId}`);
    await page.getByRole("button", { name: "Void", exact: true }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("textbox", { name: /Reason/ }).fill("Verified against the wrong folio");
    await dialog.getByRole("button", { name: "Void execution" }).click();
    await expect(chip(page, /Voided after verification/)).toBeVisible();
  });

  await as(browser, "rm1", async (page) => {
    // the approved review is untouched
    await page.goto(`/clients/reviews/${reviewId}`);
    await expect(chip(page, /^Accepted$/)).toBeVisible();
    // this run's outflow no longer counts (over the baseline's window), and nothing was deducted from
    // the portfolio
    await expect(page.getByRole("region", { name: "Client context" }))
      .toContainText(`Verified transactions dated ${businessDate(outflowsBefore.start)} to ${businessDate(outflowsBefore.end)}`);
    const outflows = page.locator('[aria-label="Outflows"]');
    await expect(outflows).toContainText(redemptions(outflowsBefore.count));
    await expect(outflows).toContainText("Coverage: Recorded for the whole period");
    await page.goto(`/clients/${clientId}`);
    await page.getByRole("tab", { name: /Portfolio/ }).click();
    await expectAumUnchanged(page);
    // the original update stays resolved with its covered item; a separate correction is open
    await page.goto(`/portfolio-updates/${obligationId}`);
    await expect(chip(page, /^Resolved$/)).toBeVisible();
    await page.goto("/portfolio-updates");
    const correction = page.getByRole("row", { name: /Correction/ }).first(); // newest first
    await expect(correction).toContainText(CLIENT_NAME);
    await correction.getByRole("button", { name: "Open" }).click();
    correctionId = idFrom(page.url(), /portfolio-updates\/(\d+)/);
    expect(correctionId).not.toBe(obligationId);
    await expect(chip(page, /^Open$/)).toBeVisible();
  });
});

test("E. the RM marks the correction Unable to Assess and resumes it", async ({ browser }) => {
  await as(browser, "rm1", async (page) => {
    await page.goto(`/portfolio-updates/${correctionId}`);
    await page.getByRole("button", { name: "Unable to assess" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByRole("button", { name: "Save" }).click(); // nothing is sent without a reason and a date
    await expect(dialog.getByText("Reason is required.")).toBeVisible();
    await dialog.getByRole("textbox", { name: /Reason/ }).fill("Client travelling abroad");
    await dialog.getByLabel(/Next follow-up date/).fill(istToday(7));
    await dialog.getByRole("button", { name: "Save" }).click();
    await expect(chip(page, /^Unable to assess$/)).toBeVisible();
    await expect(page.getByText(/Unable to assess: Client travelling abroad\./)).toBeVisible();
    await expect(page.getByText(/next follow-up \d{2} \w{3} \d{4}/i).first()).toBeVisible(); // the server may move it to a working day
    await page.getByRole("button", { name: "Resume assessment" }).click();
    await expect(chip(page, /^Open$/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Unable to assess" })).toBeVisible();
    await expect(page.getByRole("region", { name: "History" })).toContainText("Assessment resumed");
  });
});

test("G. access: Admin and MIS read only; a retired Boss, HR, employees and other RMs see nothing", async ({ browser }) => {
  for (const who of ["admin", "mis"] as const) {
    await as(browser, who, async (page) => {
      if (who === "admin") {
        const main = page.getByRole("navigation", { name: "Main" });

        await main.getByRole("link", {
          name: "Settings",
          exact: true,
        }).click();

        await expect(
          page
            .getByRole("navigation", { name: "Settings tabs" })
            .getByRole("link", {
              name: "Redemptions",
              exact: true,
            })
        ).toBeVisible();
      } else {
        await expect(
          page
            .getByRole("navigation", { name: "Main" })
            .getByRole("link", {
              name: "Redemptions",
              exact: true,
            })
        ).toBeVisible();
      }
      await page.goto("/redemptions");
      await expect(page.getByRole("button", { name: "New request" })).toHaveCount(0);
      await page.getByRole("row", { name: new RegExp(`#${requestId}\\b`) }).getByRole("button", { name: "Open" }).click();
      await expect(page.getByRole("region", { name: "History" })).toContainText("Request submitted");
      for (const name of ACTION_BUTTONS) await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
      await page.goto(`/redemptions/executions/${executionId}`);
      await expect(page.getByRole("region", { name: "History" })).toContainText("Execution voided");
      for (const name of ["Verify", "Reject", "Void"]) await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
    });
  }
  // "boss" holds only the retired Boss group, which keeps no permission: it sees what anyone else sees.
  for (const who of ["boss", "hr", "plain", "rm2"] as const) {
    await as(browser, who, async (page) => {
      const menu = page.getByRole("navigation", { name: "Main" });
      const access = page.waitForResponse((r) => r.url().includes("/api/v1/redemptions/access"));
      await page.goto("/redemptions");
      expect((await access).ok()).toBe(true); // the menu decides from this answer
      await expect(page.getByText("There are no redemption requests yet.")).toBeVisible();
      if (who !== "rm2") { // not an RM or a handler: no menu entry at all
        await expect(menu.getByRole("link", { name: "Redemptions", exact: true })).toHaveCount(0);
        await expect(menu.getByRole("link", { name: "Portfolio updates", exact: true })).toHaveCount(0);
      }
      if (who === "boss") await expect(page.getByRole("button", { name: "New request" })).toHaveCount(0);
      await expect(page.getByRole("row", { name: new RegExp(`#${requestId}\\b`) })).toHaveCount(0);
      await page.goto(`/redemptions/requests/${requestId}`);
      await expect(page.getByText("Not found.")).toBeVisible();
      await page.goto(`/redemptions/executions/${executionId}`);
      await expect(page.getByText("Not found.")).toBeVisible();
    });
  }
  await as(browser, "rm1", async (page) => { // the owning RM sees it, with no Operations action
    await page.goto(`/redemptions/requests/${requestId}`);
    await expect(page.getByRole("region", { name: "History" })).toContainText("Request submitted");
    for (const name of ACTION_BUTTONS) await expect(page.getByRole("button", { name, exact: true })).toHaveCount(0);
  });
});
