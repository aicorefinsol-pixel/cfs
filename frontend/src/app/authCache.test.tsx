import type { QueryClient } from "@tanstack/react-query";
import { useQueryClient } from "@tanstack/react-query";
import { screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/apiClient";
import { makeMe, server, signedInAs } from "../test/server";
import { renderWithProviders } from "../test/utils";
import { useAuth } from "./AuthProvider";
import { createQueryClient, ME_QUERY_KEY } from "./queryClient";

/**
 * D-10: nothing cached for one person's session may be shown to the next person to sign in on the
 * same browser. The identity ("me") query is preserved (its owner, AuthProvider, writes it), and a
 * 401 clears the cache once only, so a query that keeps retrying cannot start a loop.
 */

const ACCESS_KEY = ["portfolio-products", "access"];
const LIST_KEY = ["portfolio-products", "list", { page: 1 }];
const unauthenticated = () => new ApiError(401, "not_authenticated", "Sign in to continue.");

function seed(client: QueryClient) {
  client.setQueryData(ACCESS_KEY, { can_manage: true });
  client.setQueryData(LIST_KEY, { count: 1, next: null, previous: null, results: [{ id: 1 }] });
}

describe("the query client: an expired session (401)", () => {
  it("signs the identity out and drops the cached data of that session, keeping the identity query", async () => {
    const client = createQueryClient();
    client.setQueryData(ME_QUERY_KEY, makeMe("Admin"));
    seed(client);

    await expect(
      client.fetchQuery({ queryKey: ["anything"], retry: false, queryFn: () => Promise.reject(unauthenticated()) }),
    ).rejects.toBeInstanceOf(ApiError);

    expect(client.getQueryData(ME_QUERY_KEY)).toBeNull(); // signed out
    expect(client.getQueryCache().find({ queryKey: ME_QUERY_KEY })).toBeDefined(); // not removed
    expect(client.getQueryData(ACCESS_KEY)).toBeUndefined();
    expect(client.getQueryData(LIST_KEY)).toBeUndefined();
  });

  it("clears only once: later 401s while already signed out change nothing (no loop)", async () => {
    const client = createQueryClient();
    client.setQueryData(ME_QUERY_KEY, makeMe("Admin"));
    seed(client);
    const removeQueries = vi.spyOn(client, "removeQueries");
    const expire = () =>
      client
        .fetchQuery({ queryKey: ["anything", Math.random()], retry: false, queryFn: () => Promise.reject(unauthenticated()) })
        .catch(() => undefined);

    await expire();
    expect(removeQueries).toHaveBeenCalledTimes(1);

    client.setQueryData(["after-expiry"], "kept"); // data written after the expiry...
    await expire(); // ...and one more 401 from a query that is still retrying
    expect(removeQueries).toHaveBeenCalledTimes(1);
    expect(client.getQueryData(["after-expiry"])).toBe("kept");
    expect(client.getQueryData(ME_QUERY_KEY)).toBeNull();
  });

  it("leaves the cache and the identity alone for an error that is not a 401", async () => {
    const client = createQueryClient();
    client.setQueryData(ME_QUERY_KEY, makeMe("Admin"));
    seed(client);

    await client
      .fetchQuery({
        queryKey: ["anything"],
        retry: false,
        queryFn: () => Promise.reject(new ApiError(403, "not_allowed", "You may not do that.")),
      })
      .catch(() => undefined);

    expect(client.getQueryData(ME_QUERY_KEY)).toMatchObject({ id: 1 });
    expect(client.getQueryData(ACCESS_KEY)).toEqual({ can_manage: true });
    expect(client.getQueryData(LIST_KEY)).toBeDefined();
  });
});

let auth: ReturnType<typeof useAuth>;
let client: QueryClient;

function Probe() {
  auth = useAuth();
  client = useQueryClient();
  return <p data-testid="who">{auth.user?.email ?? "nobody"}</p>;
}

const asha = () => HttpResponse.json(makeMe("Admin")); // id 1
const hari = () => HttpResponse.json(makeMe("HR", { id: 2, email: "hari@example.com" }));

describe("AuthProvider: signing out and switching accounts", () => {
  it("drops the cached data on logout and keeps the identity query signed out", async () => {
    server.use(signedInAs("Admin"));
    server.use(http.post("*/api/v1/auth/logout/", () => new HttpResponse(null, { status: 204 })));
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("who")).toHaveTextContent("asha@example.com"));
    seed(client);

    let signedOut = false;
    void auth.logout().then(() => {
      signedOut = true;
    });
    await waitFor(() => expect(signedOut).toBe(true));

    expect(client.getQueryData(ME_QUERY_KEY)).toBeNull();
    expect(client.getQueryData(ACCESS_KEY)).toBeUndefined();
    expect(client.getQueryData(LIST_KEY)).toBeUndefined();
  });

  it("shows nothing of an expired session to the different person who signs in next", async () => {
    server.use(signedInAs("Admin"));
    server.use(http.post("*/api/v1/auth/login/", hari));
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("who")).toHaveTextContent("asha@example.com"));
    seed(client);
    client.setQueryData(ME_QUERY_KEY, null); // the session expired; nobody logged out

    let signedIn = false;
    void auth.login("hari@example.com", "Ledger-Sandstone-2026").then(() => {
      signedIn = true;
    });
    await waitFor(() => expect(signedIn).toBe(true));

    expect(screen.getByTestId("who")).toHaveTextContent("hari@example.com");
    expect(client.getQueryData(ME_QUERY_KEY)).toMatchObject({ id: 2 });
    expect(client.getQueryData(ACCESS_KEY)).toBeUndefined();
    expect(client.getQueryData(LIST_KEY)).toBeUndefined();
  });

  it("clears the previous person's data when a different user signs in over a live session", async () => {
    server.use(signedInAs("Admin"));
    server.use(http.post("*/api/v1/auth/login/", hari));
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("who")).toHaveTextContent("asha@example.com"));
    seed(client);

    let signedIn = false;
    void auth.login("hari@example.com", "Ledger-Sandstone-2026").then(() => {
      signedIn = true;
    });
    await waitFor(() => expect(signedIn).toBe(true));

    expect(screen.getByTestId("who")).toHaveTextContent("hari@example.com");
    expect(client.getQueryData(ACCESS_KEY)).toBeUndefined();
  });

  it("keeps the cache when the same person signs in again", async () => {
    server.use(signedInAs("Admin"));
    server.use(http.post("*/api/v1/auth/login/", asha));
    renderWithProviders(<Probe />);
    await waitFor(() => expect(screen.getByTestId("who")).toHaveTextContent("asha@example.com"));
    seed(client);

    let signedIn = false;
    void auth.login("asha@example.com", "Ledger-Sandstone-2026").then(() => {
      signedIn = true;
    });
    await waitFor(() => expect(signedIn).toBe(true));

    expect(client.getQueryData(ACCESS_KEY)).toEqual({ can_manage: true });
    expect(client.getQueryData(ME_QUERY_KEY)).toMatchObject({ id: 1 });
  });
});
