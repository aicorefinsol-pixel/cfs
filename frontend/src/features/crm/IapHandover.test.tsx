/** Dec 2026: RM IAP handover to Digital Marketing: the RM attaches the real attendance sheet and
 * submits it, sees the Digital Marketing task, the submission status and the R12 result. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { IapScheduled } from "../../api/types";
import { server, signedInAsRoles } from "../../test/server";
import { interceptMultipart, readFileText } from "../../test/multipartFetch";
import { renderApp } from "../../test/utils";
import { istDate, toIstIso } from "../schedule/scheduleTime";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const DAY = 86_400_000;
const yesterday = istDate(new Date(Date.now() - DAY));
const PLAN: IapScheduled = { id: 31, iap: 4, company: "Acme Hospital", starts_at: toIstIso(yesterday, "15:00"), ends_at: toIstIso(yesterday, "17:00"),
  topic: "Retirement planning", venue: "Auditorium", mode: "IN_PERSON", expected_attendees: 40, notes: "", status: "SCHEDULED", cancel_reason: "",
  filed_session: null, created_at: "2026-10-20T10:00:00Z", version: 2, dm_task: { id: 5, reference: "TSK-0005", status: "OPEN" }, handover: null };
const HANDOVER = { id: 8, submitted_at: "2026-12-18T10:00:00Z", original_filename: "sheet.pdf", size_bytes: 20, session: 12, r12_counts: true, r12_reason: "",
  download_url: "/api/v1/crm/iap-handovers/8/file/",
  r12_snapshot: { available: true, actual: "1.00", weight: "5.00", points: "2.50", month: "2026-12", note: "Provisional: the official score is finalised in the monthly review." } };

const setup = (rows: IapScheduled[], handlers: ReturnType<typeof http.post>[] = []) => server.use(signedInAsRoles("Employee", "Relationship Manager"),
  http.get("*/api/v1/crm/options/", () => HttpResponse.json({ product_categories: [], activity_kinds: [], meeting_modes: [], iap_types: [], iap_steps: [], iap_min_attendees: 5 })),
  http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([]))),
  http.get("*/api/v1/crm/iap-schedule/", () => HttpResponse.json(rows)), ...handlers);

describe("RM IAP handover", () => {
  afterEach(() => vi.restoreAllMocks());
  const HANDOVER_PATH = "/api/v1/crm/iap-schedule/31/handover/";
  it("shows the Digital Marketing task and submits the attendance sheet with the real file", async () => {
    const received: { fields: Record<string, string>; file: string; text: string }[] = [];
    setup([PLAN]);
    interceptMultipart(HANDOVER_PATH, async (form) => {
      const file = form.get("file") as File;
      received.push({ fields: { version: String(form.get("version")), held_on: String(form.get("held_on")), attendee_count: String(form.get("attendee_count")) }, file: file.name, text: await readFileText(file) });
      return HttpResponse.json({ ...PLAN, status: "FILED", handover: HANDOVER });
    });
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    const table = await screen.findByRole("table", { name: "Scheduled IAP sessions" });
    expect(await within(table).findByText("Pamphlet task TSK-0005")).toBeInTheDocument();
    await userEvent.click(within(table).getByRole("button", { name: "Submit attendance sheet" }));
    const dialog = within(await screen.findByRole("dialog"));
    const submit = dialog.getByRole("button", { name: "Submit to Digital Marketing" });
    expect(submit).toBeDisabled(); // no file yet: nothing to submit
    await userEvent.upload(dialog.getByLabelText("Attendance sheet"), new File(["%PDF-1.7"], "sheet.pdf", { type: "application/pdf" }));
    await waitFor(() => expect(submit).toBeEnabled());
    await userEvent.click(submit);
    await waitFor(() => expect(received).toEqual([{ fields: { version: "2", held_on: yesterday, attendee_count: "40" }, file: "sheet.pdf", text: "%PDF-1.7" }]));
    expect(await dialog.findByText(/This session counts for R12/)).toBeInTheDocument();
    expect(dialog.getByText(/2\.50 points of 5\.00/)).toBeInTheDocument();
  });

  it("says plainly when the session earns no R12 credit", async () => {
    const none = { ...HANDOVER, r12_counts: false, r12_reason: "2 attendees is below the minimum of 5: no R12 credit.", r12_snapshot: {} };
    setup([PLAN]);
    interceptMultipart(HANDOVER_PATH, () => HttpResponse.json({ ...PLAN, status: "FILED", handover: none }));
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    const table = await screen.findByRole("table", { name: "Scheduled IAP sessions" });
    await userEvent.click(await within(table).findByRole("button", { name: "Submit attendance sheet" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.upload(dialog.getByLabelText("Attendance sheet"), new File(["%PDF-1.7"], "sheet.pdf", { type: "application/pdf" }));
    await userEvent.click(dialog.getByRole("button", { name: "Submit to Digital Marketing" }));
    expect(await dialog.findByText(/No R12 credit: 2 attendees is below the minimum/)).toBeInTheDocument();
  });

  it("shows the submission status and the sheet download once handed over", async () => {
    setup([{ ...PLAN, status: "FILED", filed_session: 12, handover: HANDOVER }]);
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    await userEvent.click(await screen.findByRole("tab", { name: /Held and filed/ }));
    const table = await screen.findByRole("table", { name: "Scheduled IAP sessions" });
    expect(await within(table).findByText("Submitted · R12 counted")).toBeInTheDocument();
    expect(within(table).getByRole("link", { name: /Download attendance sheet sheet.pdf/ })).toHaveAttribute("href", "/api/v1/crm/iap-handovers/8/file/");
    expect(within(table).queryByRole("button", { name: "Submit attendance sheet" })).not.toBeInTheDocument();
  });

  it("asks the RM to confirm a different batch before submitting when a session was already filed that day", async () => {
    const SAME_DAY = { code: "iap_same_day_session_filed", fields: { same_day_sessions: ["9"] }, message: "Session(s) 9 of this IAP held on that day were already filed without a plan." };
    const confirms: (string | null)[] = [];
    setup([PLAN]);
    interceptMultipart(HANDOVER_PATH, (form) => {
      const c = form.get("confirm_distinct") as string | null; confirms.push(c);
      return c ? HttpResponse.json({ ...PLAN, status: "FILED", handover: HANDOVER }) : HttpResponse.json(SAME_DAY, { status: 409 });
    });
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    const table = await screen.findByRole("table", { name: "Scheduled IAP sessions" });
    await userEvent.click(await within(table).findByRole("button", { name: "Submit attendance sheet" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.upload(dialog.getByLabelText("Attendance sheet"), new File(["%PDF-1.7"], "sheet.pdf", { type: "application/pdf" }));
    await userEvent.click(dialog.getByRole("button", { name: "Submit to Digital Marketing" }));
    await userEvent.click(await dialog.findByRole("button", { name: /It was a different session/ }));
    await waitFor(() => expect(confirms).toEqual([null, "true"]));
    expect(await dialog.findByText(/This session counts for R12/)).toBeInTheDocument();
  });

  it("labels the immediate R12 result as provisional", async () => {
    setup([PLAN]);
    interceptMultipart(HANDOVER_PATH, () => HttpResponse.json({ ...PLAN, status: "FILED", handover: HANDOVER }));
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    const table = await screen.findByRole("table", { name: "Scheduled IAP sessions" });
    await userEvent.click(await within(table).findByRole("button", { name: "Submit attendance sheet" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.upload(dialog.getByLabelText("Attendance sheet"), new File(["%PDF-1.7"], "sheet.pdf", { type: "application/pdf" }));
    await userEvent.click(dialog.getByRole("button", { name: "Submit to Digital Marketing" }));
    expect(await dialog.findByText(/Provisional/)).toBeInTheDocument();
  });
});
