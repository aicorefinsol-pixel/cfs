import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { User } from "../../api/types";

import { server, signedInAs } from "../../test/server";
import { renderWithProviders } from "../../test/utils";
import { UserFormDialog } from "./UserFormDialog";

describe("User dialog (F4)", () => {
  it("shows API field errors next to the right fields", async () => {
    server.use(
      signedInAs("Admin"),
      http.post("*/api/v1/users/", () =>
        HttpResponse.json(
          {
            code: "validation_error",
            message: "Some fields are not valid.",
            fields: { password: ["This password is too common."] },
          },
          { status: 400 },
        ),
      ),
    );
    renderWithProviders(<UserFormDialog open onClose={() => {}} />);
    await userEvent.type(screen.getByLabelText(/email/i), "new@example.com");
    await userEvent.type(screen.getByLabelText(/^password/i), "password");
    await userEvent.click(screen.getByRole("button", { name: "Add user" }));
    expect(await screen.findByText("This password is too common.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows a conflict as a general message", async () => {
    server.use(
      signedInAs("Admin"),
      http.post("*/api/v1/users/", () =>
        HttpResponse.json(
          { code: "email_taken", message: "A user with this email already exists.", fields: {} },
          { status: 409 },
        ),
      ),
    );
    renderWithProviders(<UserFormDialog open onClose={() => {}} />);
    await userEvent.type(screen.getByLabelText(/email/i), "dup@example.com");
    await userEvent.type(screen.getByLabelText(/^password/i), "Ledger-Sandstone-2026");
    await userEvent.click(screen.getByRole("button", { name: "Add user" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
  });

  describe("editing the email (Batch 1)", () => {
    const RAVI: User = {
      id: 7, email: "ravi@example.com", first_name: "Ravi", last_name: "Sharma", full_name: "Ravi Sharma",
      roles: ["Employee"], is_active: true, last_login: null, date_joined: "",
    };

    function serveUpdate(reply: (body: Record<string, unknown>) => Response) {
      const bodies: Record<string, unknown>[] = [];
      server.use(signedInAs("Admin"), http.patch("*/api/v1/users/7/", async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        return reply(body);
      }));
      return bodies;
    }

    it("lets an Admin change the email and sends it with the other fields", async () => {
      let closed = false;
      const bodies = serveUpdate((body) => HttpResponse.json({ ...RAVI, email: String(body.email).toLowerCase() }));
      renderWithProviders(<UserFormDialog open user={RAVI} onClose={() => { closed = true; }} />);
      const email = screen.getByLabelText(/email/i);
      expect(email).toBeEnabled();
      expect(screen.queryByText("Email cannot be changed.")).not.toBeInTheDocument();
      await userEvent.clear(email);
      await userEvent.type(email, " Ravi.Sharma@Example.com ");
      await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
      await waitFor(() => expect(closed).toBe(true));
      expect(bodies).toEqual([{ email: "Ravi.Sharma@Example.com", first_name: "Ravi", last_name: "Sharma", roles: ["Employee"], is_active: true }]);
    });

    it("does not send an unchanged email (any case or spacing)", async () => {
      const bodies = serveUpdate(() => HttpResponse.json(RAVI));
      renderWithProviders(<UserFormDialog open user={RAVI} onClose={() => {}} />);
      const email = screen.getByLabelText(/email/i);
      await userEvent.clear(email);
      await userEvent.type(email, "RAVI@example.com ");
      await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
      await waitFor(() => expect(bodies).toHaveLength(1));
      expect(bodies[0]).not.toHaveProperty("email");
    });

    it("shows a duplicate email under the field and keeps the dialog open", async () => {
      let closed = false;
      serveUpdate(() => HttpResponse.json(
        { code: "email_taken", message: "A user with this email already exists.", fields: { email: ["A user with this email already exists."] } },
        { status: 409 },
      ));
      renderWithProviders(<UserFormDialog open user={RAVI} onClose={() => { closed = true; }} />);
      const email = screen.getByLabelText(/email/i);
      await userEvent.clear(email);
      await userEvent.type(email, "hr.one@example.com");
      await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
      expect(await screen.findByText("A user with this email already exists.")).toBeInTheDocument();
      expect(closed).toBe(false);
    });

    it("shows the protected system account refusal", async () => {
      serveUpdate(() => HttpResponse.json(
        { code: "protected_account", message: "The system account's email cannot be changed.", fields: { email: ["The system account's email cannot be changed."] } },
        { status: 400 },
      ));
      renderWithProviders(<UserFormDialog open user={RAVI} onClose={() => {}} />);
      const email = screen.getByLabelText(/email/i);
      await userEvent.clear(email);
      await userEvent.type(email, "other@example.com");
      await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
      expect(await screen.findByText("The system account's email cannot be changed.")).toBeInTheDocument();
    });

    it("requires an email when editing", async () => {
      const bodies = serveUpdate(() => HttpResponse.json(RAVI));
      renderWithProviders(<UserFormDialog open user={RAVI} onClose={() => {}} />);
      await userEvent.clear(screen.getByLabelText(/email/i));
      await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
      expect(await screen.findByText("Enter an email address.")).toBeInTheDocument();
      expect(bodies).toHaveLength(0);
    });
  });
});
