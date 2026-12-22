import { hashKey, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, type ReactNode } from "react";

import { ApiError } from "../api/apiClient";
import { authApi } from "../api/endpoints";
import type { Me } from "../api/types";
import { clearUserScopedQueries, ME_QUERY_KEY as ME_KEY } from "./queryClient";

interface AuthState {
  user: Me | null;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<Me>;
  logout: () => Promise<void>;
  hasPerm: (perm: string) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);
const ME_HASH = hashKey(ME_KEY);

/** How often a signed-in tab re-reads who the user is and what they may do. */
export const ACCESS_RECHECK_MS = 60_000;

/** Everything in the identity that decides what the user may see. */
const accessOf = (me: Me) => JSON.stringify([
  [...(me.roles ?? [])].sort(),
  [...(me.permissions ?? [])].sort(),
  [...(me.department_capabilities ?? [])].sort(),
  [...(me.transaction_verify_buckets ?? [])].sort(),
  !!me.insurance_access,
]);

async function fetchMe(): Promise<Me | null> {
  try {
    return await authApi.me();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null;
    throw error;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  // Sign-in and sign-out update it directly; a 401 anywhere clears it. While signed in it is
  // also re-read every minute and when the tab regains focus, to notice an access change made
  // by someone else. (The server checks access on every request whatever this says.)
  const { data, isLoading } = useQuery({
    queryKey: ME_KEY,
    queryFn: async () => {
      const me = await fetchMe();
      // A re-read that finds the session gone: drop what was loaded for it. (fetchMe turns the
      // 401 into "signed out", so the query cache's own 401 handling does not see it.)
      if (me === null && queryClient.getQueryData<Me | null>(ME_KEY)) clearUserScopedQueries(queryClient);
      return me;
    },
    retry: false,
    staleTime: Infinity,
    refetchInterval: (query) => (query.state.data ? ACCESS_RECHECK_MS : false),
    refetchOnWindowFocus: (query) => (query.state.data ? "always" : false),
  });
  const user = data ?? null;

  // The same person's access changed: throw away everything loaded under the old access and
  // fetch again what is on screen, so nothing is re-shown from the cache.
  const seen = useRef<{ id: number; access: string } | null>(null);
  useEffect(() => {
    const before = seen.current;
    seen.current = user ? { id: user.id, access: accessOf(user) } : null;
    if (before && user && before.id === user.id && before.access !== accessOf(user)) {
      void queryClient.resetQueries({ predicate: (query) => query.queryHash !== ME_HASH });
    }
  }, [user, queryClient]);

  // setQueryData notifies this provider's "me" observer only on TanStack's next notify flush (a
  // setTimeout), so a caller that navigates as soon as login()/logout() resolve would render the
  // next page with the OLD user: the login page bounced back into the app, or the protected
  // routes bounced a fresh sign-in to /login, remounting the page. login()/logout() therefore
  // resolve only once this provider has committed the user now in the cache.
  const committedUser = useRef(user);
  const waiters = useRef<Array<() => void>>([]);
  const releaseWaiters = useCallback(() => {
    const ready = waiters.current;
    waiters.current = [];
    ready.forEach((resolve) => resolve());
  }, []);
  useEffect(() => {
    committedUser.current = user;
    releaseWaiters();
  }, [user, releaseWaiters]);
  useEffect(() => releaseWaiters, [releaseWaiters]); // never leave a caller waiting after unmount
  const untilCommitted = useCallback(
    () =>
      new Promise<void>((resolve) => {
        const settled = () => committedUser.current === (queryClient.getQueryData<Me | null>(ME_KEY) ?? null);
        if (settled()) {
          resolve();
          return;
        }
        // Normally the effect above releases the caller once the new user is rendered. If the
        // cache changes again before that render and ends where the provider already is, no
        // render follows, so the "me" cache entry itself is watched as well.
        const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
          if (event.query.queryHash === ME_HASH && settled()) done();
        });
        function done() {
          unsubscribe();
          waiters.current = waiters.current.filter((waiter) => waiter !== done);
          resolve();
        }
        waiters.current.push(done);
      }),
    [queryClient],
  );

  // A "me" request already in flight (the first load, or a refetch) answers for the session as it
  // was when it STARTED; arriving after a sign-in or sign-out it would overwrite the new state:
  // a first-load 401 would sign the new user out again, a pre-logout answer would restore the old
  // user. It is cancelled (its late answer is then ignored) before the new state is written;
  // cancelQueries resolves only once TanStack has rolled the cancelled fetch back, so that roll
  // back cannot land on top of the new state either.
  const cancelPendingMe = useCallback(
    () => queryClient.cancelQueries({ queryKey: ME_KEY, exact: true }),
    [queryClient],
  );

  const login = useCallback(
    async (email: string, password: string) => {
      const me = await authApi.login(email, password);
      await cancelPendingMe();
      // A different person (or nobody who is known) is signing in: whatever is still cached from
      // an earlier session - an expired one, for instance - must not be shown to this person. The
      // identity query is kept; it is written right below. The same person signing in again
      // keeps their cache.
      if (queryClient.getQueryData<Me | null>(ME_KEY)?.id !== me.id) {
        clearUserScopedQueries(queryClient);
      }
      queryClient.setQueryData(ME_KEY, me);
      await untilCommitted();
      return me;
    },
    [queryClient, cancelPendingMe, untilCommitted],
  );

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } finally {
      await cancelPendingMe();
      // Signed-out state FIRST: setQueryData notifies this provider's own "me" observer, so the
      // login page and protected routes see no user at once. (Calling clear() first removed the
      // query without notifying its observer, so the old user stayed in context and the login
      // page sent the user straight back into the app.) Then drop every other cached query so no
      // data of the previous user survives.
      queryClient.setQueryData(ME_KEY, null);
      clearUserScopedQueries(queryClient);
    }
    await untilCommitted();
  }, [queryClient, cancelPendingMe, untilCommitted]);

  // A role permission, or (N4) a department-derived capability. Gating only: the server re-checks.
  const hasPerm = useCallback(
  (perm: string) => (user?.permissions?.includes(perm) || user?.department_capabilities?.includes(perm)) ?? false,
  [user],
  );

  const value = useMemo(
    () => ({ user, isLoading, login, logout, hasPerm }),
    [user, isLoading, login, logout, hasPerm],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/** Like useAuth, but null outside an AuthProvider (for small label helpers that must never throw). */
export function useOptionalAuth(): AuthState | null {
  return useContext(AuthContext);
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}
