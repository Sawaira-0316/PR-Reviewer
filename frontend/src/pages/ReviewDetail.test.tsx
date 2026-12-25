import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { finding, loggedIn, mockApi, renderApp, review, reviewDetail } from "../test/utils";

const detail = (overrides = {}) => ({ path: "/api/v1/reviews/100", body: reviewDetail(overrides) });

describe("a review", () => {
  it("shows the pull request, the numbers and a link to GitHub", async () => {
    mockApi([...loggedIn(), detail({ summary: "Adds an import.", run: 2 })]);

    renderApp("/reviews/100");

    expect(await screen.findByRole("heading", { name: "alice/app#7" })).toBeInTheDocument();
    expect(screen.getByText("abc1234 · run 2")).toBeInTheDocument();
    expect(screen.getByText("Adds an import.")).toBeInTheDocument();
    expect(screen.getByText("$0.0002")).toBeInTheDocument();
    expect(screen.getByText("1,000 / 200")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Open on GitHub" });
    expect(link).toHaveAttribute("href", "https://github.com/alice/app/pull/7");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noreferrer noopener");
  });

  it("groups findings by file and sorts them by line", async () => {
    mockApi([
      ...loggedIn(),
      detail({
        findings_list: [
          finding({ id: 1, file_path: "b.py", line: 9, message: "B nine" }),
          finding({ id: 2, file_path: "a.py", line: 30, message: "A thirty" }),
          finding({ id: 3, file_path: "a.py", line: 4, message: "A four", posted_inline: false }),
        ],
      }),
    ]);

    renderApp("/reviews/100");

    await screen.findByText("Findings (3)");
    const files = screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    expect(files).toEqual(["b.py", "a.py"]);
    const messages = screen.getAllByText(/^[AB] (nine|four|thirty)$/).map((p) => p.textContent);
    expect(messages).toEqual(["B nine", "A four", "A thirty"]);
    expect(screen.getByText("in the review text only")).toBeInTheDocument();
  });

  it("shows text from the model as text, never as HTML", async () => {
    const evil = '<img src=x onerror="window.pwned=1"><script>window.pwned=2</script>';
    mockApi([
      ...loggedIn(),
      detail({ summary: evil, findings_list: [finding({ message: evil, suggestion: evil })] }),
    ]);

    const { container } = renderApp("/reviews/100");

    await screen.findByText("Findings (1)");
    expect(screen.getAllByText(evil).length).toBe(3);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
  });

  it("says when there are no findings, and lists skipped files", async () => {
    mockApi([...loggedIn(), detail({ notes: "uv.lock: lock file" })]);

    renderApp("/reviews/100");

    expect(await screen.findByText("No findings for this review.")).toBeInTheDocument();
    expect(screen.getByText("Files that were not reviewed")).toBeInTheDocument();
    expect(screen.getByText("uv.lock: lock file")).toBeInTheDocument();
  });

  it("shows why a review failed or was skipped", async () => {
    mockApi([...loggedIn(), detail({ status: "skipped", error: "the monthly cost limit was reached" })]);

    renderApp("/reviews/100");

    expect(await screen.findByRole("alert")).toHaveTextContent("the monthly cost limit was reached");
  });

  it("does not build a GitHub link from a strange repository name", async () => {
    mockApi([...loggedIn(), detail({ repo: "not a repo" })]);

    renderApp("/reviews/100");

    await screen.findByRole("heading", { name: "not a repo#7" });
    expect(screen.queryByRole("link", { name: "Open on GitHub" })).not.toBeInTheDocument();
  });

  it.each(["abc", "0", "-3", "1.5"])("does not call the server for the address /reviews/%s", async (id) => {
    const fake = mockApi([...loggedIn()]);

    renderApp(`/reviews/${id}`);

    expect(await screen.findByRole("alert")).toHaveTextContent("does not exist");
    expect(fake.calls.map((c) => c.path)).toEqual(["/api/v1/me"]);
  });

  it("says not found for a review of someone else", async () => {
    mockApi([...loggedIn(), { path: "/api/v1/reviews/100", status: 404, body: { detail: "Review not found" } }]);

    renderApp("/reviews/100");

    expect(await screen.findByRole("alert")).toHaveTextContent("Review not found");
  });
});

describe("thumbs up and down", () => {
  it("sends the vote and shows the new numbers", async () => {
    let votes = 0;
    const fake = mockApi([
      ...loggedIn(),
      {
        path: "/api/v1/reviews/100",
        body: () => reviewDetail({ findings_list: [finding({ votes_up: votes, my_vote: votes ? 1 : null })] }),
      },
      {
        method: "POST",
        path: "/api/v1/findings/1/feedback",
        body: () => {
          votes = 1;
          return { finding_id: 1, vote: 1 };
        },
      },
    ]);
    renderApp("/reviews/100");
    const up = await screen.findByRole("button", { name: "Helpful" });
    expect(up).toHaveAttribute("aria-pressed", "false");

    await userEvent.click(up);

    await waitFor(() => expect(screen.getByRole("button", { name: "Helpful" })).toHaveAttribute("aria-pressed", "true"));
    expect(screen.getByRole("button", { name: "Helpful" })).toHaveTextContent("1");
    expect(fake.to("POST", "/api/v1/findings/1/feedback")[0]?.body).toEqual({ vote: 1 });
  });

  it("sends -1 for thumbs down", async () => {
    const fake = mockApi([
      ...loggedIn(),
      detail({ findings_list: [finding()] }),
      { method: "POST", path: "/api/v1/findings/1/feedback", body: { finding_id: 1, vote: -1 } },
    ]);
    renderApp("/reviews/100");

    await userEvent.click(await screen.findByRole("button", { name: "Not helpful" }));

    await waitFor(() => expect(fake.to("POST", "/api/v1/findings/1/feedback")).toHaveLength(1));
    expect(fake.to("POST", "/api/v1/findings/1/feedback")[0]?.body).toEqual({ vote: -1 });
  });

  it("shows a failed vote", async () => {
    mockApi([
      ...loggedIn(),
      detail({ findings_list: [finding()] }),
      { method: "POST", path: "/api/v1/findings/1/feedback", status: 404, body: { detail: "Finding not found" } },
    ]);
    renderApp("/reviews/100");

    await userEvent.click(await screen.findByRole("button", { name: "Helpful" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Finding not found");
  });
});

describe("reviewing again", () => {
  it("queues a new review and says so", async () => {
    const fake = mockApi([
      ...loggedIn(),
      detail(),
      { method: "POST", path: "/api/v1/reviews/100/rerun", status: 202, body: review({ status: "queued", run: 2 }) },
    ]);
    renderApp("/reviews/100");

    await userEvent.click(await screen.findByRole("button", { name: "Review again" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Queued");
    expect(fake.to("POST", "/api/v1/reviews/100/rerun")).toHaveLength(1);
  });

  it.each(["queued", "running"] as const)("is not offered while the review is %s", async (status) => {
    mockApi([...loggedIn(), detail({ status })]);

    renderApp("/reviews/100");

    expect(await screen.findByRole("button", { name: "Review again" })).toBeDisabled();
  });

  it("shows the server's reason when it refuses", async () => {
    mockApi([
      ...loggedIn(),
      detail(),
      { method: "POST", path: "/api/v1/reviews/100/rerun", status: 409, body: { detail: "This review is still being worked on" } },
    ]);
    renderApp("/reviews/100");

    await userEvent.click(await screen.findByRole("button", { name: "Review again" }));

    const alerts = await screen.findAllByRole("alert");
    expect(alerts.map((a) => a.textContent).join(" ")).toContain("still being worked on");
    expect(within(alerts[0]!).queryByText("Queued")).toBeNull();
  });
});
