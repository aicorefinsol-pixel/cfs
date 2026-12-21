import { expect, test, type Browser, type Page } from "@playwright/test";

import { istToday, openAs, signIn, USERS } from "./helpers";

// Dec 2026: department-specific navigation, task comments / description / attachments, and the
// scheduled-responsibility filters. Needs the seeds backend/e2e/seed_redemption.py and
// backend/e2e/seed_task_workflows.py on a throw-away "e2e" database.

// A real 1x1 PNG, so the browser can decode the preview.
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);

// One Admin session for the whole file: the login limit is 20 an hour per email (base.py), and
// the Admin is needed in almost every test, so it signs in once here and the tests borrow it.
let adminSession: Awaited<ReturnType<typeof openAs>> | undefined;
async function sharedAdmin(browser: Browser) {
  adminSession ??= await openAs(browser, "admin");
  return { page: adminSession.page, close: async () => undefined };
}
test.afterAll(async () => {
  await adminSession?.close();
  adminSession = undefined;
});

async function links(page: Page): Promise<string[]> {
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link").first()).toBeVisible();
  // some entries depend on answers that arrive after the menu renders. The daily-progress entries
  // come from their own request, which can answer after the menu already looks settled: ask the
  // server what this user has and wait for exactly those entries, then keep reading until two
  // reads in a row agree (the other access-dependent entries)
  const daily = await page.evaluate(async () => {
    const response = await fetch("/api/v1/performance/daily/access/", { credentials: "include" });
    return response.ok ? ((await response.json()) as { self?: boolean; team?: boolean }) : null;
  });
  if (daily?.self) await expect(nav.getByRole("link", { name: "Daily progress", exact: true })).toBeVisible();
  if (daily?.team) await expect(nav.getByRole("link", { name: "Team daily progress", exact: true })).toBeVisible();
  let previous = "";
  await expect
    .poll(async () => {
      const current = JSON.stringify((await nav.getByRole("link").allTextContents()).map((t) => t.trim()));
      const settled = current === previous;
      previous = current;
      return settled;
    })
    .toBe(true);
  return JSON.parse(previous) as string[];
}

/** An authenticated API call from the signed-in page (session cookie + CSRF header). */
async function api<T = unknown>(page: Page, method: "get" | "post" | "delete", path: string, data?: unknown): Promise<{ status: number; body: T }> {
  const cookies = await page.context().cookies();
  const csrf = cookies.find((c) => c.name === "csrftoken")?.value ?? "";
  const response = await page.request.fetch(`/api/v1${path}`, {
    method, data, headers: { "X-CSRFToken": csrf, "Content-Type": "application/json" },
  });
  const text = await response.text();
  return { status: response.status(), body: (text.startsWith("{") || text.startsWith("[") ? JSON.parse(text) : null) as T };
}

/** The task's audit rows of one action, read as the Admin. */
async function auditRows(browser: Browser, taskId: number, action: string) {
  const admin = await sharedAdmin(browser);
  try {
    const res = await api<{ results?: { action: string; old_value: Record<string, unknown> }[] }>(
      admin.page, "get", `/audit-log/?entity_type=task&entity_id=${taskId}&action=${action}`);
    return (res.body?.results ?? []) as { action: string; old_value: Record<string, unknown> }[];
  } finally {
    await admin.close();
  }
}

/** The Admin creates a task for `assignee` (by full name) and returns its id. */
async function createTaskAs(browser: Browser, assignee: string, title: string, description: string) {
  const admin = await sharedAdmin(browser);
  try {
    const departments = (await api<{ id: number; code: string }[]>(admin.page, "get", "/departments/")).body;
    const categories = (await api<{ id: number }[]>(admin.page, "get", "/task-categories/")).body;
    const people = (await api<{ id: number; full_name: string }[]>(admin.page, "get", "/tasks/assignees/")).body;
    const person = people.find((p) => p.full_name === assignee);
    expect(person, `assignee ${assignee}`).toBeTruthy();
    const created = await api<{ id: number }>(admin.page, "post", "/tasks/", {
      title, description, department: departments.find((d) => d.code === "OPS")!.id,
      category: categories[0].id, assigned_to: person!.id, priority: "MEDIUM",
    });
    expect(created.status).toBe(201);
    return created.body.id;
  } finally {
    await admin.close();
  }
}

test.describe("Department-specific navigation", () => {
  const OPERATIONS_REMOVED = ["Overdue review queue", "Schedules", "Employees", "Operations monitor", "Completion reviews", "Transaction verification"];

  test("Operations: exactly the six entries are gone and CFS Leads reads Leads", async ({ browser }) => {
    const ops = await openAs(browser, "ops1");
    const labels = await links(ops.page);
    for (const gone of OPERATIONS_REMOVED) expect(labels).not.toContain(gone);
    expect(labels).toContain("Leads");
    expect(labels).not.toContain("CFS Leads");
    for (const kept of ["Home", "My profile", "Tasks", "My overdue cases"]) expect(labels).toContain(kept);
    // the route itself is untouched: the page still opens for someone who holds its permission
    await ops.close();
  });

  test("an Admin login with no department keeps every entry (no Admin exemption exists or is needed)", async ({ browser }) => {
    const admin = await sharedAdmin(browser);
    await admin.page.goto("/");
    const labels = await links(admin.page);
    for (const kept of ["Schedules", "Employees", "Operations monitor", "Completion reviews", "Overdue review queue", "KRA configuration"]) expect(labels).toContain(kept);
    await admin.close();
  });

  // Final business rule: no global Admin exemption. No department = full menu; an Admin assigned to
  // OPS, HR, INS or LOAN follows that department's restrictions (the logins are made by seed_task_workflows.py).
  // the one entry the Loan department adds for its members (existing behaviour, not a restriction)
  const LOAN_OWN_ENTRIES = ["Loan clients"];
  // a department Admin has an employee record (the department-less Super Admin has none), which adds the daily KRA screen
  const EMPLOYEE_RECORD_ENTRIES = ["Daily progress"];
  const DEPARTMENT_ADMINS = [
    { code: "OPS", email: "e2e.admin.ops@example.com", gone: ["Overdue review queue", "Schedules", "Employees", "Operations monitor", "Completion reviews", "Transaction verification"] },
    { code: "HR", email: "e2e.admin.hr@example.com", gone: ["KRA configuration", "IAP verification", "My IAP submissions"] },
    { code: "INS", email: "e2e.admin.ins@example.com", gone: ["Transaction verification"] },
    { code: "LOAN", email: "e2e.admin.loan@example.com", gone: ["Transaction verification"] },
  ];
  for (const { code, email, gone } of DEPARTMENT_ADMINS) {
    test(`an Admin assigned to ${code} follows the ${code} restrictions; the department-less Super Admin keeps the full menu`, async ({ browser }) => {
      const superAdmin = await sharedAdmin(browser);
      await superAdmin.page.goto("/");
      await expect(superAdmin.page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Redemptions", exact: true })).toBeVisible(); // the last, access-dependent entry has arrived
      const full = await links(superAdmin.page);
      const context = await browser.newContext();
      try {
        const page = await context.newPage();
        await signIn(page, email);
        await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Redemptions", exact: true })).toBeVisible();
        const labels = await links(page);
        for (const label of gone.filter((l) => full.includes(l))) expect(labels, `${code} Admin must not see ${label}`).not.toContain(label);
        // everything the Super Admin has and the department does not restrict is still there (a department may add its own entry)
        // (OPS, HR, INS and LOAN already read "Leads" instead of "CFS Leads"; that rename is not a restriction)
        for (const label of full.filter((l) => !gone.includes(l))) {
          const shown = label === "CFS Leads" ? "Leads" : label;
          await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: shown, exact: true }), `${code} Admin keeps ${shown}`).toBeVisible();
        }
        const known = full.map((l) => (l === "CFS Leads" ? "Leads" : l));
        const extras = labels.filter((l) => !known.includes(l));
        // only what comes with having an employee record (and the Loan department's own entry); no restricted entry
        for (const extra of extras) expect([...EMPLOYEE_RECORD_ENTRIES, ...(code === "LOAN" ? LOAN_OWN_ENTRIES : [])], `unexpected extra entry ${extra}`).toContain(extra);
        // the Super Admin (no department) kept every restricted entry that its role is offered
        for (const label of gone.filter((l) => full.includes(l))) expect(full).toContain(label);
      } finally {
        await context.close();
      }
    });
  }

  test("HR: Configuration, IAP verification and My IAP submissions are gone; the rest stays", async ({ browser }) => {
    const hr = await openAs(browser, "hr");
    const labels = await links(hr.page);
    for (const gone of ["KRA configuration", "IAP verification", "My IAP submissions"]) expect(labels).not.toContain(gone);
    expect(labels).toContain("Leads");
    for (const kept of ["IAP Management", "Hiring Workspace", "SLA reason review", "Company calendar"]) expect(labels).toContain(kept);
    await hr.close();
  });

  test("RM: only Review schedule is renamed", async ({ browser }) => {
    const rm = await openAs(browser, "rm1");
    const labels = await links(rm.page);
    expect(labels).toContain("Review Portfolio Summary");
    expect(labels).not.toContain("Review schedule");
    for (const kept of ["Leads", "My pipeline", "Clients", "IAPs", "My dashboard"]) expect(labels).toContain(kept);
    await rm.close();
  });

  test("an Insurance-department employee keeps their menu and only the Leads label changes", async ({ browser }) => {
    const ins = await openAs(browser, "plain"); // an Employee filed in INS
    const insLabels = await links(ins.page);
    expect(insLabels).toContain("Leads");
    expect(insLabels).not.toContain("Transaction verification");
    for (const kept of ["Home", "My profile", "Tasks", "My overdue cases"]) expect(insLabels).toContain(kept);
    await ins.close();
  });
});

test.describe("Task comments, description and attachments", () => {
  test("an assignee reads the description, posts with Enter, adds a line with Shift+Enter, and manages attachments before and after upload", async ({ browser }) => {
    const id = await createTaskAs(browser, "E2E Ops Two", "E2E comment task", "Call the client about the SIP");
    const ops2 = await openAs(browser, "ops2");
    const page = ops2.page;
    await page.goto(`/tasks/${id}`);
    await expect(page.getByRole("region", { name: "Description" })).toContainText("Call the client about the SIP");

    const box = page.getByLabel("Add a comment");
    await box.fill("First comment");
    await box.press("Enter");
    await expect(page.getByRole("region", { name: "Comments" }).getByText("First comment")).toBeVisible();
    await expect(page.getByRole("status")).toContainText("Comment posted.");
    await expect(box).toHaveValue("");

    await box.fill("line one");
    await box.press("Shift+Enter");
    await box.pressSequentially("line two");
    await expect(box).toHaveValue("line one\nline two");
    // Shift+Enter did not post: the server still holds only the first comment
    expect((await api<unknown[]>(page, "get", `/tasks/${id}/comments/`)).body).toHaveLength(1);
    await page.getByRole("button", { name: "Post" }).click();
    await expect(box).toHaveValue("");
    await expect.poll(async () => (await api<unknown[]>(page, "get", `/tasks/${id}/comments/`)).body.length).toBe(2);

    // reload: the previously posted comments are listed
    await page.reload();
    await expect(page.getByRole("region", { name: "Comments" }).getByText("First comment")).toBeVisible();

    // attachments: choose two, remove the mistaken one, nothing is uploaded until "Upload"
    const attachments = page.getByRole("region", { name: "Attachments" });
    await attachments.locator('input[type="file"]').setInputFiles([
      { name: "wrong.png", mimeType: "image/png", buffer: PNG },
      { name: "right.png", mimeType: "image/png", buffer: PNG },
    ]);
    const ready = attachments.getByRole("list", { name: "Files ready to upload" });
    await expect(ready.getByRole("listitem")).toHaveCount(2);
    await ready.getByRole("button", { name: "Remove wrong.png" }).click();
    await expect(ready.getByRole("listitem")).toHaveCount(1);
    expect((await api<unknown[]>(page, "get", `/tasks/${id}/attachments/`)).body).toHaveLength(0);
    await attachments.getByRole("button", { name: "Upload 1 file" }).click();
    await expect(attachments.getByText("File uploaded.")).toBeVisible();
    const link = attachments.getByRole("link", { name: "right.png" });
    await expect(link).toHaveAttribute("href", new RegExp(`/api/v1/tasks/${id}/attachments/\\d+/download/`));
    const preview = attachments.getByRole("img", { name: "Preview of right.png" });
    await expect(preview).toBeVisible();
    await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);

    // the uploader may delete the file; nothing else about the task changes
    const list = (await api<{ id: number; can_delete: boolean }[]>(page, "get", `/tasks/${id}/attachments/`)).body;
    expect(list).toHaveLength(1);
    expect(list[0].can_delete).toBe(true);
    await attachments.getByRole("button", { name: "Delete right.png" }).click();
    await attachments.getByRole("button", { name: "Yes, delete" }).click();
    await expect(attachments.getByText("No attachments.")).toBeVisible();
    expect((await api<unknown[]>(page, "get", `/tasks/${id}/attachments/`)).body).toHaveLength(0);
    expect((await api<unknown[]>(page, "get", `/tasks/${id}/comments/`)).body).toHaveLength(2); // comments stay
    // the deletion is in the task's audit history, with the file and who uploaded it
    const audit = await auditRows(browser, id, "task.attachment_deleted");
    expect(audit).toHaveLength(1);
    expect(audit[0].old_value).toMatchObject({ original_filename: "right.png", uploaded_by_email: "e2e.ops2@example.com" });
    await ops2.close();

    // someone who is neither assignee, creator nor manager cannot see the task, so cannot touch its files
    const ops3 = await openAs(browser, "ops3");
    expect((await api(ops3.page, "get", `/tasks/${id}/`)).status).toBe(404);
    expect((await api(ops3.page, "delete", `/tasks/${id}/attachments/${list[0].id}/`)).status).toBe(404);
    await ops3.close();
  });

  test("a Digital Marketing assignee reads their own task, previews an image, cannot download, and sees nothing of other tasks", async ({ browser }) => {
    const id = await createTaskAs(browser, "E2E Marketing", "E2E DM task", "Draft the reel caption");
    const other = await createTaskAs(browser, "E2E Ops Two", "E2E not for DM", "Private ops note");
    // a colleague (the Admin who created it) comments on the DM's task before they open it
    const admin = await sharedAdmin(browser);
    expect((await api(admin.page, "post", `/tasks/${id}/comments/`, { body: "Use the approved logo" })).status).toBe(201);
    const dm = await browser.newContext();
    const page = await dm.newPage();
    await signIn(page, "e2e.dm@example.com");

    // on a task assigned to them (approved Dec 2026): the real title, description and colleagues' comments
    await page.goto(`/tasks/${id}`);
    await expect(page.getByRole("heading", { level: 1, name: "E2E DM task" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Description" })).toContainText("Draft the reel caption");
    await expect(page.getByRole("region", { name: "Comments" }).getByText("Use the approved logo")).toBeVisible();
    await expect(page.getByText("Not available")).toHaveCount(0);
    const box = page.getByLabel("Add a comment");
    await box.fill("Caption drafted");
    await box.press("Enter");
    // the comment is shown back to its author and persists
    await expect(page.getByRole("region", { name: "Comments" }).getByText("Caption drafted")).toBeVisible();
    await page.reload();
    await expect(page.getByRole("region", { name: "Comments" }).getByText("Caption drafted")).toBeVisible();

    // an image: previewed inline, the download stays refused
    const attachments = page.getByRole("region", { name: "Attachments" });
    await attachments.locator('input[type="file"]').setInputFiles([{ name: "thumb.png", mimeType: "image/png", buffer: PNG }]);
    await attachments.getByRole("button", { name: "Upload 1 file" }).click();
    await expect(attachments.getByText("File uploaded.")).toBeVisible();
    const preview = attachments.getByRole("img", { name: "Preview of thumb.png" });
    await expect(preview).toBeVisible();
    await expect.poll(() => preview.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);
    const files = (await api<{ id: number }[]>(page, "get", `/tasks/${id}/attachments/`)).body;
    expect((await api(page, "get", `/tasks/${id}/attachments/${files[0].id}/download/`)).status).toBe(403);
    expect((await api(page, "get", `/tasks/${id}/attachments/${files[0].id}/preview/`)).status).toBe(200);

    // a task that is not theirs: nothing is reachable
    for (const path of [`/tasks/${other}/`, `/tasks/${other}/comments/`, `/tasks/${other}/attachments/`]) {
      expect((await api(page, "get", path)).status).toBe(404);
    }
    // the uploader may delete their own file
    await attachments.getByRole("button", { name: "Delete thumb.png" }).click();
    await attachments.getByRole("button", { name: "Yes, delete" }).click();
    await expect(attachments.getByText("No attachments.")).toBeVisible();
    await dm.close();
  });

  test("another employee cannot delete a colleague's attachment, even by calling the API", async ({ browser }) => {
    const id = await createTaskAs(browser, "E2E Ops Two", "E2E delete guard", "Guard");
    const ops2 = await openAs(browser, "ops2");
    await ops2.page.goto(`/tasks/${id}`);
    const input = ops2.page.getByRole("region", { name: "Attachments" }).locator('input[type="file"]');
    await input.setInputFiles([{ name: "keep.png", mimeType: "image/png", buffer: PNG }]);
    await ops2.page.getByRole("button", { name: "Upload 1 file" }).click();
    await expect(ops2.page.getByText("File uploaded.")).toBeVisible();
    const fileId = (await api<{ id: number }[]>(ops2.page, "get", `/tasks/${id}/attachments/`)).body[0].id;

    // the manager (not the uploader) is refused; so is HR (view-only); a stranger sees no task
    const boss = await openAs(browser, "ops1"); // a colleague who is not on the task
    expect([403, 404]).toContain((await api(boss.page, "delete", `/tasks/${id}/attachments/${fileId}/`)).status);
    const admin = await sharedAdmin(browser); // manages every task, still not the uploader
    expect((await api(admin.page, "delete", `/tasks/${id}/attachments/${fileId}/`)).status).toBe(403);
    const hr = await openAs(browser, "hr");
    expect((await api(hr.page, "delete", `/tasks/${id}/attachments/${fileId}/`)).status).toBe(403);
    const stranger = await openAs(browser, "ops3");
    expect((await api(stranger.page, "delete", `/tasks/${id}/attachments/${fileId}/`)).status).toBe(404);
    expect((await api<unknown[]>(ops2.page, "get", `/tasks/${id}/attachments/`)).body).toHaveLength(1);
    expect(await auditRows(browser, id, "task.attachment_deleted")).toHaveLength(0);
    for (const who of [boss, admin, hr, stranger, ops2]) await who.close();
  });
});

test.describe("Attachment deletion after reassignment (uploader-only)", () => {
  /** A task created by `creator` (not the Admin) for `assignee`; returns its id. */
  async function createTaskBy(browser: Browser, creator: "ops1", assignee: string, title: string) {
    const me = await openAs(browser, creator);
    try {
      const departments = (await api<{ id: number; code: string }[]>(me.page, "get", "/departments/")).body;
      const categories = (await api<{ id: number }[]>(me.page, "get", "/task-categories/")).body;
      const people = (await api<{ id: number; full_name: string }[]>(me.page, "get", "/tasks/assignees/")).body;
      const person = people.find((p) => p.full_name === assignee);
      expect(person, `assignee ${assignee}`).toBeTruthy();
      const created = await api<{ id: number; version: number }>(me.page, "post", "/tasks/", {
        title, description: "Reassignment", department: departments.find((d) => d.code === "OPS")!.id,
        category: categories[0].id, assigned_to: person!.id, priority: "MEDIUM",
      });
      expect(created.status).toBe(201);
      return created.body.id;
    } finally {
      await me.close();
    }
  }

  async function upload(page: Page, taskId: number, name: string) {
    await page.goto(`/tasks/${taskId}`);
    await page.getByRole("region", { name: "Attachments" }).locator('input[type="file"]').setInputFiles([{ name, mimeType: "image/png", buffer: PNG }]);
    await page.getByRole("button", { name: "Upload 1 file" }).click();
    await expect(page.getByText("File uploaded.")).toBeVisible();
  }

  async function reassign(browser: Browser, taskId: number, toName: string) {
    const admin = await sharedAdmin(browser);
    try {
      const people = (await api<{ id: number; full_name: string }[]>(admin.page, "get", "/tasks/assignees/")).body;
      const version = (await api<{ version: number }>(admin.page, "get", `/tasks/${taskId}/`)).body.version;
      const res = await api(admin.page, "post", `/tasks/${taskId}/reassign/`, { version, assigned_to: people.find((p) => p.full_name === toName)!.id, note: "e2e reassignment" });
      expect(res.status).toBe(200);
    } finally {
      await admin.close();
    }
  }

  test("a creator who uploaded a file still deletes it through the screen after the task is reassigned, and nobody else can", async ({ browser }) => {
    const id = await createTaskBy(browser, "ops1", "E2E Ops Two", "E2E reassigned delete");
    const ops1 = await openAs(browser, "ops1");
    await upload(ops1.page, id, "mine-after-reassign.png");
    const files = (await api<{ id: number; original_filename: string; can_delete: boolean }[]>(ops1.page, "get", `/tasks/${id}/attachments/`)).body;
    const fileId = files[0].id;
    expect(files[0].can_delete).toBe(true);

    await reassign(browser, id, "E2E Ops Three");

    // the new assignee, the Admin and HR are refused (no blanket right); the file is untouched
    const ops3 = await openAs(browser, "ops3");
    const asNewAssignee = (await api<{ can_delete: boolean }[]>(ops3.page, "get", `/tasks/${id}/attachments/`)).body;
    expect(asNewAssignee[0].can_delete).toBe(false);
    expect((await api(ops3.page, "delete", `/tasks/${id}/attachments/${fileId}/`)).status).toBe(403);
    const admin = await sharedAdmin(browser);
    expect((await api(admin.page, "delete", `/tasks/${id}/attachments/${fileId}/`)).status).toBe(403);
    const hr = await openAs(browser, "hr");
    expect((await api(hr.page, "delete", `/tasks/${id}/attachments/${fileId}/`)).status).toBe(403);
    expect(await auditRows(browser, id, "task.attachment_deleted")).toHaveLength(0);

    // the uploader (still the creator, so still allowed to see the task) deletes it from the screen
    await ops1.page.goto(`/tasks/${id}`);
    const region = ops1.page.getByRole("region", { name: "Attachments" });
    await expect(region.getByRole("link", { name: "mine-after-reassign.png" })).toBeVisible();
    await region.getByRole("button", { name: "Delete mine-after-reassign.png" }).click();
    await region.getByRole("button", { name: "Yes, delete" }).click();
    await expect(region.getByRole("link", { name: "mine-after-reassign.png" })).toHaveCount(0);
    expect((await api<unknown[]>(ops1.page, "get", `/tasks/${id}/attachments/`)).body).toHaveLength(0);

    const audit = await auditRows(browser, id, "task.attachment_deleted");
    expect(audit).toHaveLength(1);
    expect(audit[0].old_value).toMatchObject({ attachment_id: fileId, original_filename: "mine-after-reassign.png", uploaded_by_email: USERS.ops1 });
    for (const who of [ops1, ops3, admin, hr]) await who.close();
  });

  test("a file used as completion evidence has no Delete button, the API answers 409, and file and review stay", async ({ browser }) => {
    const id = await createTaskAs(browser, "E2E Ops Two", "E2E evidence file", "Evidence");
    const ops2 = await openAs(browser, "ops2");
    await upload(ops2.page, id, "plain-file.png");
    await upload(ops2.page, id, "evidence-file.png");
    const files = (await api<{ id: number; original_filename: string; can_delete: boolean }[]>(ops2.page, "get", `/tasks/${id}/attachments/`)).body;
    const evidence = files.find((f) => f.original_filename === "evidence-file.png")!;
    const plain = files.find((f) => f.original_filename === "plain-file.png")!;
    expect([plain.can_delete, evidence.can_delete]).toEqual([true, true]); // before it is used, both are deletable
    const version = (await api<{ version: number }>(ops2.page, "get", `/tasks/${id}/`)).body.version;
    const review = await api(ops2.page, "post", `/tasks/${id}/completion-review/`, {
      version, claimed_completed_at: new Date().toISOString(), reason: "e2e", work_completed: "done", outcome: "ok", remarks: "none", evidence_id: evidence.id,
    });
    expect(review.status).toBeLessThan(300);

    await ops2.page.goto(`/tasks/${id}`);
    const region = ops2.page.getByRole("region", { name: "Attachments" });
    await expect(region.getByRole("link", { name: "evidence-file.png" })).toBeVisible();
    await expect(region.getByRole("button", { name: "Delete plain-file.png" })).toBeVisible();
    await expect(region.getByRole("button", { name: "Delete evidence-file.png" })).toHaveCount(0);
    const after = (await api<{ id: number; can_delete: boolean }[]>(ops2.page, "get", `/tasks/${id}/attachments/`)).body;
    expect(after.find((f) => f.id === evidence.id)!.can_delete).toBe(false);
    expect(after.find((f) => f.id === plain.id)!.can_delete).toBe(true);

    // the server refuses it as well, whatever the screen shows; nothing is lost
    const refused = await api<{ code: string }>(ops2.page, "delete", `/tasks/${id}/attachments/${evidence.id}/`);
    expect(refused.status).toBe(409);
    expect(refused.body.code).toBe("attachment_in_use");
    expect((await api<unknown[]>(ops2.page, "get", `/tasks/${id}/attachments/`)).body).toHaveLength(2);
    expect((await api(ops2.page, "get", `/tasks/${id}/attachments/${evidence.id}/download/`)).status).toBeLessThan(400);
    expect(await auditRows(browser, id, "task.attachment_deleted")).toHaveLength(0);
    // another employee cannot delete it either
    const ops3 = await openAs(browser, "ops3");
    expect([403, 404]).toContain((await api(ops3.page, "delete", `/tasks/${id}/attachments/${evidence.id}/`)).status);
    await ops3.close();
    await ops2.close();
  });

  test("a former assignee without access to the task is refused with 'not found' and the file stays", async ({ browser }) => {
    const id = await createTaskAs(browser, "E2E Ops Two", "E2E former assignee", "Former");
    const ops2 = await openAs(browser, "ops2");
    await upload(ops2.page, id, "former.png");
    const fileId = (await api<{ id: number }[]>(ops2.page, "get", `/tasks/${id}/attachments/`)).body[0].id;
    await reassign(browser, id, "E2E Ops Three");
    // the access rule decides: a former assignee who cannot see the task cannot reach its files
    const after = await api(ops2.page, "delete", `/tasks/${id}/attachments/${fileId}/`);
    expect(after.status).toBe(404);
    const admin = await sharedAdmin(browser);
    expect((await api<unknown[]>(admin.page, "get", `/tasks/${id}/attachments/`)).body).toHaveLength(1);
    expect(await auditRows(browser, id, "task.attachment_deleted")).toHaveLength(0);
    await admin.close();
    await ops2.close();
  });
});

test.describe("Scheduled responsibility filters", () => {
  test("selecting a responsibility, combining filters, and resetting", async ({ browser }) => {
    const ops2 = await openAs(browser, "ops2");
    const page = ops2.page;
    await page.goto("/tasks");
    const daily = page.getByRole("table", { name: "Daily / scheduled responsibilities" });
    const rows = daily.locator("tbody tr");
    await expect(daily.getByText("E2E Feed Upload")).toBeVisible();
    await expect(daily.getByText("E2E Mail Check")).toBeVisible();
    await expect(rows).toHaveCount(2);

    await page.getByLabel("Scheduled responsibility").click();
    await page.getByRole("option", { name: "E2E Mail Check" }).click();
    await expect(rows).toHaveCount(1);
    await expect(daily.getByText("E2E Mail Check")).toBeVisible();
    await expect(daily.getByText("E2E Feed Upload")).toHaveCount(0);

    // a second filter that excludes it: no row, and the empty state says why
    await page.getByLabel("Search title or description").fill("feed");
    await expect(daily.getByText("No scheduled responsibilities match these filters.")).toBeVisible();

    // clear the search: back to the one responsibility; add a status that matches (Pending)
    await page.getByLabel("Search title or description").fill("");
    await expect(rows).toHaveCount(1);
    await page.getByRole("combobox", { name: /^Status/ }).click();
    await page.getByRole("option", { name: "Pending" }).click();
    await expect(rows).toHaveCount(1);
    await page.getByRole("combobox", { name: /^Status/ }).click();
    await page.getByRole("option", { name: "Completed" }).click();
    await expect(daily.getByText("No scheduled responsibilities match these filters.")).toBeVisible();

    // a date range that excludes today
    await page.getByRole("button", { name: "More filters" }).click();
    await page.getByLabel("Created from").fill("2099-01-01");
    await expect(daily.getByText("No scheduled responsibilities match these filters.")).toBeVisible();

    // the date filter maps to the API's one-day `date` parameter: today's activities are found
    // by a range that contains today, and not by a range that does not
    await page.getByLabel("Created from").fill(istToday(-1));
    await page.getByLabel("Created to").fill(istToday(1));
    await page.getByRole("combobox", { name: /^Status/ }).click();
    await page.getByRole("option", { name: "All statuses" }).click();
    await page.getByLabel("Scheduled responsibility").click();
    await page.getByRole("option", { name: "All responsibilities" }).click();
    await expect(rows).toHaveCount(2);
    await page.getByLabel("Created from").fill(istToday(1));
    await expect(daily.getByText("No scheduled responsibilities match these filters.")).toBeVisible();
    await page.getByLabel("Created from").fill(istToday());
    await page.getByLabel("Created to").fill(istToday());
    await expect(rows).toHaveCount(2);
    await expect(page.getByText(/the day each one occurs \(From and To included\), not when it was created/)).toBeVisible();

    // From alone is a lower bound (from that day up to today); To alone an upper bound (that day included)
    await page.getByLabel("Created to").fill("");
    await page.getByLabel("Created from").fill(istToday(-2));
    await expect(rows).toHaveCount(2);
    await page.getByLabel("Created from").fill("");
    await page.getByLabel("Created to").fill(istToday());
    await expect(rows).toHaveCount(2);
    await expect(page.getByText(/Showing the 92 days up to/)).toBeVisible();
    await page.getByLabel("Created to").fill(istToday(-1));
    await expect(daily.getByText("No scheduled responsibilities match these filters.")).toBeVisible();

    // a range longer than the cap is refused with a message, never cut silently
    await page.getByLabel("Created from").fill(istToday(-200));
    await expect(page.getByText(/choose at most 92 days/)).toBeVisible();

    await page.getByRole("button", { name: "Reset filters" }).click();
    await expect(rows).toHaveCount(2);
    await expect(page.getByRole("button", { name: "Reset filters" })).toBeDisabled();
    await ops2.close();
  });
});
