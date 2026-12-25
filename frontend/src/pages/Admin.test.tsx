import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Call } from "../test/utils";
import { loggedIn, mockApi, renderApp } from "../test/utils";

const event = (id: number, overrides = {}) => ({
  id,
  delivery_id: `delivery-${id}`,
  event_type: "pull_request",
  action: "opened",
  installation_id: 4242,
  status: "processed",
  error: null,
  received_at: "2026-12-25T10:00:00Z",
  processed_at: "2026-12-25T10:00:05Z",
  ...overrides,
});

const admin = () => loggedIn({ is_admin: true });

describe("who may open the operator page", () => {
  it("refuses a normal user without asking the server for anything", async () => {
    const fake = mockApi(loggedIn());

    renderApp("/admin");

    expect(await screen.findByRole("alert")).toHaveTextContent("operators of the service only");
    expect(fake.calls.map((c) => c.path)).toEqual(["/api/v1/me"]);
  });
});

describe("webhook events", () => {
  it("lists events with their delivery id, status and error", async () => {
    mockApi([
      ...admin(),
      {
        path: "/api/v1/admin/events",
        body: { items: [event(2, { status: "failed", error: "boom" }), event(1, { event_type: "push", action: null })], next_cursor: null },
      },
    ]);

    renderApp("/admin");

    expect(await screen.findByText("delivery-2")).toBeInTheDocument();
    expect(screen.getByText("pull_request · opened")).toBeInTheDocument();
    expect(screen.getByText("boom")).toBeInTheDocument();
    expect(screen.getByText("push")).toBeInTheDocument();
  });

  it("filters by status and loads more pages", async () => {
    const fake = mockApi([
      ...admin(),
      {
        path: "/api/v1/admin/events",
        body: (call: Call) =>
          call.params.get("cursor")
            ? { items: [event(1)], next_cursor: null }
            : { items: [event(2)], next_cursor: 2 },
      },
    ]);
    renderApp("/admin");
    await screen.findByText("delivery-2");

    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("delivery-1")).toBeInTheDocument();
    expect(fake.to("GET", "/api/v1/admin/events").at(-1)?.params.get("cursor")).toBe("2");

    await userEvent.selectOptions(screen.getByLabelText("Status"), "failed");
    await waitFor(() => {
      expect(fake.to("GET", "/api/v1/admin/events").at(-1)?.params.get("status")).toBe("failed");
    });
  });

  it("shows the payload only when asked, as plain text", async () => {
    const hostile = { title: '<script>window.pwned=1</script>', number: 7 };
    const fake = mockApi([
      ...admin(),
      { path: "/api/v1/admin/events", body: { items: [event(5)], next_cursor: null } },
      { path: "/api/v1/admin/events/5", body: { ...event(5), payload: hostile } },
    ]);
    const { container } = renderApp("/admin");
    await screen.findByText("delivery-5");
    expect(fake.to("GET", "/api/v1/admin/events/5")).toHaveLength(0); // not in the list

    await userEvent.click(screen.getByRole("button", { name: "View event 5" }));

    const payload = await screen.findByLabelText("Event payload");
    expect(JSON.parse(payload.textContent ?? "")).toEqual(hostile);
    expect(container.querySelector("script")).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByLabelText("Event payload")).not.toBeInTheDocument();
  });

  it("replays an event that starts a review and tells the job number", async () => {
    const fake = mockApi([
      ...admin(),
      { path: "/api/v1/admin/events", body: { items: [event(5)], next_cursor: null } },
      { method: "POST", path: "/api/v1/admin/events/5/replay", status: 202, body: { job_id: 77 } },
    ]);
    renderApp("/admin");

    await userEvent.click(await screen.findByRole("button", { name: "Replay event 5" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Queued as job 77");
    expect(fake.to("POST", "/api/v1/admin/events/5/replay")).toHaveLength(1);
  });

  it.each([
    ["a push", { event_type: "push", action: null }],
    ["a closed pull request", { action: "closed" }],
    ["an installation event", { event_type: "installation", action: "created" }],
  ])("offers no replay for %s", async (_name, overrides) => {
    mockApi([...admin(), { path: "/api/v1/admin/events", body: { items: [event(5, overrides)], next_cursor: null } }]);

    renderApp("/admin");

    await screen.findByText("delivery-5");
    expect(screen.queryByRole("button", { name: "Replay event 5" })).not.toBeInTheDocument();
  });

  it("shows the server's reason when a replay is refused", async () => {
    mockApi([
      ...admin(),
      { path: "/api/v1/admin/events", body: { items: [event(5)], next_cursor: null } },
      { method: "POST", path: "/api/v1/admin/events/5/replay", status: 409, body: { detail: "Only pull request events that start a review can be replayed" } },
    ]);
    renderApp("/admin");

    await userEvent.click(await screen.findByRole("button", { name: "Replay event 5" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("can be replayed");
  });

  it("says when there are no events", async () => {
    mockApi([...admin(), { path: "/api/v1/admin/events", body: { items: [], next_cursor: null } }]);

    renderApp("/admin");

    expect(await screen.findByText("No events.")).toBeInTheDocument();
  });
});

describe("dead letters", () => {
  const dead = (id: number) => ({
    id,
    type: "review",
    attempts: 5,
    last_error: "GitHubError: boom",
    created_at: "2026-12-25T10:00:00Z",
    payload: { event_id: 1 },
  });

  async function openDeadTab() {
    await userEvent.click(await screen.findByRole("tab", { name: "Dead letters" }));
  }

  it("lists dead jobs with their last error", async () => {
    mockApi([
      ...admin(),
      { path: "/api/v1/admin/events", body: { items: [], next_cursor: null } },
      { path: "/api/v1/admin/dead-letter", body: [dead(9)] },
    ]);
    renderApp("/admin");

    await openDeadTab();

    const row = (await screen.findByText("#9 review")).closest("tr")!;
    expect(within(row).getByText("5")).toBeInTheDocument();
    expect(within(row).getByText("GitHubError: boom")).toBeInTheDocument();
  });

  it("retries a job and fetches the list again", async () => {
    let retried = false;
    const fake = mockApi([
      ...admin(),
      { path: "/api/v1/admin/events", body: { items: [], next_cursor: null } },
      { path: "/api/v1/admin/dead-letter", body: () => (retried ? [] : [dead(9)]) },
      {
        method: "POST",
        path: "/api/v1/admin/dead-letter/9/retry",
        status: 202,
        body: () => {
          retried = true;
          return { job_id: 9 };
        },
      },
    ]);
    renderApp("/admin");
    await openDeadTab();

    await userEvent.click(await screen.findByRole("button", { name: "Retry job 9" }));

    expect(await screen.findByText(/No dead jobs/)).toBeInTheDocument();
    expect(fake.to("POST", "/api/v1/admin/dead-letter/9/retry")).toHaveLength(1);
  });

  it("shows when a retry is refused", async () => {
    mockApi([
      ...admin(),
      { path: "/api/v1/admin/events", body: { items: [], next_cursor: null } },
      { path: "/api/v1/admin/dead-letter", body: [dead(9)] },
      { method: "POST", path: "/api/v1/admin/dead-letter/9/retry", status: 404, body: { detail: "No dead job with that id" } },
    ]);
    renderApp("/admin");
    await openDeadTab();

    await userEvent.click(await screen.findByRole("button", { name: "Retry job 9" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("No dead job with that id");
  });

  it("marks which tab is open", async () => {
    mockApi([...admin(), { path: "/api/v1/admin/events", body: { items: [], next_cursor: null } }, { path: "/api/v1/admin/dead-letter", body: [] }]);
    renderApp("/admin");
    const events = await screen.findByRole("tab", { name: "Webhook events" });
    expect(events).toHaveAttribute("aria-selected", "true");

    await openDeadTab();

    expect(screen.getByRole("tab", { name: "Dead letters" })).toHaveAttribute("aria-selected", "true");
    expect(events).toHaveAttribute("aria-selected", "false");
  });
});
