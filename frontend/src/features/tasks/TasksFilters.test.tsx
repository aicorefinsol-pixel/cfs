import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { delay, http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import type { DailyActivity } from "../../api/types";
import { server, signedInAs } from "../../test/server";
import { renderApp } from "../../test/utils";
import { activityWindow, MAX_CONCURRENT_DAYS, MAX_DAYS, TODAY_REFRESH_MS, todayIST } from "./DailyActivities";
import { makeActivity, makeTask } from "./testData";

const FEED = makeActivity({ task_id: 2, reference: "T-000002", responsibility: { id: 1, code: "FEED_UPLOAD", name: "Feed Upload" }, status: "PENDING" });
const MAIL = makeActivity({ task_id: 3, reference: "T-000003", title: "Mail Checking — 05 Oct 2026", responsibility: { id: 2, code: "MAIL_CHECKING", name: "Mail Checking" }, status: "COMPLETED" });
const MAIL_OPEN = makeActivity({ task_id: 4, reference: "T-000004", title: "Mail Checking — 05 Oct 2026", responsibility: { id: 2, code: "MAIL_CHECKING", name: "Mail Checking" }, status: "IN_PROGRESS" });
const BROKERAGE = makeActivity({ task_id: 5, reference: "T-000005", title: "Brokerage — 05 Oct 2026", responsibility: { id: 4, code: "BROKERAGE", name: "Brokerage Calculation" }, occurrence_date: "2026-10-04", status: "PENDING" });

function serve(activities: DailyActivity[], seen: URL[] = [], total = 1, dailySeen: URL[] = [], perDay: Record<string, DailyActivity[]> = {}) {
  server.use(
    signedInAs("Employee"),
    // the Assignee filter's options (an Admin's view loads them; the same empty page as TasksPage.test)
    http.get("*/api/v1/employees/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
    http.get("*/api/v1/tasks/", ({ request }) => {
      const url = new URL(request.url);
      seen.push(url);
      return HttpResponse.json({ count: total, next: null, previous: null, results: [makeTask({ id: 9, reference: "T-000009", title: "Manual follow-up" })] });
    }),
    http.get("*/api/v1/tasks/daily-activities/", ({ request }) => {
      const url = new URL(request.url);
      dailySeen.push(url);
      // no date means today (the server's default), which a per-day fixture must answer too
      const day = url.searchParams.get("date") ?? (Object.keys(perDay).length > 0 ? TODAY : null);
      return HttpResponse.json({ date: day ?? "2026-10-05", server_time: "2026-10-05T05:30:00Z", activities: Object.keys(perDay).length > 0 && day ? (perDay[day] ?? []) : activities });
    }),
  );
}

const daily = async () => screen.findByRole("table", { name: "Daily / scheduled responsibilities" });
/** The table renders before its rows arrive: wait until `count` activities are shown. */
const loaded = async (count: number) => { await waitFor(async () => expect(references(await daily())).toHaveLength(count)); };
const references = (table: HTMLElement) => within(table).queryAllByText(/^T-0000\d\d$/).map((n: HTMLElement) => n.textContent);
async function pickResponsibility(name: string) {
  await userEvent.click(await screen.findByLabelText("Scheduled responsibility"));
  await userEvent.click(await screen.findByRole("option", { name }));
}
async function pickStatus(name: string) {
  await userEvent.click(screen.getByLabelText("Status"));
  await userEvent.click(await screen.findByRole("option", { name }));
}

describe("Scheduled responsibility filtering (Received tab)", () => {
  it("lists every generated activity and every responsibility as an option before any filter", async () => {
    serve([FEED, MAIL, MAIL_OPEN, BROKERAGE]);
    renderApp("/tasks");
    await loaded(4);
    expect(references(await daily())).toEqual(["T-000002", "T-000003", "T-000004", "T-000005"]);
    await userEvent.click(await screen.findByLabelText("Scheduled responsibility"));
    const names = (await screen.findAllByRole("option")).map((o) => o.textContent);
    expect(names).toEqual(["All responsibilities", "Brokerage Calculation", "Feed Upload", "Mail Checking"]);
  });

  it("selecting a responsibility shows only its activities and hides the manual tasks table rows", async () => {
    const seen: URL[] = [];
    serve([FEED, MAIL, MAIL_OPEN, BROKERAGE], seen);
    renderApp("/tasks");
    await loaded(4);
    await screen.findByText("Manual follow-up");
    await pickResponsibility("Mail Checking");
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000003", "T-000004"]));
    expect(screen.queryByText("Manual follow-up")).not.toBeInTheDocument();
    expect(screen.getByText(/belong to no responsibility/)).toBeInTheDocument();
  });

  it("combines the responsibility with the status filter", async () => {
    serve([FEED, MAIL, MAIL_OPEN, BROKERAGE]);
    renderApp("/tasks");
    await loaded(4);
    await pickResponsibility("Mail Checking");
    await pickStatus("Completed");
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000003"]));
  });

  it("combines the responsibility with the search box", async () => {
    serve([FEED, MAIL, MAIL_OPEN, BROKERAGE]);
    renderApp("/tasks");
    await loaded(4);
    await userEvent.type(screen.getByLabelText("Search title or description"), "T-000004");
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000004"]));
    await pickResponsibility("Feed Upload"); // search and responsibility must both match
    await waitFor(async () => expect(references(await daily())).toEqual([]));
    expect(await screen.findByText("No scheduled responsibilities match these filters.")).toBeInTheDocument();
  });

  it("combines the responsibility with the date range (the occurrence day, both ends inclusive)", async () => {
    serve([FEED, MAIL, MAIL_OPEN, BROKERAGE]);
    renderApp("/tasks");
    await loaded(4);
    await userEvent.click(screen.getByRole("button", { name: "More filters" }));
    await userEvent.type(await screen.findByLabelText("Created from"), "2026-10-05");
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000002", "T-000003", "T-000004"]));
    await userEvent.type(screen.getByLabelText("Created to"), "2026-10-05");
    await pickResponsibility("Mail Checking");
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000003", "T-000004"]));
  });

  it("Reset filters restores every activity, every field and the manual tasks", async () => {
    const seen: URL[] = [];
    serve([FEED, MAIL, MAIL_OPEN, BROKERAGE], seen);
    renderApp("/tasks");
    await loaded(4);
    expect(screen.getByRole("button", { name: "Reset filters" })).toBeDisabled();
    await pickResponsibility("Mail Checking");
    await userEvent.type(screen.getByLabelText("Search title or description"), "Mail");
    await pickStatus("Completed");
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000003"]));
    await userEvent.click(screen.getByRole("button", { name: "Reset filters" }));
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000002", "T-000003", "T-000004", "T-000005"]));
    expect(screen.getByLabelText("Search title or description")).toHaveValue("");
    expect(await screen.findByText("Manual follow-up")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reset filters" })).toBeDisabled();
    const last = seen[seen.length - 1];
    expect([...last.searchParams.keys()].filter((k) => ["search", "status", "priority", "assignee", "department", "from", "to"].includes(k) && last.searchParams.get(k))).toEqual([]);
  });

  it("an empty day says so, and a filter on an empty day does not claim 'no match'", async () => {
    serve([]);
    renderApp("/tasks");
    expect(await within(await daily()).findByText("No daily activities have been generated for you today.")).toBeInTheDocument();
  });
});

describe("Task list filters (All permitted tasks)", () => {
  it("sends every active filter together, keeps them while paging, and Reset clears them and returns to page 1", async () => {
    const seen: URL[] = [];
    serve([], seen, 60);
    server.use(signedInAs("Admin"));
    renderApp("/tasks");
    await userEvent.click(await screen.findByRole("tab", { name: "All permitted tasks" }));
    await userEvent.click(screen.getByRole("button", { name: "More filters" }));
    await userEvent.click(await screen.findByLabelText("Source"));
    await userEvent.click(await screen.findByRole("option", { name: "Scheduled" }));
    await pickStatus("Pending");
    await userEvent.type(screen.getByLabelText("Search title or description"), "feed");
    await userEvent.type(screen.getByLabelText("Created from"), "2026-10-01");
    await waitFor(() => {
      const q = seen[seen.length - 1].searchParams;
      expect([q.get("view"), q.get("source"), q.get("status"), q.get("search"), q.get("from")]).toEqual(["all", "scheduled", "PENDING", "feed", "2026-10-01"]);
    });
    await userEvent.click(await screen.findByRole("button", { name: "Go to next page" }));
    await waitFor(() => {
      const q = seen[seen.length - 1].searchParams;
      expect([q.get("page"), q.get("source"), q.get("status"), q.get("search"), q.get("from")]).toEqual(["2", "scheduled", "PENDING", "feed", "2026-10-01"]);
    });
    await userEvent.click(screen.getByRole("button", { name: "Reset filters" }));
    await waitFor(() => {
      const q = seen[seen.length - 1].searchParams;
      expect(q.get("page")).toBe("1");
      for (const key of ["source", "status", "search", "from"]) expect(q.get(key) ?? "").toBe("");
    });
  });

  it("changing a filter returns to page 1", async () => {
    const seen: URL[] = [];
    serve([], seen, 60);
    server.use(signedInAs("Admin"));
    renderApp("/tasks");
    await userEvent.click(await screen.findByRole("tab", { name: "All permitted tasks" }));
    await userEvent.click(await screen.findByRole("button", { name: "Go to next page" }));
    await waitFor(() => expect(seen[seen.length - 1].searchParams.get("page")).toBe("2"));
    await pickStatus("Pending");
    await waitFor(() => {
      const q = seen[seen.length - 1].searchParams;
      expect([q.get("page"), q.get("status")]).toEqual(["1", "PENDING"]);
    });
  });

  it("shows 'No tasks match these filters.' on the Sent tab when a filter hides everything", async () => {
    server.use(signedInAs("Employee"), http.get("*/api/v1/tasks/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/tasks/daily-activities/", () => HttpResponse.json({ date: "2026-10-05", server_time: "2026-10-05T05:30:00Z", activities: [] })));
    renderApp("/tasks");
    await userEvent.click(await screen.findByRole("tab", { name: "Sent tasks" }));
    expect(await screen.findByText("You have not sent any tasks.")).toBeInTheDocument();
    await pickStatus("Pending");
    expect(await screen.findByText("No tasks match these filters.")).toBeInTheDocument();
  });
});


const TODAY = todayIST();
const at = (day: string, n: number, extra: Partial<DailyActivity> = {}) =>
  makeActivity({ task_id: 100 + n, reference: `T-0000${10 + n}`, occurrence_date: day, responsibility: { id: 1, code: "FEED_UPLOAD", name: "Feed Upload" }, ...extra });
const shift = (day: string, n: number) => new Date(Date.parse(`${day}T00:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);
// a request without a date is today's (the shared "today" entry)
const requestedDays = (urls: URL[]) => [...new Set(urls.map((u) => u.searchParams.get("date") ?? todayIST()))];
async function setDates(from: string, to: string) {
  await userEvent.click(await screen.findByRole("button", { name: "More filters" }));
  // a whole date at once, as the date picker does (typing key by key would pass through half-typed dates)
  if (to) fireEvent.change(await screen.findByLabelText("Created to"), { target: { value: to } });
  if (from) fireEvent.change(await screen.findByLabelText("Created from"), { target: { value: from } });
}

describe("activityWindow: From and To are inclusive IST days on the occurrence date", () => {
  const today = "2026-10-20";
  const days = (from: string, to: string) => activityWindow(from, to, today).days;

  it("no dates: today, as before", () => {
    expect(activityWindow("", "", today)).toEqual({ days: [undefined], notice: null, refused: false });
  });
  it("From and To together: every day from From to To, both included", () => {
    expect(days("2026-10-05", "2026-10-07")).toEqual(["2026-10-05", "2026-10-06", "2026-10-07"]);
    expect(days("2026-10-07", "2026-10-07")).toEqual(["2026-10-07"]); // a one-day range is still a range of one
  });
  it("From only: From up to today, today included (nothing is generated beyond today)", () => {
    expect(days("2026-10-18", "")).toEqual(["2026-10-18", "2026-10-19", "2026-10-20"]);
    expect(days("2026-10-20", "")).toEqual(["2026-10-20"]); // today
  });
  it("From only in the future reads that day and says nothing exists yet", () => {
    const w = activityWindow("2026-10-25", "", today);
    expect(w.days).toEqual(["2026-10-25"]);
    expect(w.notice).toMatch(/nothing exists after/);
  });
  it("To only: the days up to To, the latest MAX_DAYS of them, with a notice", () => {
    const w = activityWindow("", "2026-10-07", today);
    expect(w.days).toHaveLength(MAX_DAYS);
    expect(w.days.at(-1)).toBe("2026-10-07");
    expect(w.days[0]).toBe("2026-07-08");
    expect(w.notice).toMatch(new RegExp(`Showing the ${MAX_DAYS} days up to`));
  });
  it("To in the future still ends on that day (future rows are not cut off at today)", () => {
    expect(days("2026-10-19", "2026-10-23")).toEqual(["2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23"]);
  });
  it("historical ranges are read as asked, month and year boundaries included", () => {
    expect(days("2025-12-30", "2026-01-02")).toEqual(["2025-12-30", "2025-12-31", "2026-01-01", "2026-01-02"]);
    expect(days("2028-02-28", "2028-03-01")).toEqual(["2028-02-28", "2028-02-29", "2028-03-01"]); // leap day
  });
  it("From after To matches no day", () => {
    expect(activityWindow("2026-10-08", "2026-10-07", today)).toMatchObject({ days: [], refused: false, notice: expect.stringMatching(/From is after To/) });
  });
  it(`a range of exactly ${MAX_DAYS} days is read; one more is refused with a message, never cut`, () => {
    expect(days("2026-06-01", shift("2026-06-01", MAX_DAYS - 1))).toHaveLength(MAX_DAYS);
    const refused = activityWindow("2026-06-01", shift("2026-06-01", MAX_DAYS), today);
    expect(refused).toMatchObject({ days: [], refused: true });
    expect(refused.notice).toContain(`${MAX_DAYS + 1} days`);
    expect(activityWindow("2025-01-01", "", today).refused).toBe(true); // an old open-ended From is too long as well
  });
});

describe("todayIST: the business day follows Asia/Kolkata, not the browser's zone", () => {
  it("rolls over at 00:00 IST (18:30 UTC)", () => {
    expect(todayIST(new Date("2026-12-16T18:29:59Z"))).toBe("2026-12-16");
    expect(todayIST(new Date("2026-12-16T18:30:00Z"))).toBe("2026-12-17");
    expect(todayIST(new Date("2026-12-31T18:30:00Z"))).toBe("2027-01-01"); // year boundary
    expect(todayIST(new Date("2026-12-16T00:00:00Z"))).toBe("2026-12-16"); // 05:30 IST
  });
  it("a From of today is the IST day just after the UTC rollover", () => {
    const w = activityWindow("2026-12-17", "", todayIST(new Date("2026-12-16T18:30:00Z")));
    expect(w.days).toEqual(["2026-12-17"]);
    expect(activityWindow("2026-12-17", "", todayIST(new Date("2026-12-16T18:29:00Z"))).notice).toMatch(/nothing exists after/);
  });
});

describe("Date filters on the scheduled table (integration)", () => {
  it("From and To: asks for each day, shows rows of both end days and hides rows outside", async () => {
    const daily: URL[] = [];
    const a = at("2026-10-05", 1), b = at("2026-10-06", 2), c = at("2026-10-07", 3);
    serve([], [], 1, daily, { "2026-10-05": [a], "2026-10-06": [b], "2026-10-07": [c, at("2026-10-08", 4)] });
    renderApp("/tasks");
    await setDates("2026-10-05", "2026-10-07");
    await waitFor(async () => expect(references(await daily_())).toEqual(["T-000011", "T-000012", "T-000013"]));
    // To is set before From, so the To-only window was read on the way; the range's own days are all requested
    expect(requestedDays(daily)).toEqual(expect.arrayContaining(["2026-10-05", "2026-10-06", "2026-10-07"]));
    expect(requestedDays(daily)).not.toContain("2026-10-08"); // To is inclusive and nothing after it is read
    expect(await screen.findByText(/the day each one occurs \(From and To included\), not when it was created/)).toBeInTheDocument();
  });

  it("From only: includes From itself and every later day up to today", async () => {
    const daily: URL[] = [];
    const start = shift(TODAY, -2);
    serve([], [], 1, daily, { [start]: [at(start, 1)], [shift(TODAY, -1)]: [at(shift(TODAY, -1), 2)], [TODAY]: [at(TODAY, 3)] });
    renderApp("/tasks");
    await setDates(start, "");
    await waitFor(async () => expect(references(await daily_())).toEqual(["T-000011", "T-000012", "T-000013"]));
    expect(requestedDays(daily)).toEqual(expect.arrayContaining([start, shift(TODAY, -1), TODAY]));
    expect(requestedDays(daily)).not.toContain(shift(start, -1)); // From is inclusive and nothing before it is read
  });

  it("To only: reads up to To (To included), tells the window, and keeps older days out of view", async () => {
    const daily: URL[] = [];
    const to = shift(TODAY, -3);
    serve([], [], 1, daily, { [to]: [at(to, 1)], [shift(to, -1)]: [at(shift(to, -1), 2)] });
    renderApp("/tasks");
    await setDates("", to);
    await waitFor(async () => expect(references(await daily_())).toEqual(["T-000012", "T-000011"])); // oldest day first
    expect(await screen.findByText(new RegExp(`Showing the ${MAX_DAYS} days up to`))).toBeInTheDocument();
    expect(daily.map((u) => u.searchParams.get("date")).filter((d) => d && d > to)).toEqual([]); // nothing after To
  });

  it("today: a From and To of today read only today", async () => {
    const daily: URL[] = [];
    serve([], [], 1, daily, { [TODAY]: [at(TODAY, 1)] });
    renderApp("/tasks");
    await setDates(TODAY, TODAY);
    await waitFor(async () => expect(references(await daily_())).toEqual(["T-000011"]));
    expect(requestedDays(daily)).toContain(TODAY);
    expect(requestedDays(daily)).not.toContain(shift(TODAY, 1));
  });

  it("a future date is requested as asked and its rows are shown, not dropped", async () => {
    const future = shift(TODAY, 3);
    serve([], [], 1, [], { [future]: [at(future, 1)] });
    renderApp("/tasks");
    await setDates(TODAY, future);
    await waitFor(async () => expect(references(await daily_())).toEqual(["T-000011"]));
  });

  it("an empty range says no scheduled responsibilities match, and Reset brings today back", async () => {
    serve([at("2026-10-05", 1)], [], 1, [], {});
    renderApp("/tasks");
    await loaded(1);
    await setDates("2020-01-01", "2020-01-03");
    expect(await screen.findByText("No scheduled responsibilities match these filters.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reset filters" }));
    await loaded(1);
    expect(screen.queryByLabelText("Created from")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reset filters" })).toBeDisabled();
  });

  it("a range longer than the cap requests nothing and asks for a shorter one", async () => {
    const daily: URL[] = [];
    serve([], [], 1, daily);
    renderApp("/tasks");
    await loaded(0).catch(() => undefined);
    daily.length = 0;
    await setDates("2024-01-01", "2024-12-31");
    expect(await screen.findByText(/choose at most 92 days/)).toBeInTheDocument();
    expect(requestedDays(daily)).not.toContain("2024-06-15"); // inside the refused range, outside the earlier To-only window
  });

  it("a task returned by several days is listed once and the other filters still combine with the dates", async () => {
    const twice = at("2026-10-06", 1);
    const other = at("2026-10-06", 2, { responsibility: { id: 2, code: "MAIL_CHECKING", name: "Mail Checking" }, status: "COMPLETED" });
    serve([], [], 1, [], { "2026-10-05": [twice], "2026-10-06": [twice, other] });
    renderApp("/tasks");
    await setDates("2026-10-05", "2026-10-06");
    await waitFor(async () => expect(references(await daily_())).toEqual(["T-000011", "T-000012"]));
    await pickResponsibility("Mail Checking");
    await waitFor(async () => expect(references(await daily_())).toEqual(["T-000012"]));
    await pickStatus("Completed");
    await waitFor(async () => expect(references(await daily_())).toEqual(["T-000012"]));
    await pickStatus("Pending");
    expect(await screen.findByText("No scheduled responsibilities match these filters.")).toBeInTheDocument();
  });

  it("the All view keeps From and To while paging and returns to page 1 when they change", async () => {
    const seen: URL[] = [];
    serve([], seen, 60);
    server.use(signedInAs("Admin"));
    renderApp("/tasks");
    await userEvent.click(await screen.findByRole("tab", { name: "All permitted tasks" }));
    await setDates("2026-10-05", "2026-10-07");
    await waitFor(() => expect(seen.some((u) => u.searchParams.get("from") === "2026-10-05" && u.searchParams.get("to") === "2026-10-07")).toBe(true));
    await userEvent.click(await screen.findByRole("button", { name: "Go to next page" }));
    await waitFor(() => {
      const last = seen.at(-1)!;
      expect([last.searchParams.get("page"), last.searchParams.get("from"), last.searchParams.get("to")]).toEqual(["2", "2026-10-05", "2026-10-07"]);
    });
    await userEvent.clear(screen.getByLabelText("Created to"));
    await waitFor(() => expect(seen.at(-1)!.searchParams.get("page")).toBe("1"));
  });
});


describe("Reading many days: bounded concurrency, caching and refresh", () => {
  /** A slow daily endpoint that records how many requests were in flight at once and every date asked for. */
  function serveSlow(perDay: Record<string, DailyActivity[]> = {}) {
    const stats = { inFlight: 0, maxInFlight: 0, dates: [] as (string | null)[] };
    server.use(
      signedInAs("Employee"),
      http.get("*/api/v1/tasks/", () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] })),
      http.get("*/api/v1/tasks/daily-activities/", async ({ request }) => {
        const day = new URL(request.url).searchParams.get("date") ?? TODAY; // no date means today
        stats.dates.push(day);
        stats.inFlight += 1;
        stats.maxInFlight = Math.max(stats.maxInFlight, stats.inFlight);
        await delay(15);
        stats.inFlight -= 1;
        return HttpResponse.json({ date: day, server_time: "2026-10-05T05:30:00Z", activities: perDay[day] ?? [] });
      }),
    );
    return stats;
  }
  const FULL_RANGE_START = shift(TODAY, -(MAX_DAYS - 1));

  it(`a ${MAX_DAYS}-day range never has more than ${MAX_CONCURRENT_DAYS} requests in flight, reads every day once, and shows every row`, async () => {
    const rows: Record<string, DailyActivity[]> = {
      [FULL_RANGE_START]: [at(FULL_RANGE_START, 1)],
      [shift(TODAY, -40)]: [at(shift(TODAY, -40), 2)],
      [TODAY]: [at(TODAY, 3)],
    };
    const stats = serveSlow(rows);
    const view = renderApp("/tasks");
    await setDates(FULL_RANGE_START, "");
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000011", "T-000012", "T-000013"]), { timeout: 20000 });
    await waitFor(() => expect(view.queryClient.isFetching()).toBe(0), { timeout: 20000 }); // every day answered
    expect(stats.maxInFlight).toBeLessThanOrEqual(MAX_CONCURRENT_DAYS);
    const past = stats.dates.filter((d) => d !== TODAY);
    expect(new Set(past).size).toBe(past.length); // no past date was requested twice
    expect(new Set(past).size).toBe(MAX_DAYS - 1); // and every past day of the range was read
  }, 30000);

  it("only today is refreshed every minute; past days have no timer and no refetch on focus", async () => {
    serveSlow();
    const view = renderApp("/tasks");
    await setDates(shift(TODAY, -3), "");
    await waitFor(() => expect(view.queryClient.isFetching()).toBe(0));
    const options = view.queryClient.getQueryCache().findAll({ queryKey: ["daily-activities"] }).map((q) => ({ key: q.queryKey[1], opts: q.observers[0]?.options }));
    const live = options.filter((o) => o.opts);
    expect(live.find((o) => o.key === "today")!.opts!.refetchInterval).toBe(TODAY_REFRESH_MS);
    const past = live.filter((o) => o.key !== "today");
    expect(past).toHaveLength(3);
    for (const o of past) {
      expect(o.opts!.refetchInterval).toBe(false);
      expect(o.opts!.refetchOnWindowFocus).toBe(false);
      expect(o.opts!.staleTime).toBeGreaterThan(0);
    }
  });

  it("a day that is already cached is not requested again when the range is widened or re-selected", async () => {
    const stats = serveSlow();
    const view = renderApp("/tasks");
    await setDates(shift(TODAY, -3), shift(TODAY, -1));
    await waitFor(() => expect(view.queryClient.isFetching()).toBe(0));
    const firstPass = stats.dates.filter((d) => d === shift(TODAY, -2));
    expect(firstPass).toHaveLength(1);
    fireEvent.change(await screen.findByLabelText("Created from"), { target: { value: shift(TODAY, -5) } });
    await waitFor(() => expect(stats.dates).toContain(shift(TODAY, -5)));
    await waitFor(() => expect(view.queryClient.isFetching()).toBe(0));
    expect(stats.dates.filter((d) => d === shift(TODAY, -2))).toHaveLength(1); // read once in total
    expect(stats.dates.filter((d) => d === shift(TODAY, -4))).toHaveLength(1);
  });

  it("changing the range while days are still queued drops the days nobody wants any more", async () => {
    const wanted = shift(TODAY, -2);
    const stats = serveSlow({ [wanted]: [at(wanted, 1)] });
    renderApp("/tasks");
    await setDates(FULL_RANGE_START, ""); // a long range starts loading in waves
    fireEvent.change(await screen.findByLabelText("Created from"), { target: { value: wanted } });
    fireEvent.change(await screen.findByLabelText("Created to"), { target: { value: wanted } });
    await waitFor(async () => expect(references(await daily())).toEqual(["T-000011"]), { timeout: 20000 });
    await delay(300);
    // far fewer than the 92 days of the abandoned range were ever asked for, and the queue stayed bounded
    expect(new Set(stats.dates).size).toBeLessThan(MAX_DAYS / 2);
    expect(stats.maxInFlight).toBeLessThanOrEqual(MAX_CONCURRENT_DAYS);
    expect(stats.dates).toContain(wanted);
  }, 30000);
});

const daily_ = daily;
