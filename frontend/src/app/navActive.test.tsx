import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { beforeEach, describe, expect, it } from "vitest";

import { activeNavPath, NAV_ITEMS } from "./navigation";
import { server, signedInAs } from "../test/server";
import { renderApp } from "../test/utils";

// Regression (29 Oct 2026): every nav item whose path prefixed the URL was highlighted, so a child
// page lit up its parent too (/clients/reviews -> "Clients" AND "Portfolio reviews").
describe("activeNavPath", () => {
  it.each([
    ["/", "/"],
    ["/clients", "/clients"],
    ["/clients/42", "/clients"],
    ["/clients/reviews", "/clients/reviews"],
    ["/clients/reviews/", "/clients/reviews"],
    ["/leads", "/leads"],
    ["/leads/import", "/leads/rotation"], // the former Import leads page is now inside Lead Rotation
    ["/overdue-cases", "/overdue-cases"],
    ["/overdue-cases/review", "/overdue-cases/review"],
    ["/overdue-cases/17", null], // unchanged: a case detail page highlights nothing
    ["/tasks/9", "/tasks"],
    ["/nowhere", null],
  ])("%s -> %s", (path, expected) => {
    expect(activeNavPath(path, NAV_ITEMS)).toBe(expected);
  });
});

async function currentItems() {
  const nav = await screen.findByRole("navigation", { name: "Main" });
  await within(nav).findAllByRole("link");
  return within(nav)
    .getAllByRole("link")
    .filter((link) => link.getAttribute("aria-current") === "page")
    .map((link) => link.textContent);
}

describe("sidebar highlights exactly one item", () => {
  const emptyPage = () => HttpResponse.json({ count: 0, next: null, previous: null, results: [] });
  beforeEach(() => {
    server.use(
      http.get("/api/v1/clients/reviews/queue/", emptyPage),
      http.get("/api/v1/overdue-cases/", emptyPage),
    );
  });

  it("Portfolio reviews alone, not Clients as well", async () => {
    server.use(signedInAs("Admin"));
    renderApp("/clients/reviews");
    expect(await currentItems()).toEqual(["Portfolio reviews"]);
  });

  it("Lead Rotation alone (it also covers the import page), not Lead Management as well", async () => {
    server.use(signedInAs("Digital Marketing Executive"));
    renderApp("/leads/import");
    expect(await currentItems()).toEqual(["Lead Rotation"]);
  });

  it("Overdue review queue alone, not My overdue cases as well", async () => {
    server.use(signedInAs("Admin"));
    renderApp("/overdue-cases/review");
    expect(await currentItems()).toEqual(["Overdue review queue"]);
  });

  it("Users alone", async () => {
    server.use(signedInAs("Admin"));
    renderApp("/admin/users");
    expect(await currentItems()).toEqual(["Users"]);
  });
});
