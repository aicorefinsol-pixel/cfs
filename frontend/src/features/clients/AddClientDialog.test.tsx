/** RM Add Client: the button appears only when the server says this login may add a client; the
 * form needs name, mobile and source; one idempotency key per opened form is reused by every
 * retry, and an unconfirmed result locks the values so a retry sends exactly the same request. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";

// The client sends a 30 s AbortSignal.timeout with this request; under jsdom that signal is not an
// AbortSignal the fetch implementation accepts, so the call would fail before it is sent and look
// like an unconfirmed result. These tests do not exercise the timeout itself.
beforeEach(() => {
  vi.spyOn(AbortSignal, "timeout").mockReturnValue(undefined as never);
});

const page = <T,>(results: T[]) => ({ count: results.length, next: null, previous: null, results });
const access = (can_add: boolean) => http.get("*/api/v1/clients/add-access/", () => HttpResponse.json({ can_add }));
const list = () => http.get("*/api/v1/clients/", () => HttpResponse.json(page([])));

async function openForm() {
  renderApp("/clients");
  await userEvent.click(await screen.findByRole("button", { name: "Add Client" }));
  return within(await screen.findByRole("dialog", { name: "New client" }));
}

async function fill(dialog: ReturnType<typeof within>) {
  await userEvent.type(dialog.getByLabelText(/Full name/), "Neha Rao");
  await userEvent.type(dialog.getByLabelText(/^Mobile/), "9876512345");
  await userEvent.click(dialog.getByRole("combobox", { name: /Source/ }));
  await userEvent.click(await screen.findByRole("option", { name: "Referral" }));
}

describe("Add Client button", () => {
  it("is shown when the server allows it", async () => {
    server.use(signedInAs("Relationship Manager"), access(true), list());
    renderApp("/clients");
    expect(await screen.findByRole("button", { name: "Add Client" })).toBeInTheDocument();
  });

  it.each([[false], [null]])("is not shown when the answer is %s or the check fails", async (answer) => {
    let answered = false;
    server.use(signedInAs("Admin"), list(),
      http.get("*/api/v1/clients/add-access/", () => {
        answered = true;
        return answer === null
          ? HttpResponse.json({ code: "x", message: "no", fields: {} }, { status: 500 })
          : HttpResponse.json({ can_add: answer });
      }));
    const view = renderApp("/clients");
    expect(await screen.findByRole("heading", { level: 1, name: "Clients" })).toBeInTheDocument();
    // absence means something only once the server's answer has arrived and been processed
    await waitFor(() => expect(answered).toBe(true));
    await waitFor(() => expect(view.queryClient.isFetching()).toBe(0));
    expect(screen.queryByRole("button", { name: "Add Client" })).toBeNull();
  });
});

// the form is typed key by key and posts through msw: allow for a slow machine
describe("Add Client form", { timeout: 30000 }, () => {
  it("needs name, mobile and source, then sends them with one idempotency key", async () => {
    const bodies: Record<string, unknown>[] = [];
    server.use(signedInAs("Relationship Manager"), access(true), list(),
      http.post("*/api/v1/clients/intake/", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ id: 31, client_code: "CFS-00031", name: "Neha Rao" }, { status: 201 });
      }));
    const dialog = await openForm();
    const add = dialog.getByRole("button", { name: "Add client" });
    expect(add).toBeDisabled();
    await fill(dialog);
    expect(add).toBeEnabled();
    await userEvent.type(dialog.getByLabelText(/Referral name/), "Mr Jain");
    await userEvent.click(add);
    expect(await dialog.findByText("CFS-00031", {}, { timeout: 8000 })).toBeInTheDocument();
    expect(dialog.getByRole("button", { name: "Open client" })).toBeInTheDocument();
    expect(bodies).toHaveLength(1);
    expect(bodies[0]).toMatchObject({ name: "Neha Rao", mobile: "9876512345", acquisition_source: "REFERRAL", referral_name: "Mr Jain" });
    expect(String(bodies[0].idempotency_key)).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("shows a field error from the server and keeps the form open", async () => {
    server.use(signedInAs("Relationship Manager"), access(true), list(),
      http.post("*/api/v1/clients/intake/", () => HttpResponse.json(
        { code: "validation_error", message: "Fix the highlighted fields.", fields: { mobile: ["Enter a valid mobile number."] } }, { status: 400 })));
    const dialog = await openForm();
    await fill(dialog);
    await userEvent.click(dialog.getByRole("button", { name: "Add client" }));
    expect(await dialog.findByText("Enter a valid mobile number.", {}, { timeout: 8000 })).toBeInTheDocument();
    expect(dialog.getByRole("button", { name: "Add client" })).toBeInTheDocument();
  });

  it("locks the values after an unconfirmed result and retries with the same key", async () => {
    const bodies: Record<string, unknown>[] = [];
    server.use(signedInAs("Relationship Manager"), access(true), list(),
      http.post("*/api/v1/clients/intake/", async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        if (bodies.length === 1) return HttpResponse.json({ code: "error", message: "Server error", fields: {} }, { status: 500 });
        return HttpResponse.json({ id: 31, client_code: "CFS-00031", name: "Neha Rao" }, { status: 200 });
      }));
    const dialog = await openForm();
    await fill(dialog);
    await userEvent.click(dialog.getByRole("button", { name: "Add client" }));
    expect(await dialog.findByText(/couldn't confirm the result/, {}, { timeout: 8000 })).toBeInTheDocument();
    expect(dialog.getByLabelText(/Full name/)).toBeDisabled();
    await userEvent.click(dialog.getByRole("button", { name: "Try again" }));
    expect(await dialog.findByText("CFS-00031", {}, { timeout: 8000 })).toBeInTheDocument();
    expect(bodies).toHaveLength(2);
    expect(bodies[1]).toEqual(bodies[0]);
  });

  it("warns before closing while the outcome is unknown", async () => {
    server.use(signedInAs("Relationship Manager"), access(true), list(),
      http.post("*/api/v1/clients/intake/", () => HttpResponse.json({ code: "error", message: "Server error", fields: {} }, { status: 500 })));
    const dialog = await openForm();
    await fill(dialog);
    await userEvent.click(dialog.getByRole("button", { name: "Add client" }));
    await dialog.findByText(/couldn't confirm the result/, {}, { timeout: 8000 });
    await userEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(await dialog.findByText(/The client may still be saved/, {}, { timeout: 8000 })).toBeInTheDocument();
  });
});
