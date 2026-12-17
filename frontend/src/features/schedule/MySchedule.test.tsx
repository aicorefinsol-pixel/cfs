/** P3/P4 (27 Oct 2026): My Schedule (RM). One calendar for appointments and scheduled IAP
 * sessions in IST; booking sends explicit IST times; reschedule / cancel / record go to the real
 * endpoints; Home shows what is coming up; other roles are kept out. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { ClientRow, IapScheduled, ScheduleEvent } from "../../api/types";
import { server, signedInAs, signedInAsRoles } from "../../test/server";
import { renderApp } from "../../test/utils";
import { endIso, istDate, toIstIso } from "./scheduleTime";

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const DAY = 86_400_000;
const today = istDate(new Date());
const tomorrow = istDate(new Date(Date.now() + DAY));
const EVENT: ScheduleEvent = { kind: "APPOINTMENT", id: 11, title: "Portfolio review", starts_at: toIstIso(tomorrow, "11:00"),
  ends_at: toIstIso(tomorrow, "12:00"), status: "SCHEDULED", mode: "IN_PERSON", location: "Client office",
  client: { id: 3, code: "CFS-00003", name: "Asha Verma" }, lead: null, iap: null, version: 2 };
const IAP_EVENT: ScheduleEvent = { ...EVENT, kind: "IAP", id: 21, title: "Retirement planning", starts_at: toIstIso(today, "15:00"),
  ends_at: toIstIso(today, "17:00"), client: null, iap: { id: 4, company: "Acme Hospital", filed_session: null }, version: 1 };
const CLIENT = { id: 3, client_code: "CFS-00003", name: "Asha Verma" } as ClientRow;
const RM = () => signedInAsRoles("Employee", "Relationship Manager");

describe("My schedule (RM, P3/P4)", () => {
  it("is in the RM menu and shows appointments and IAP sessions in one calendar", async () => {
    server.use(RM(), http.get("*/api/v1/my-schedule/", () => HttpResponse.json([EVENT, IAP_EVENT])));
    renderApp("/crm/my-schedule");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "My schedule" })).toBeInTheDocument();
    const grid = await screen.findByRole("grid", { name: "Month calendar" });
    expect(await within(grid).findByText("15:00 Retirement planning")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "List" }));
    const table = await screen.findByRole("table", { name: "My schedule" });
    expect(within(table).getByText("CFS-00003 Asha Verma")).toBeInTheDocument();
    expect(within(table).getByText("IAP · Acme Hospital")).toBeInTheDocument();
  });

  it("books an appointment with explicit IST times", async () => {
    const posts: unknown[] = [];
    server.use(RM(),
      http.get("*/api/v1/clients/", () => HttpResponse.json(page([CLIENT]))),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json(page([]))),
      http.post("*/api/v1/crm/appointments/", async ({ request }) => { posts.push(await request.json()); return HttpResponse.json({ id: 12 }, { status: 201 }); }));
    renderApp("/crm/my-schedule");
    await userEvent.click(await screen.findByRole("button", { name: "Book appointment" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("combobox", { name: /Client/ }));
    await userEvent.click(await screen.findByRole("option", { name: "CFS-00003 Asha Verma" }));
    const date = dialog.getByLabelText(/Date/);
    await userEvent.clear(date);
    await userEvent.type(date, tomorrow);
    await userEvent.type(dialog.getByLabelText(/Purpose/), "Portfolio review");
    await userEvent.click(dialog.getByRole("button", { name: "Book" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({ client: 3, starts_at: toIstIso(tomorrow, "10:00"), ends_at: endIso(tomorrow, "10:00", 60),
      purpose: "Portfolio review", mode: "IN_PERSON", location: "", notes: "" });
  });

  it("shows the server's overlap refusal", async () => {
    server.use(RM(),
      http.get("*/api/v1/clients/", () => HttpResponse.json(page([CLIENT]))),
      http.get("*/api/v1/my-leads/", () => HttpResponse.json(page([]))),
      http.post("*/api/v1/crm/appointments/", () => HttpResponse.json({ code: "schedule_conflict", message: "You already have something booked at that time.", fields: {} }, { status: 409 })));
    renderApp("/crm/my-schedule");
    await userEvent.click(await screen.findByRole("button", { name: "Book appointment" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("combobox", { name: /Client/ }));
    await userEvent.click(await screen.findByRole("option", { name: "CFS-00003 Asha Verma" }));
    await userEvent.type(dialog.getByLabelText(/Purpose/), "Review");
    await userEvent.click(dialog.getByRole("button", { name: "Book" }));
    expect(await dialog.findByText("You already have something booked at that time.")).toBeInTheDocument();
  });

  it("reschedules and cancels an own appointment with its version", async () => {
    const bodies: { path: string; body: unknown }[] = [];
    server.use(RM(), http.get("*/api/v1/my-schedule/", () => HttpResponse.json([EVENT])),
      http.post("*/api/v1/crm/appointments/11/:action/", async ({ params, request }) => {
        bodies.push({ path: String(params.action), body: await request.json() });
        return HttpResponse.json({ id: 11 });
      }));
    renderApp("/crm/my-schedule");
    await userEvent.click(await screen.findByRole("tab", { name: "List" }));
    const table = await screen.findByRole("table", { name: "My schedule" });
    await userEvent.click(await within(table).findByRole("button", { name: "Open" }));
    let dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByRole("link", { name: "Open client CFS-00003" })).toHaveAttribute("href", "/clients/3");
    await userEvent.click(dialog.getByRole("button", { name: "Cancel booking" }));
    expect(dialog.getByRole("button", { name: "Cancel booking" })).toBeDisabled();
    await userEvent.type(dialog.getByLabelText(/Reason for cancelling/), "Client travelling");
    await userEvent.click(dialog.getByRole("button", { name: "Cancel booking" }));
    await waitFor(() => expect(bodies).toEqual([{ path: "cancel", body: { version: 2, reason: "Client travelling" } }]));
    await userEvent.click(await within(table).findByRole("button", { name: "Open" }));
    dialog = within(await screen.findByRole("dialog"));
    await userEvent.click(dialog.getByRole("button", { name: "Reschedule" }));
    await userEvent.click(dialog.getByRole("button", { name: "Save new time" }));
    await waitFor(() => expect(bodies[1]).toEqual({ path: "reschedule", body: { version: 2, starts_at: toIstIso(tomorrow, "11:00"), ends_at: endIso(tomorrow, "11:00", 60) } }));
  });

  it("shows the upcoming schedule on the RM Home", async () => {
    server.use(RM(), http.get("*/api/v1/my-schedule/", () => HttpResponse.json([EVENT])));
    renderApp("/");
    const card = (await screen.findByRole("heading", { name: "Upcoming schedule" })).closest("section") as HTMLElement;
    expect(await within(card).findByText("Portfolio review")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "Open my schedule" })).toHaveAttribute("href", "/crm/my-schedule");
  });

  it("keeps other roles out", async () => {
    server.use(signedInAs("HR"));
    renderApp("/crm/my-schedule");
    expect(await screen.findByRole("heading", { name: "You don't have access to this page" })).toBeInTheDocument();
  });
});

describe("Scheduled IAPs (P4)", () => {
  const PLAN: IapScheduled = { id: 21, iap: 4, company: "Acme Hospital", starts_at: toIstIso(istDate(new Date(Date.now() - DAY)), "15:00"),
    ends_at: toIstIso(istDate(new Date(Date.now() - DAY)), "17:00"), topic: "Retirement planning", venue: "Auditorium", mode: "IN_PERSON",
    expected_attendees: 40, notes: "", status: "SCHEDULED", cancel_reason: "", filed_session: null, created_at: "2026-10-20T10:00:00Z", version: 3 };

  it("records the completed session through the filing endpoint", async () => {
    const posts: unknown[] = [];
    server.use(RM(),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json({ product_categories: [], activity_kinds: [], meeting_modes: [], iap_types: [], iap_steps: [], iap_min_attendees: 5 })),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([]))),
      http.get("*/api/v1/crm/iap-schedule/", () => HttpResponse.json([PLAN])),
      http.post("*/api/v1/crm/iap-schedule/21/file/", async ({ request }) => { posts.push(await request.json()); return HttpResponse.json({ ...PLAN, status: "FILED" }); }));
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    const table = await screen.findByRole("table", { name: "Scheduled IAP sessions" });
    await userEvent.click(await within(table).findByRole("button", { name: "Record completed session" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByLabelText(/Actual attendees/)).toHaveValue("40"); // prefilled, editable
    await userEvent.clear(dialog.getByLabelText(/Actual attendees/));
    await userEvent.type(dialog.getByLabelText(/Actual attendees/), "37");
    await userEvent.type(dialog.getByLabelText(/Attendance evidence/), "Signed sheet");
    await userEvent.type(dialog.getByLabelText(/Lead list evidence/), "Leads");
    await userEvent.click(dialog.getByRole("button", { name: "File session" }));
    await waitFor(() => expect(posts).toEqual([{ version: 3, held_on: istDate(PLAN.starts_at), attendee_count: 37,
      attendance_evidence_ref: "Signed sheet", lead_list_evidence_ref: "Leads", notes: "" }]));
  });
});

describe("Scheduled IAPs: sessions already filed that day (review M1, P6)", () => {
  const PLAN2: IapScheduled = { id: 22, iap: 4, company: "Acme Hospital", starts_at: toIstIso(istDate(new Date(Date.now() - DAY)), "15:00"),
    ends_at: toIstIso(istDate(new Date(Date.now() - DAY)), "17:00"), topic: "", venue: "", mode: "IN_PERSON", expected_attendees: 30,
    notes: "", status: "SCHEDULED", cancel_reason: "", filed_session: null, created_at: "2026-10-20T10:00:00Z", version: 1 };
  const SAME_DAY = { code: "iap_same_day_session_filed", fields: { same_day_sessions: ["9", "11"] },
    message: "Session(s) 9, 11 of this IAP held on that day were already filed without a plan." };

  async function fileFromTheDialog(fileReply: (body: Record<string, unknown>) => Response, links: unknown[], files: Record<string, unknown>[]) {
    server.use(RM(),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json({ product_categories: [], activity_kinds: [], meeting_modes: [], iap_types: [], iap_steps: [], iap_min_attendees: 5 })),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([]))),
      http.get("*/api/v1/crm/iap-schedule/", () => HttpResponse.json([PLAN2])),
      http.post("*/api/v1/crm/iap-schedule/22/file/", async ({ request }) => {
        const body = await request.json() as Record<string, unknown>; files.push(body); return fileReply(body); }),
      http.post("*/api/v1/crm/iap-schedule/22/link/", async ({ request }) => { links.push(await request.json()); return HttpResponse.json({ ...PLAN2, status: "FILED" }); }));
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    const table = await screen.findByRole("table", { name: "Scheduled IAP sessions" });
    await userEvent.click(await within(table).findByRole("button", { name: "Record completed session" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText(/Attendance evidence/), "Sheet batch 2");
    await userEvent.type(dialog.getByLabelText(/Lead list evidence/), "Leads");
    await userEvent.click(dialog.getByRole("button", { name: "File session" }));
    return dialog;
  }

  it("links the plan to the session it was", async () => {
    const links: unknown[] = []; const files: Record<string, unknown>[] = [];
    const dialog = await fileFromTheDialog(() => HttpResponse.json(SAME_DAY, { status: 409 }), links, files);
    await userEvent.click(await dialog.findByRole("button", { name: "Link this plan to session 11" }));
    await waitFor(() => expect(links).toEqual([{ version: 1, session: 11 }]));
    expect(files).toHaveLength(1);
  });

  it("files a different batch after the RM confirms it", async () => {
    const links: unknown[] = []; const files: Record<string, unknown>[] = [];
    const dialog = await fileFromTheDialog((body) => body.confirm_distinct
      ? HttpResponse.json({ ...PLAN2, status: "FILED", filed_session: 12 }) : HttpResponse.json(SAME_DAY, { status: 409 }), links, files);
    expect(await dialog.findByText(/Session\(s\) 9, 11 of this IAP/)).toBeInTheDocument();
    await userEvent.click(dialog.getByRole("button", { name: "It was a different session – file it" }));
    await waitFor(() => expect(files.map((f) => f.confirm_distinct)).toEqual([undefined, true]));
    expect(links).toEqual([]);
  });

  it("never offers to file the same attendance sheet twice", async () => {
    const links: unknown[] = []; const files: Record<string, unknown>[] = [];
    const dialog = await fileFromTheDialog(() => HttpResponse.json({ code: "iap_session_duplicate",
      message: "This attendance sheet is already filed for this IAP on that day (session 9). That session is already linked to another plan.",
      fields: { existing_session: ["9"] } }, { status: 409 }), links, files);
    expect(await dialog.findByText(/already filed for this IAP/)).toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: /It was a different session/ })).not.toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: /Link this plan/ })).not.toBeInTheDocument();
  });

  it("offers the link when the duplicate session has no plan yet", async () => {
    const links: unknown[] = []; const files: Record<string, unknown>[] = [];
    const dialog = await fileFromTheDialog(() => HttpResponse.json({ code: "iap_session_duplicate",
      message: "This attendance sheet is already filed for this IAP on that day (session 9). If this plan was that session, link the plan to it.",
      fields: { existing_session: ["9"], linkable_session: ["9"] } }, { status: 409 }), links, files);
    await userEvent.click(await dialog.findByRole("button", { name: "Link this plan to session 9" }));
    await waitFor(() => expect(links).toEqual([{ version: 1, session: 9 }]));
    expect(dialog.queryByRole("button", { name: /It was a different session/ })).not.toBeInTheDocument();
  });
});
