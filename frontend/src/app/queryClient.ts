import { hashKey, type Query, QueryCache, QueryClient } from "@tanstack/react-query";

import { ApiError, isSummaryUnavailable } from "../api/apiClient";

export const ME_QUERY_KEY = ["auth", "me"];
const ME_HASH = hashKey(ME_QUERY_KEY);

/**
 * Drops everything cached for the previous session EXCEPT the identity ("me") query: in-flight
 * requests are cancelled first (so a late answer of the old user cannot land afterwards) and every
 * other cached query is removed. The identity query is left alone on purpose: its owner
 * (AuthProvider) writes the signed-in / signed-out state itself, and removing it here would remove
 * the observer's query without telling it.
 */
export function clearUserScopedQueries(client: QueryClient) {
  const userScoped = (query: Query) => query.queryHash !== ME_HASH;
  void client.cancelQueries({ predicate: userScoped });
  client.removeQueries({ predicate: userScoped });
}

const isRefusal = (error: unknown): boolean =>
  error instanceof ApiError && (error.status === 403 || error.status === 404);

export function createQueryClient() {
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      onError: (error, query) => {
        // Refused (403) or no longer there for this user (404): whatever was cached for it
        // earlier, before the user's access changed, is dropped so nothing old stays on screen
        // beside the refusal. The identity query is managed by AuthProvider alone.
        if (isRefusal(error) && query.queryHash !== hashKey(ME_QUERY_KEY)) {
          query.setState({ data: undefined, dataUpdatedAt: 0 });
        }
        // Session ended or expired: treat as signed out; routes then redirect to /login. The data
        // cached for that session is dropped too, so the next person to sign in on this browser
        // never sees it. Only the FIRST 401 does this: once the identity is already signed out,
        // further 401s (from queries that are still retrying) change nothing, so there is no loop.
        if (error instanceof ApiError && error.status === 401) {
          if (client.getQueryData(ME_QUERY_KEY) === null) return;
          client.setQueryData(ME_QUERY_KEY, null);
          clearUserScopedQueries(client);
        }
      },
    }),
    defaultOptions: {
      queries: {
        refetchOnWindowFocus: false,
        staleTime: 30_000,
        // 3 is the library default; a withheld summary is a final answer.
        retry: (failures, error) => !isSummaryUnavailable(error) && failures < 3,
      },
    },
  });
  return client;
}
