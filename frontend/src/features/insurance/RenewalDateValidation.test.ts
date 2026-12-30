import { describe, expect, it } from "vitest";

import { validateTerm, type TermValues } from "./PolicyFormDialog";

const base: TermValues = {
  policy_number: "POL-1", premium_amount: "24000", premium_frequency: "ANNUAL", sum_insured: "",
  start_date: "2026-04-01", expiry_date: "2027-03-31",
};

describe("renewal date validation", () => {
  it("accepts a blank renewal date (the expiry date is then used)", () => {
    expect(validateTerm(base, { numberRequired: true }).renewal_date).toBeUndefined();
  });
  it("accepts a renewal date on or after the start date", () => {
    expect(validateTerm({ ...base, renewal_date: "2027-03-31" }, { numberRequired: true }).renewal_date).toBeUndefined();
  });
  it("refuses a renewal date before the start date", () => {
    expect(validateTerm({ ...base, renewal_date: "2026-03-31" }, { numberRequired: true }).renewal_date).toMatch(/before the start/);
  });
  it("refuses an impossible date", () => {
    expect(validateTerm({ ...base, renewal_date: "2027-02-30" }, { numberRequired: true }).renewal_date).toBeTruthy();
  });
  it("accepts an ISO renewal start date after an existing January start", async () => {
    const { validateRenewal } = await import("./PolicyDetailPage");
    const values = { ...base, start_date: "2021-06-01", expiry_date: "2022-05-31" };
    expect(validateRenewal(values, "2021-01-06").start_date).toBeUndefined();
  });

  it("rejects an ISO renewal start date equal to the existing start", async () => {
    const { validateRenewal } = await import("./PolicyDetailPage");
    const values = { ...base, start_date: "2021-01-06", expiry_date: "2022-01-05" };
    expect(validateRenewal(values, "2021-01-06").start_date).toMatch(/must start after/);
  });

});
