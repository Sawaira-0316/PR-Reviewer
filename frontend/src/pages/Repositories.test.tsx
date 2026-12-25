import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { installation, loggedIn, mockApi, renderApp, repository } from "../test/utils";

const reposRoute = (id: number, repos = [repository()]) => ({
  path: `/api/v1/installations/${id}/repos`,
  body: repos,
});

describe("the repositories page", () => {
  it("says what to do when there are no installations", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/installations", body: [] }]);

    renderApp("/repos");

    expect(await screen.findByText(/No installations yet/)).toBeInTheDocument();
  });

  it("shows an installation with its spending and its repositories", async () => {
    mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation({ monthly_cost_cap_usd: "5.00", spent_this_month_usd: "1.250000" })] },
      reposRoute(1, [repository({ ignore_paths: ["docs/"], min_severity: "high" })]),
    ]);

    renderApp("/repos");

    expect(await screen.findByRole("heading", { name: "alice" })).toBeInTheDocument();
    expect(screen.getByText("$1.25")).toBeInTheDocument();
    expect(screen.getByText("$5.00")).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "25");
    expect(await screen.findByText("alice/app")).toBeInTheDocument();
    expect(screen.getByText(/1 ignored path\(s\) · min. severity high/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Edit" })).toHaveAttribute("href", "/repos/1/10");
  });

  it("shows a full bar in red when the limit is used up", async () => {
    mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation({ monthly_cost_cap_usd: "1.00", spent_this_month_usd: "3.000000" })] },
      reposRoute(1, []),
    ]);

    renderApp("/repos");

    expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
  });

  it("warns about an installation that is suspended or removed", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/installations", body: [installation({ suspended: true })] }, reposRoute(1, [])]);

    renderApp("/repos");

    expect(await screen.findByText(/suspended or removed/)).toBeInTheDocument();
  });

  it("explains an installation that has no repositories yet", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/installations", body: [installation()] }, reposRoute(1, [])]);

    renderApp("/repos");

    expect(await screen.findByText(/No repositories yet/)).toBeInTheDocument();
  });

  it("keeps two accounts apart", async () => {
    mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation(), installation({ id: 2, account_login: "acme", role: "member" })] },
      reposRoute(1, [repository({ full_name: "alice/app" })]),
      reposRoute(2, [repository({ id: 20, full_name: "acme/site" })]),
    ]);

    renderApp("/repos");

    const acme = (await screen.findByRole("heading", { name: "acme" })).closest("section")!;
    expect(await within(acme).findByText("acme/site")).toBeInTheDocument();
    expect(within(acme).queryByText("alice/app")).not.toBeInTheDocument();
  });
});

describe("the owner", () => {
  it("can switch reviews off for a repository", async () => {
    const fake = mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation()] },
      reposRoute(1),
      { method: "PATCH", path: "/api/v1/repos/10/settings", body: repository({ enabled: false }) },
    ]);
    renderApp("/repos");

    await userEvent.click(await screen.findByRole("checkbox", { name: "Reviews for alice/app" }));

    await waitFor(() => expect(fake.to("PATCH", "/api/v1/repos/10/settings")).toHaveLength(1));
    expect(fake.to("PATCH", "/api/v1/repos/10/settings")[0]?.body).toEqual({ enabled: false });
  });

  it("can set the monthly limit", async () => {
    const fake = mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation()] },
      reposRoute(1),
      { method: "PATCH", path: "/api/v1/installations/1/settings", body: installation({ monthly_cost_cap_usd: "12.50" }) },
    ]);
    renderApp("/repos");

    await userEvent.type(await screen.findByLabelText("Monthly limit (USD)"), "12.50");
    await userEvent.click(screen.getByRole("button", { name: "Save limit" }));

    await waitFor(() => expect(fake.to("PATCH", "/api/v1/installations/1/settings")).toHaveLength(1));
    expect(fake.to("PATCH", "/api/v1/installations/1/settings")[0]?.body).toEqual({ monthly_cost_cap_usd: "12.50" });
  });

  it.each(["", "abc", "-1", "1.234", "1e3", "1,5", "1234567"])("refuses the amount %j before asking the server", async (text) => {
    const fake = mockApi([...loggedIn(), { path: "/api/v1/installations", body: [installation()] }, reposRoute(1)]);
    renderApp("/repos");
    const input = await screen.findByLabelText("Monthly limit (USD)");

    if (text) await userEvent.type(input, text);
    await userEvent.click(screen.getByRole("button", { name: "Save limit" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Enter an amount");
    expect(fake.to("PATCH", "/api/v1/installations/1/settings")).toHaveLength(0);
  });

  it("can remove the limit", async () => {
    const fake = mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation({ monthly_cost_cap_usd: "5.00" })] },
      reposRoute(1),
      { method: "PATCH", path: "/api/v1/installations/1/settings", body: installation() },
    ]);
    renderApp("/repos");

    await userEvent.click(await screen.findByRole("button", { name: "Remove limit" }));

    await waitFor(() => expect(fake.to("PATCH", "/api/v1/installations/1/settings")).toHaveLength(1));
    expect(fake.to("PATCH", "/api/v1/installations/1/settings")[0]?.body).toEqual({ monthly_cost_cap_usd: null });
  });

  it("does not see a button to remove a limit that is not there", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/installations", body: [installation()] }, reposRoute(1)]);

    renderApp("/repos");

    await screen.findByLabelText("Monthly limit (USD)");
    expect(screen.queryByRole("button", { name: "Remove limit" })).not.toBeInTheDocument();
  });

  it("sees the server's reason when saving fails", async () => {
    mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation()] },
      reposRoute(1),
      { method: "PATCH", path: "/api/v1/installations/1/settings", status: 403, body: { detail: "Only the owner of the installation can change this" } },
    ]);
    renderApp("/repos");

    await userEvent.type(await screen.findByLabelText("Monthly limit (USD)"), "5");
    await userEvent.click(screen.getByRole("button", { name: "Save limit" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Only the owner");
  });
});

describe("a plain member", () => {
  it("can look but not change anything", async () => {
    mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation({ role: "member" })] },
      reposRoute(1),
    ]);

    renderApp("/repos");

    expect(await screen.findByText("Only the owner can change the monthly limit.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Monthly limit (USD)")).not.toBeInTheDocument();
    expect(await screen.findByRole("checkbox", { name: "Reviews for alice/app" })).toBeDisabled();
    expect(screen.getByRole("link", { name: "View" })).toBeInTheDocument();
  });
});
