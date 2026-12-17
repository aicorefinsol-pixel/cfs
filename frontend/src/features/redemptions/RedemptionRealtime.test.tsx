/** Package 9: redemption realtime refresh. Signals carry ids only; each one just makes the visible
 * data refetch over REST, bursts are coalesced, a reconnect refreshes everything once, and with no
 * socket the screens behave exactly as before. */
import { act, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { http, HttpResponse } from "msw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RealtimeProvider } from "../../realtime/RealtimeProvider";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { RedemptionRealtimeRefresh } from "./realtimeRefresh";

class FakeSocket {
  static instances: FakeSocket[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) { FakeSocket.instances.push(this); }
  send() {}
  close() { this.readyState = 3; }
}
const inert = globalThis.WebSocket;
beforeEach(() => { FakeSocket.instances = []; vi.stubGlobal("WebSocket", FakeSocket); });
afterEach(() => { vi.stubGlobal("WebSocket", inert); vi.unstubAllEnvs(); });

const send = (socket: FakeSocket, event: string, data: Record<string, unknown>) =>
  act(() => socket.onmessage?.({ data: JSON.stringify({ type: "event", event, timestamp: "2026-11-20T06:00:00+00:00", data }) }));
const open = () => { const socket = FakeSocket.instances[0]; act(() => socket.onopen?.()); return socket; };

// --- a small harness: real provider, real refresh component, counted queries --------------------

const KEYS = {
  requests: ["redemptions", "requests", {}], request: ["redemptions", "request", 5],
  executions: ["redemptions", "executions", {}], portfolio: ["redemptions", "portfolio-updates", "list", {}],
  card: ["redemptions", "portfolio-updates", "card"], items: ["redemptions", "review-items", 9],
  access: ["redemptions", "access"], flows: ["client-flows", 3, "2026-11-01", "2026-11-20"], bell: ["notifications", "count"],
} as const;
type Counts = Record<keyof typeof KEYS, number>;

function Probe({ name, counts }: { name: keyof typeof KEYS; counts: Counts }) {
  useQuery({ queryKey: KEYS[name], queryFn: async () => { counts[name] += 1; return name; }, staleTime: Infinity });
  return null;
}
function harness() {
  const counts = Object.fromEntries(Object.keys(KEYS).map((k) => [k, 0])) as Counts;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const ui = (
    <QueryClientProvider client={client}>
      <RealtimeProvider>
        <RedemptionRealtimeRefresh />
        {(Object.keys(KEYS) as (keyof typeof KEYS)[]).map((k) => <Probe key={k} name={k} counts={counts} />)}
      </RealtimeProvider>
    </QueryClientProvider>
  );
  render(ui);
  return { counts, client };
}
const settled = (counts: Counts) => waitFor(() => expect(Object.values(counts).every((n) => n >= 1)).toBe(true));

describe("redemption.changed", () => {
  it("refetches requests and executions and the bell, never the portfolio updates or the access check", async () => {
    const { counts } = harness();
    await settled(counts);
    const socket = open();
    send(socket, "redemption.changed", { request: 5, execution: null });
    await waitFor(() => expect(counts.requests).toBe(2));
    expect(counts).toMatchObject({ request: 2, executions: 2, bell: 2, portfolio: 1, card: 1, items: 1, access: 1, flows: 1 });
  });

  it("also refreshes the Client Context / Flow Report when an execution changed", async () => {
    const { counts } = harness();
    await settled(counts);
    const socket = open();
    send(socket, "redemption.changed", { request: 5, execution: 9 });
    await waitFor(() => expect(counts.flows).toBe(2));
    expect(counts.requests).toBe(2);
  });

  it("coalesces a burst into one refetch", async () => {
    const { counts } = harness();
    await settled(counts);
    const socket = open();
    for (let i = 0; i < 5; i += 1) send(socket, "redemption.changed", { request: 5, execution: null });
    await waitFor(() => expect(counts.requests).toBe(2));
    await new Promise((r) => setTimeout(r, 400));
    expect(counts.requests).toBe(2);
  });
});

describe("portfolio_update.changed", () => {
  it("refetches the portfolio updates, the review items, the Action Center card and the bell", async () => {
    const { counts } = harness();
    await settled(counts);
    const socket = open();
    send(socket, "portfolio_update.changed", { obligation: 7 });
    await waitFor(() => expect(counts.portfolio).toBe(2));
    expect(counts).toMatchObject({ card: 2, items: 2, bell: 2, requests: 1, executions: 1, flows: 1, access: 1 });
  });
});

describe("safety and fallback", () => {
  it("ignores unknown events, malformed frames and never stores the payload", async () => {
    const { counts, client } = harness();
    await settled(counts);
    const socket = open();
    send(socket, "overdue_case.opened", { case_id: 5 });
    send(socket, "redemption.changed_elsewhere", { request: 5 });
    act(() => socket.onmessage?.({ data: "not json" }));
    await new Promise((r) => setTimeout(r, 300));
    expect(Object.values(counts).every((n) => n === 1)).toBe(true);
    send(socket, "redemption.changed", { request: 5, execution: null, amount: "9999", client: "Secret Name" });
    await waitFor(() => expect(counts.requests).toBe(2));
    expect(JSON.stringify(client.getQueryCache().getAll().map((q) => q.state.data))).not.toContain("Secret Name");
  });

  it("after a lost connection, refreshes everything once when the socket is back", async () => {
    const { counts } = harness();
    await settled(counts);
    const first = open();
    act(() => first.onclose?.()); // the connection drops: events may be missed
    await waitFor(() => expect(FakeSocket.instances).toHaveLength(2), { timeout: 2900 });
    expect(counts.requests).toBe(1); // nothing refetched while down
    act(() => FakeSocket.instances[1].onopen?.());
    await waitFor(() => expect(counts.requests).toBe(2));
    expect(counts).toMatchObject({ executions: 2, portfolio: 2, card: 2, items: 2, flows: 2, bell: 2, access: 1 });
  });

  it("changes nothing when there is no socket at all", async () => {
    vi.stubGlobal("WebSocket", inert); // the inert stand-in never connects
    const { counts } = harness();
    await settled(counts);
    await new Promise((r) => setTimeout(r, 300));
    expect(Object.values(counts).every((n) => n === 1)).toBe(true);
  });
});

describe("mounted in the app", () => {
  it("makes the visible Redemptions list refetch over REST on a signal, using the one existing socket", async () => {
    let calls = 0;
    server.use(signedInAs("Employee"),
      http.get("*/api/v1/redemptions/access/", () => HttpResponse.json({ can_handle: false, is_rm: true, can_create: true, can_view: true })),
      http.get("*/api/v1/redemptions/requests/", () => { calls += 1; return HttpResponse.json({ count: 0, next: null, previous: null, results: [] }); }));
    renderApp("/redemptions");
    await screen.findByText("There are no redemption requests yet.");
    expect(calls).toBe(1);
    expect(FakeSocket.instances).toHaveLength(1); // no second socket
    const socket = open();
    send(socket, "redemption.changed", { request: 5, execution: null });
    await waitFor(() => expect(calls).toBe(2));
    expect(FakeSocket.instances).toHaveLength(1);
  });
});
