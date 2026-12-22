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

describe("Scheduled IAPs (P4, changed Dec 2026)", () => {
  const PLAN: IapScheduled = { id: 21, iap: 4, company: "Acme Hospital", starts_at: toIstIso(istDate(new Date(Date.now() - DAY)), "15:00"),
    ends_at: toIstIso(istDate(new Date(Date.now() - DAY)), "17:00"), topic: "Retirement planning", venue: "Auditorium", mode: "IN_PERSON",
    expected_attendees: 40, notes: "", status: "SCHEDULED", cancel_reason: "", filed_session: null, created_at: "2026-10-20T10:00:00Z", version: 3 };

  it("offers the attendance-sheet handover as the only way to submit a scheduled session (the old record action is gone)", async () => {
    server.use(RM(),
      http.get("*/api/v1/crm/options/", () => HttpResponse.json({ product_categories: [], activity_kinds: [], meeting_modes: [], iap_types: [], iap_steps: [], iap_min_attendees: 5 })),
      http.get("*/api/v1/crm/iaps/", () => HttpResponse.json(page([]))),
      http.get("*/api/v1/crm/iap-schedule/", () => HttpResponse.json([PLAN])));
    renderApp("/crm/iaps");
    await userEvent.click(await screen.findByRole("tab", { name: "Scheduled IAPs" }));
    const table = await screen.findByRole("table", { name: "Scheduled IAP sessions" });
    expect(await within(table).findByRole("button", { name: "Submit attendance sheet" })).toBeInTheDocument();
    expect(within(table).queryByRole("button", { name: "Record completed session" })).not.toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "Reschedule / cancel" })).toBeInTheDocument();
  });
});
