import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it } from "vitest";
import type { DailyUsage, UsageSummary } from "../api/types";
import { installation, loggedIn, mockApi, renderApp } from "../test/utils";

const summary = (overrides: Partial<UsageSummary> = {}): UsageSummary => ({
  days: 30,
  reviews: { done: 8, failed: 1, skipped: 1 },
  tokens_in: 12000,
  tokens_out: 2500,
  cost_usd: "0.123400",
  unpriced_reviews: 0,
  spent_this_month_usd: "0.050000",
  thumbs_up: 4,
  thumbs_down: 1,
  ...overrides,
});

const daily: DailyUsage[] = [
  { date: "2026-12-23", reviews: 0, tokens_in: 0, tokens_out: 0, cost_usd: "0" },
  { date: "2026-12-24", reviews: 2, tokens_in: 100, tokens_out: 10, cost_usd: "0.020000" },
  { date: "2026-12-25", reviews: 5, tokens_in: 300, tokens_out: 30, cost_usd: "0.100000" },
];

const routes = (extra = {}) => [
  ...loggedIn(),
  { path: "/api/v1/installations", body: [installation(), installation({ id: 2, account_login: "acme" })] },
  { path: "/api/v1/usage/summary", body: summary(extra) },
  { path: "/api/v1/usage/daily", body: daily },
];

// The page loads its charts library on demand. Load it once before the tests, so that no test
// has to wait for it (on a slow machine that wait was longer than a test is allowed to take).
beforeAll(async () => {
  await import("./Usage");
}, 120_000);

describe("the usage page", () => {
  it("shows the totals", async () => {
    mockApi(routes());

    renderApp("/usage");

    const cost = await screen.findByText("Cost in this period");
    expect(cost.nextElementSibling).toHaveTextContent("$0.12");
    expect(screen.getByText("Spent this month").nextElementSibling).toHaveTextContent("$0.05");
    const reviews = screen.getByText("Reviews", { selector: "p" });
    expect(reviews.nextElementSibling).toHaveTextContent("10");
    expect(reviews.parentElement).toHaveTextContent("8 done, 1 failed, 1 skipped");
    expect(screen.getByText("12,000 / 2,500")).toBeInTheDocument();
    expect(screen.getByText(/👍 4/)).toHaveTextContent("👎 1");
  });

  it("gives the same numbers as a table for screen readers", async () => {
    mockApi(routes());

    renderApp("/usage");

    const table = await screen.findByRole("table", { name: "Daily usage" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => r.textContent)).toEqual(["2026-12-230$0.00", "2026-12-242$0.02", "2026-12-255$0.10"]);
  });

  it("titles both charts", async () => {
    mockApi(routes());

    renderApp("/usage");

    expect(await screen.findByRole("heading", { name: "Cost per day (USD)" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Reviews per day" })).toBeInTheDocument();
  });

  it("is honest about reviews whose price is not known", async () => {
    mockApi(routes({ unpriced_reviews: 2 }));

    renderApp("/usage");

    const tile = (await screen.findByText("Without a known price")).parentElement!;
    expect(tile).toHaveTextContent("2");
    expect(tile).toHaveTextContent("The real cost is higher than shown.");
  });

  it("says nothing about prices when all are known", async () => {
    mockApi(routes());

    renderApp("/usage");

    await screen.findByText("Cost in this period");
    expect(screen.queryByText("Without a known price")).not.toBeInTheDocument();
  });

  it("asks for another period", async () => {
    const fake = mockApi(routes());
    renderApp("/usage");
    await screen.findByText("Cost in this period");
    expect(fake.to("GET", "/api/v1/usage/summary")[0]?.params.get("days")).toBe("30");

    await userEvent.selectOptions(screen.getByLabelText("Period"), "7");

    await waitFor(() => {
      expect(fake.to("GET", "/api/v1/usage/summary").at(-1)?.params.get("days")).toBe("7");
      expect(fake.to("GET", "/api/v1/usage/daily").at(-1)?.params.get("days")).toBe("7");
    });
  });

  it("limits the numbers to one account, and back to all", async () => {
    const fake = mockApi(routes());
    renderApp("/usage");
    await screen.findByText("Cost in this period");
    expect(fake.to("GET", "/api/v1/usage/summary")[0]?.params.has("installation_id")).toBe(false);

    await userEvent.selectOptions(screen.getByLabelText("Account"), "acme");
    await waitFor(() => {
      expect(fake.to("GET", "/api/v1/usage/summary").at(-1)?.params.get("installation_id")).toBe("2");
      expect(fake.to("GET", "/api/v1/usage/daily").at(-1)?.params.get("installation_id")).toBe("2");
    });

    await userEvent.selectOptions(screen.getByLabelText("Account"), "All accounts");
    await waitFor(() => {
      expect(fake.to("GET", "/api/v1/usage/summary").at(-1)?.params.has("installation_id")).toBe(false);
    });
  });

  it("shows an error for the numbers and lets the person try again", async () => {
    let failing = true;
    mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [] },
      { path: "/api/v1/usage/summary", status: () => (failing ? 500 : 200), body: () => (failing ? { detail: "No numbers today" } : summary()) },
      { path: "/api/v1/usage/daily", body: daily },
    ]);
    renderApp("/usage");

    expect(await screen.findByRole("alert")).toHaveTextContent("No numbers today");
    failing = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("Cost in this period")).toBeInTheDocument();
  });
});
