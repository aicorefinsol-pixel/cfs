import type { QueryClient } from "@tanstack/react-query";
import { useQueryClient } from "@tanstack/react-query";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { anonymous, makeMe, server } from "../test/server";
import { renderApp, renderWithProviders } from "../test/utils";
import { useAuth } from "./AuthProvider";
import { ME_QUERY_KEY } from "./queryClient";

/**
 * A /auth/me/ endpoint whose answers the test releases by hand. `immediate` answers are returned
 * at once (in order); every later request waits until `release()` is called with its response.
 */
function controlledMe(...immediate: Array<() => Response>) {
  let calls = 0;
  let release!: (response: Response) => void;
  const held = new Promise<Response>((resolve) => {
    release = resolve;
  });
  let answered!: () => void;
  const delivered = new Promise<void>((resolve) => {
    answered = resolve;
  });
  server.use(
    http.get("*/api/v1/auth/me/", async () => {
      calls += 1;
      const now = immediate.shift();
      if (now) return now();
      const response = await held;
      answered();
      return response;
    }),
  );
  return { calls: () => calls, release, delivered };
}

/** Lets the stale response reach the query cache and any resulting render happen. */
async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
}

let auth: ReturnType<typeof useAuth>;
let client: QueryClient;

function Probe() {
  auth = useAuth();
  client = useQueryClient();
  return <p data-testid="who">{auth.user?.email ?? "nobody"}</p>;
}

const asha = () => HttpResponse.json(makeMe("Employee"));

describe("AuthProvider: a /me request still in flight cannot undo a sign-in or sign-out", () => {
  it("keeps the new user when the first-load /me answers 401 after login", async () => {
    const me = controlledMe(); // the first-load /me is held open
    server.use(http.post("*/api/v1/auth/login/", asha));
    renderWithProviders(<Probe />);
    await waitFor(() => expect(me.calls()).toBe(1));

    // Not inside act(): login() waits for the provider to render the new user, which act() would
    // hold back until its callback ended.
    let signedIn = false;
    void auth.login("asha@example.com", "Ledger-Sandstone-2026").then(() => {
      signedIn = true;
    });
    await waitFor(() => expect(signedIn).toBe(true)); // resolved while the old /me is still open
    const email = makeMe("Employee").email;
    expect(screen.getByTestId("who")).toHaveTextContent(email);

    me.release(anonymous()); // the stale first-load answer: 401 (signed out)
    await me.delivered;
    await settle();
    expect(screen.getByTestId("who")).toHaveTextContent(email);
    expect(client.getQueryData(ME_QUERY_KEY)).toMatchObject({ email });
  });

  it("keeps the signed-out state when a /me started before logout answers with the old user", async () => {
    const me = controlledMe(asha); // first load: signed in; the next /me is held open
    server.use(http.post("*/api/v1/auth/logout/", () => new HttpResponse(null, { status: 204 })));
    renderWithProviders(<Probe />);
    const email = makeMe("Employee").email;
    await waitFor(() => expect(screen.getByTestId("who")).toHaveTextContent(email));

    void client.refetchQueries({ queryKey: ME_QUERY_KEY }); // a /me request now in flight
    await waitFor(() => expect(me.calls()).toBe(2));

    let signedOut = false;
    void auth.logout().then(() => {
      signedOut = true;
    });
    await waitFor(() => expect(signedOut).toBe(true));
    expect(screen.getByTestId("who")).toHaveTextContent("nobody");

    me.release(asha()); // the stale answer still names the old user
    await me.delivered;
    await settle();
    expect(screen.getByTestId("who")).toHaveTextContent("nobody");
    expect(client.getQueryData(ME_QUERY_KEY)).toBeNull();
  });

  it("stays on the home page when the first-load /me answers 401 after signing in", async () => {
    const me = controlledMe();
    server.use(http.post("*/api/v1/auth/login/", asha));
    renderApp("/login");
    await userEvent.type(await screen.findByLabelText(/email/i), "asha@example.com");
    await userEvent.type(screen.getByLabelText(/password/i), "Ledger-Sandstone-2026");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Welcome, Asha" })).toBeInTheDocument();
    expect(me.calls()).toBe(1);

    me.release(anonymous());
    await me.delivered;
    await settle();
    expect(screen.getByRole("heading", { name: "Welcome, Asha" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign in" })).not.toBeInTheDocument();
  });
});
