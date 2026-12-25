import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { FakeEventSource, loggedIn, mockApi, renderApp, review, type Call } from "../test/utils";

const page = (items = [review()], next_cursor: number | null = null) => ({ items, next_cursor });

describe("the reviews list", () => {
  it("lists reviews with their status, findings, cost and a link", async () => {
    mockApi([
      ...loggedIn(),
      {
        path: "/api/v1/reviews",
        body: page([
          review({ id: 1, pr_number: 7, status: "done", findings: 3, cost_usd: "0.012000" }),
          review({ id: 2, repo: "alice/lib", pr_number: 9, status: "failed", run: 2, cost_usd: null }),
        ]),
      },
    ]);

    renderApp("/reviews");

    const first = await screen.findByRole("link", { name: "alice/app#7" });
    expect(first).toHaveAttribute("href", "/reviews/1");
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]!).getByText("done")).toBeInTheDocument();
    expect(within(rows[0]!).getByText("3")).toBeInTheDocument();
    expect(within(rows[0]!).getByText("$0.01")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("failed")).toBeInTheDocument();
    expect(within(rows[1]!).getByText("unknown")).toBeInTheDocument();
    expect(within(rows[1]!).getByText(/run 2/)).toBeInTheDocument();
  });

  it("says what to do when there are no reviews yet", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/reviews", body: page([]) }]);

    renderApp("/reviews");

    expect(await screen.findByText(/No reviews yet/)).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("shows an error with a way to try again", async () => {
    let failing = true;
    mockApi([
      ...loggedIn(),
      {
        path: "/api/v1/reviews",
        status: () => (failing ? 500 : 200),
        body: () => (failing ? { detail: "Database is down" } : page()),
      },
    ]);
    renderApp("/reviews");

    expect(await screen.findByRole("alert")).toHaveTextContent("Database is down");
    failing = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("link", { name: "alice/app#7" })).toBeInTheDocument();
  });

  it("asks the server for one status when it is chosen", async () => {
    const fake = mockApi([...loggedIn(), { path: "/api/v1/reviews", body: page() }]);
    renderApp("/reviews");
    await screen.findByRole("link", { name: "alice/app#7" });

    await userEvent.selectOptions(screen.getByLabelText("Status"), "failed");

    await waitFor(() => {
      const last = fake.to("GET", "/api/v1/reviews").at(-1);
      expect(last?.params.get("status")).toBe("failed");
    });
  });

  it("filters by repository when the form is sent, not on every key", async () => {
    const fake = mockApi([...loggedIn(), { path: "/api/v1/reviews", body: page() }]);
    renderApp("/reviews");
    await screen.findByRole("link", { name: "alice/app#7" });
    const before = fake.to("GET", "/api/v1/reviews").length;

    await userEvent.type(screen.getByLabelText("Repository"), "  alice/lib ");
    expect(fake.to("GET", "/api/v1/reviews")).toHaveLength(before);
    await userEvent.click(screen.getByRole("button", { name: "Filter" }));

    await waitFor(() => {
      expect(fake.to("GET", "/api/v1/reviews").at(-1)?.params.get("repo")).toBe("alice/lib");
    });
  });

  it("loads the next page with the cursor the server gave", async () => {
    const fake = mockApi([
      ...loggedIn(),
      {
        path: "/api/v1/reviews",
        body: (call: Call) =>
          call.params.get("cursor")
            ? page([review({ id: 1, pr_number: 1 })], null)
            : page([review({ id: 2, pr_number: 2 })], 2),
      },
    ]);
    renderApp("/reviews");
    await screen.findByRole("link", { name: "alice/app#2" });

    await userEvent.click(screen.getByRole("button", { name: "Load more" }));

    expect(await screen.findByRole("link", { name: "alice/app#1" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "alice/app#2" })).toBeInTheDocument();
    expect(fake.to("GET", "/api/v1/reviews").at(-1)?.params.get("cursor")).toBe("2");
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });
});

describe("the live feed", () => {
  it("connects with the login cookie and shows when it is live", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/reviews", body: page() }]);
    renderApp("/reviews");
    await screen.findByRole("link", { name: "alice/app#7" });

    const source = FakeEventSource.instances[0]!;
    expect(source.url).toBe("/api/v1/reviews/stream");
    expect(source.options).toEqual({ withCredentials: true });
    expect(screen.getByText("Connecting…")).toBeInTheDocument();

    source.open();
    expect(await screen.findByText("Live")).toBeInTheDocument();
    source.fail();
    expect(await screen.findByText(/Offline/)).toBeInTheDocument();
  });

  it("fetches again when a review changes, once for a burst of changes", async () => {
    const fake = mockApi([...loggedIn(), { path: "/api/v1/reviews", body: page() }]);
    renderApp("/reviews");
    await screen.findByRole("link", { name: "alice/app#7" });
    const before = fake.to("GET", "/api/v1/reviews").length;

    const source = FakeEventSource.instances[0]!;
    source.emit("review");
    source.emit("review");
    source.emit("review");

    await waitFor(() => expect(fake.to("GET", "/api/v1/reviews")).toHaveLength(before + 1));
  });

  it("shows the new state of a review after the change arrives", async () => {
    let status = "running";
    mockApi([
      ...loggedIn(),
      { path: "/api/v1/reviews", body: () => page([review({ status: status as "running" })]) },
    ]);
    renderApp("/reviews");
    expect(await screen.findByText("running")).toBeInTheDocument();

    status = "done";
    FakeEventSource.instances[0]!.emit("review");

    expect(await screen.findByText("done")).toBeInTheDocument();
  });

  it("closes the connection when the page is left", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/reviews", body: page() }]);
    const view = renderApp("/reviews");
    await screen.findByRole("link", { name: "alice/app#7" });

    view.unmount();

    expect(FakeEventSource.instances.every((s) => s.closed)).toBe(true);
  });

  it("says offline when the browser has no EventSource", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/reviews", body: page() }]);
    // @ts-expect-error: simulate an old browser
    globalThis.EventSource = undefined;

    renderApp("/reviews");

    expect(await screen.findByText(/Offline/)).toBeInTheDocument();
  });
});
