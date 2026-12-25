import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { loggedIn, mockApi, renderApp } from "./test/utils";

describe("the login guard", () => {
  it("sends someone who is not logged in to the login page", async () => {
    mockApi([{ path: "/api/v1/me", status: 401, body: { detail: "Not logged in" } }]);

    renderApp("/reviews");

    const link = await screen.findByRole("link", { name: "Log in with GitHub" });
    expect(link).toHaveAttribute("href", "/api/v1/auth/github/login");
  });

  it("guards every page, not only the first", async () => {
    mockApi([{ path: "/api/v1/me", status: 401, body: { detail: "Not logged in" } }]);

    for (const path of ["/repos", "/usage", "/admin", "/reviews/5", "/repos/1/2"]) {
      const { unmount } = renderApp(path);
      expect(await screen.findByRole("link", { name: "Log in with GitHub" })).toBeInTheDocument();
      unmount();
    }
  });

  it("skips the login page for someone who is already in", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/reviews", body: { items: [], next_cursor: null } }]);

    renderApp("/login");

    expect(await screen.findByRole("heading", { name: "Reviews" })).toBeInTheDocument();
  });

  it("unknown addresses end up on the reviews page", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/reviews", body: { items: [], next_cursor: null } }]);

    renderApp("/no/such/page");

    expect(await screen.findByRole("heading", { name: "Reviews" })).toBeInTheDocument();
  });

  it("shows a server problem instead of a login page, and can try again", async () => {
    let failing = true;
    mockApi([
      {
        path: "/api/v1/me",
        status: () => (failing ? 500 : 200),
        body: () => (failing ? { detail: "Database is down" } : { id: 1, login: "alice", is_admin: false, installations: [] }),
      },
      { path: "/api/v1/reviews", body: { items: [], next_cursor: null } },
    ]);

    renderApp("/reviews");

    expect(await screen.findByRole("alert")).toHaveTextContent("Database is down");
    failing = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Reviews" })).toBeInTheDocument();
  });
});

describe("the layout", () => {
  const emptyReviews = { path: "/api/v1/reviews", body: { items: [], next_cursor: null } };

  it("shows who is logged in and the main pages, without the admin page", async () => {
    mockApi([...loggedIn({ login: "alice" }), emptyReviews]);

    renderApp("/reviews");

    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual([
      "Reviews",
      "Repositories",
      "Usage",
    ]);
    expect(screen.getByText("alice")).toBeInTheDocument();
  });

  it("shows the admin page to operators only", async () => {
    mockApi([...loggedIn({ is_admin: true }), emptyReviews]);

    renderApp("/reviews");

    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Admin" })).toBeInTheDocument();
  });

  it("logs out on the server, forgets everything and shows the login page", async () => {
    let out = false;
    const fake = mockApi([
      { path: "/api/v1/me", status: () => (out ? 401 : 200), body: () => (out ? { detail: "Not logged in" } : { id: 1, login: "alice", is_admin: false, installations: [] }) },
      emptyReviews,
      { method: "POST", path: "/api/v1/auth/logout", status: 204 },
    ]);
    renderApp("/reviews");
    await screen.findByText("alice");

    out = true;
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));

    expect(await screen.findByRole("link", { name: "Log in with GitHub" })).toBeInTheDocument();
    expect(fake.to("POST", "/api/v1/auth/logout")).toHaveLength(1);
  });

  it("still leaves when the server cannot be reached during logout", async () => {
    let out = false;
    mockApi([
      { path: "/api/v1/me", status: () => (out ? 401 : 200), body: () => (out ? { detail: "x" } : { id: 1, login: "alice", is_admin: false, installations: [] }) },
      emptyReviews,
      { method: "POST", path: "/api/v1/auth/logout", status: 500, body: { detail: "boom" } },
    ]);
    renderApp("/reviews");
    await screen.findByText("alice");

    out = true;
    await userEvent.click(screen.getByRole("button", { name: "Log out" }));

    await waitFor(() => expect(screen.queryByText("alice")).not.toBeInTheDocument());
  });
});
