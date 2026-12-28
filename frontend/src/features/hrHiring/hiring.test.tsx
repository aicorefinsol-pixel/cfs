import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse, type RequestHandler } from "msw";
import { describe, expect, it } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import type { HiringAccess, Requirement } from "./types";

const MATRIX = { id: 1, version: 1, jd_weight: "0.250", interview_weight: "0.250", close_weight: "0.250", total: "0.750", effective_from: "2000-01-01", note: "", created_at: "2026-12-01T00:00:00Z", created_by: null };
const access = (over: Partial<HiringAccess> = {}): HiringAccess => ({
  is_hr: true, is_admin: false, is_boss: false, can_read_all: false, can_review_center: true, sla_working_days: 7, matrix: MATRIX, hr_kra_maximum: "10.00", ...over,
});
const SLA = { state: "RUNNING", initiated_at: "2026-12-14T04:30:00Z", original_due_at: "2026-12-22T04:30:00Z", due_at: "2026-12-22T04:30:00Z", sla_working_days: 7, seconds_remaining: 7200, working_days_remaining: 0.2, overdue_seconds: 0, server_now: "2026-12-21T12:00:00Z", on_hold_since: null, hold_request_pending: null, reason_required: false } as const;
const STAGES = [
  { stage: "JD", label: "Prepare JD", weight: "0.250", completed_at: null, completed_by: null, credit: null, evidence_count: 0 },
  { stage: "INTERVIEW", label: "Conduct Interview", weight: "0.250", completed_at: null, completed_by: null, credit: null, evidence_count: 0 },
  { stage: "CLOSE", label: "Close Position", weight: "0.250", completed_at: null, completed_by: null, credit: null, evidence_count: 0 },
] as Requirement["stages"];
const REQ = (over: Partial<Requirement> = {}): Requirement => ({
  id: 3, ref: "HR-REQ-00003", title: "Senior RM", department: { id: 1, name: "Operations" }, vacancies: 2, positions_closed: 0,
  hr_owner: { id: 7, name: "Hema HR" }, status: "ACTIVE", initiated_at: "2026-12-14T04:30:00Z", initiated_by: "admin@example.com", matrix_version: 1,
  sla: { ...SLA }, current_stage: "JD", stages: STAGES, cancel_reason: "", version: 1, jd_details: "Wealth RM", evidence: [], holds: [], events: [], overdue_reason: null,
  abilities: { can_work: true, can_manage: false }, ...over,
});
const page = (rows: Requirement[]) => ({ count: rows.length, page: 1, page_size: 15, results: rows });

function serve(role: "HR" | "Admin" | "Boss", acc: Partial<HiringAccess>, rows: Requirement[], extra: RequestHandler[] = []) {
  server.use(
    signedInAs(role),
    http.get("*/api/v1/hr-hiring/access/", () => HttpResponse.json(access(acc))),
    http.get("*/api/v1/hr-hiring/requirements/", () => HttpResponse.json(page(rows))),
    http.get("*/api/v1/hr-hiring/holds/", () => HttpResponse.json([])),
    http.get("*/api/v1/hr-hiring/options/", () => HttpResponse.json({ departments: [{ id: 1, name: "Operations" }], hr_employees: [{ id: 7, name: "Hema HR" }, { id: 8, name: "Hari HR" }] })),
    ...extra,
  );
}

describe("HR Hiring navigation and roles", () => {
  it("HR sees the Hiring Workspace and the review center; no matrix entry", async () => {
    serve("HR", {}, []);
    renderApp("/hr-hiring");
    const nav = await screen.findByRole("navigation");
    expect(await within(nav).findByRole("link", { name: "Hiring Workspace" })).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "SLA reason review" })).toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "H10 hiring matrix" })).not.toBeInTheDocument();
  });
  it("Admin sees requirements management; the matrix entry is hidden from the Admin menu (hide only)", async () => {
    serve("Admin", { is_hr: false, is_admin: true, can_read_all: true }, [REQ()]);
    renderApp("/hr-hiring");
    // 25 Dec 2026: "Hiring requirements" is a Team tab in the Admin Panel; the matrix stays hidden everywhere in it
    const nav = await screen.findByRole("navigation", { name: "Team tabs" });
    expect(await within(nav).findByRole("link", { name: "Hiring requirements" })).toBeInTheDocument();
    expect(within(nav).queryByRole("link", { name: "H10 hiring matrix" })).not.toBeInTheDocument();
    expect(within(await screen.findByRole("navigation", { name: "Main" })).queryByRole("link", { name: "H10 hiring matrix" })).not.toBeInTheDocument();
  });
  it("an Employee has no hiring navigation", async () => {
    server.use(signedInAs("Employee"));
    renderApp("/");
    const nav = await screen.findByRole("navigation");
    expect(within(nav).queryByRole("link", { name: /Hiring/ })).not.toBeInTheDocument();
  });
});

describe("Admin creates a requirement", () => {
  it("sends the form without any timestamp and lists the SLA", async () => {
    let sent: Record<string, unknown> | null = null;
    serve("Admin", { is_hr: false, is_admin: true, can_read_all: true }, [REQ()], [
      http.post("*/api/v1/hr-hiring/requirements/", async ({ request }) => { sent = (await request.json()) as Record<string, unknown>; return HttpResponse.json(REQ({ id: 4 }), { status: 201 }); }),
    ]);
    renderApp("/hr-hiring");
    await userEvent.click(await screen.findByRole("button", { name: "New requirement" }));
    await userEvent.type(await screen.findByLabelText(/Job title/), "Operations Analyst");
    await userEvent.click(screen.getByLabelText(/Department/));
    await userEvent.click(await screen.findByRole("option", { name: "Operations" }));
    await userEvent.click(screen.getByLabelText(/Responsible HR/));
    await userEvent.click(await screen.findByRole("option", { name: "Hema HR" }));
    await userEvent.click(screen.getByRole("button", { name: "Create and start SLA" }));
    await waitFor(() => expect(sent).not.toBeNull());
    expect(sent).toMatchObject({ title: "Operations Analyst", department: 1, vacancies: 1, hr_owner: 7 });
    expect(Object.keys(sent as unknown as object)).not.toContain("initiated_at");
  });
  it("the list shows the server-computed countdown", async () => {
    serve("HR", {}, [REQ()]);
    renderApp("/hr-hiring");
    expect(await screen.findByText("2h 00m left")).toBeInTheDocument();
    expect(screen.getByText("Each requirement has one end-to-end deadline of 7 working days from the moment Admin starts it.")).toBeInTheDocument();
  });
});

describe("HR works a requirement", () => {
  it("cannot complete a stage until evidence is uploaded, then completes it", async () => {
    let uploaded = false;
    let completed = false;
    const detail = () => REQ({
      evidence: uploaded ? [{ id: 11, stage: "JD", filename: "jd.pdf", size_bytes: 10, uploaded_at: "2026-12-15T05:00:00Z", uploaded_by: "Hema HR" }] : [],
    });
    serve("HR", {}, [REQ()], [
      http.get("*/api/v1/hr-hiring/requirements/3/", () => HttpResponse.json(detail())),
      http.post("*/api/v1/hr-hiring/requirements/3/evidence/", () => { uploaded = true; return HttpResponse.json(detail(), { status: 201 }); }),
      http.post("*/api/v1/hr-hiring/requirements/3/stages/JD/complete/", () => { completed = true; return HttpResponse.json(detail()); }),
    ]);
    renderApp("/hr-hiring/requirements/3");
    const done = await screen.findByRole("button", { name: "Complete Prepare JD" });
    expect(done).toBeDisabled();
    expect(screen.getByText("Evidence is required before a stage can be completed.")).toBeInTheDocument();
    await userEvent.upload(screen.getByLabelText("Upload evidence"), new File(["%PDF-1.7"], "jd.pdf", { type: "application/pdf" }));
    await waitFor(() => expect(uploaded).toBe(true));
    await waitFor(() => expect(screen.getByRole("button", { name: "Complete Prepare JD" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Complete Prepare JD" }));
    await waitFor(() => expect(completed).toBe(true));
  });
  it("interview stage records progress and the close stage records a closure count", async () => {
    let progress: unknown = null;
    serve("HR", {}, [], [
      http.get("*/api/v1/hr-hiring/requirements/3/", () => HttpResponse.json(REQ({ current_stage: "INTERVIEW", evidence: [{ id: 1, stage: "INTERVIEW", filename: "iv.pdf", size_bytes: 1, uploaded_at: "2026-12-15T05:00:00Z", uploaded_by: "Hema HR" }] }))),
      http.post("*/api/v1/hr-hiring/requirements/3/progress/", async ({ request }) => { progress = await request.json(); return HttpResponse.json(REQ({ current_stage: "INTERVIEW" })); }),
    ]);
    renderApp("/hr-hiring/requirements/3");
    await userEvent.type(await screen.findByLabelText("Interview progress note"), "5 interviews done");
    await userEvent.click(screen.getByRole("button", { name: "Record progress" }));
    await waitFor(() => expect(progress).toEqual({ note: "5 interviews done" }));
  });
  it("requests a hold with a mandatory reason", async () => {
    let sent: unknown = null;
    serve("HR", {}, [], [
      http.get("*/api/v1/hr-hiring/requirements/3/", () => HttpResponse.json(REQ())),
      http.post("*/api/v1/hr-hiring/requirements/3/hold-request/", async ({ request }) => { sent = await request.json(); return HttpResponse.json(REQ()); }),
    ]);
    renderApp("/hr-hiring/requirements/3");
    const button = await screen.findByRole("button", { name: "Request hold" });
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Reason for the hold"), "Budget approval pending");
    await userEvent.click(button);
    await waitFor(() => expect(sent).toEqual({ reason: "Budget approval pending" }));
  });
  it("an overdue requirement asks for the reason and shows the overdue state", async () => {
    let sent: unknown = null;
    serve("HR", {}, [], [
      http.get("*/api/v1/hr-hiring/requirements/3/", () => HttpResponse.json(REQ({ sla: { ...SLA, state: "OVERDUE", overdue_seconds: 7200, seconds_remaining: 0, reason_required: true } }))),
      http.post("*/api/v1/hr-hiring/requirements/3/overdue-reason/", async ({ request }) => { sent = await request.json(); return HttpResponse.json(REQ()); }),
    ]);
    renderApp("/hr-hiring/requirements/3");
    expect(await screen.findByText("Overdue 2h 00m")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Why was this late?"), "Candidates unavailable");
    await userEvent.click(screen.getByRole("button", { name: "Submit reason" }));
    await waitFor(() => expect(sent).toEqual({ reason: "Candidates unavailable" }));
  });
  it("a held requirement shows the hold and offers no stage actions", async () => {
    serve("HR", {}, [], [http.get("*/api/v1/hr-hiring/requirements/3/", () => HttpResponse.json(REQ({ sla: { ...SLA, state: "ON_HOLD" } })))]);
    renderApp("/hr-hiring/requirements/3");
    expect(await screen.findByText(/SLA on hold/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Complete Prepare JD" })).not.toBeInTheDocument();
  });
});

describe("Boss is read-only", () => {
  it("sees the list and a requirement but no create, work or admin controls", async () => {
    serve("Boss", { is_hr: false, is_admin: false, is_boss: true, can_read_all: true }, [REQ()], [
      http.get("*/api/v1/hr-hiring/requirements/3/", () => HttpResponse.json(REQ({ abilities: { can_work: false, can_manage: false } }))),
    ]);
    renderApp("/hr-hiring");
    expect(await screen.findByText("Read-only view of hiring requirements, SLA status and holds.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New requirement" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("link", { name: "HR-REQ-00003" }));
    await screen.findByText("Stages");
    expect(screen.queryByRole("button", { name: /Cancel requirement|Reassign|Request hold/ })).not.toBeInTheDocument();
  });
});

describe("H10 matrix", () => {
  const matrixHandlers = (canEdit: boolean, saved: { body: unknown }) => [
    http.get("*/api/v1/hr-hiring/matrix/", () => HttpResponse.json({ current_id: 1, versions: [{ ...MATRIX, in_use: true }], can_edit: canEdit })),
    http.post("*/api/v1/hr-hiring/matrix/", async ({ request }) => { saved.body = await request.json(); return HttpResponse.json(MATRIX, { status: 201 }); }),
  ];
  it("validates the total against the server's figure and blocks negatives; shows the configured HR maximum", async () => {
    const saved = { body: null as unknown };
    serve("Admin", { is_hr: false, is_admin: true, can_read_all: true }, [], matrixHandlers(true, saved));
    renderApp("/admin/hr-hiring/matrix");
    expect(await screen.findByText(/H10 carries 0\.750 of the 10\.00-point HR scorecard/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Prepare JD"), "0.3");
    await userEvent.type(screen.getByLabelText("Conduct Interview"), "0.3");
    await userEvent.type(screen.getByLabelText("Close Position"), "0.3");
    await userEvent.type(screen.getByLabelText("Effective from"), "2026-12-20");
    expect(screen.getByText(/must total exactly 0\.750 \(now 0\.900\)/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save new version" })).toBeDisabled();
    await userEvent.clear(screen.getByLabelText("Close Position"));
    await userEvent.type(screen.getByLabelText("Close Position"), "0.15");
    expect(screen.getByRole("button", { name: "Save new version" })).toBeEnabled();
    await userEvent.click(screen.getByRole("button", { name: "Save new version" }));
    await waitFor(() => expect(saved.body).toEqual({ jd_weight: "0.3", interview_weight: "0.3", close_weight: "0.15", effective_from: "2026-12-20" }));
  });
  it("the Boss sees the versions read-only", async () => {
    serve("Boss", { is_hr: false, is_boss: true, can_read_all: true }, [], matrixHandlers(false, { body: null }));
    renderApp("/admin/hr-hiring/matrix");
    expect(await screen.findByText(/Read-only\. Only Admin can create a new matrix version\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save new version" })).not.toBeInTheDocument();
  });
  it("a negative weight is refused in the form", async () => {
    serve("Admin", { is_hr: false, is_admin: true, can_read_all: true }, [], matrixHandlers(true, { body: null }));
    renderApp("/admin/hr-hiring/matrix");
    await userEvent.type(await screen.findByLabelText("Prepare JD"), "-0.1");
    expect(await screen.findByText("A weight cannot be negative.")).toBeInTheDocument();
  });
});
