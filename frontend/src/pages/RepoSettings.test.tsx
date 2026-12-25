import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { installation, loggedIn, mockApi, renderApp, repository } from "../test/utils";
import { MAX_NOTES, parseLines } from "./RepoSettings";

describe("parseLines", () => {
  it.each([
    ["docs/\n*.md", ["docs/", "*.md"]],
    ["  docs/  \n\n   \n*.md\n", ["docs/", "*.md"]],
    ["", []],
    ["   \n  ", []],
    ["a b/c", ["a b/c"]],
  ])("%j becomes %j", (text, expected) => {
    expect(parseLines(text)).toEqual(expected);
  });
});

const routes = (role: "owner" | "member" = "owner", repo = repository()) => [
  ...loggedIn(),
  { path: "/api/v1/installations", body: [installation({ role })] },
  { path: "/api/v1/installations/1/repos", body: [repo] },
];

describe("the repository settings page", () => {
  it("shows what is set now", async () => {
    mockApi(routes("owner", repository({ ignore_paths: ["docs/", "*.md"], min_severity: "medium", custom_instructions: "Look at SQL.", enabled: false })));

    renderApp("/repos/1/10");

    expect(await screen.findByRole("heading", { name: "alice/app" })).toBeInTheDocument();
    expect(screen.getByLabelText("Paths to ignore")).toHaveValue("docs/\n*.md");
    expect(screen.getByLabelText("Smallest severity to report")).toHaveValue("medium");
    expect(screen.getByLabelText("Notes for the reviewer")).toHaveValue("Look at SQL.");
    expect(screen.getByRole("checkbox", { name: "Review pull requests in this repository" })).not.toBeChecked();
  });

  it("saves one path per line as a list, and empty notes as nothing", async () => {
    const fake = mockApi([...routes(), { method: "PATCH", path: "/api/v1/repos/10/settings", body: repository() }]);
    renderApp("/repos/1/10");
    const paths = await screen.findByLabelText("Paths to ignore");

    await userEvent.type(paths, "docs/{Enter}  *.md  {Enter}{Enter}");
    await userEvent.selectOptions(screen.getByLabelText("Smallest severity to report"), "high");
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(fake.to("PATCH", "/api/v1/repos/10/settings")[0]?.body).toEqual({
      enabled: true,
      ignore_paths: ["docs/", "*.md"],
      min_severity: "high",
      custom_instructions: null,
    });
  });

  it("sends the notes trimmed, and the default severity as nothing", async () => {
    const fake = mockApi([...routes("owner", repository({ min_severity: "low" })), { method: "PATCH", path: "/api/v1/repos/10/settings", body: repository() }]);
    renderApp("/repos/1/10");

    await userEvent.type(await screen.findByLabelText("Notes for the reviewer"), "  Check auth.  ");
    await userEvent.selectOptions(screen.getByLabelText("Smallest severity to report"), "");
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => expect(fake.to("PATCH", "/api/v1/repos/10/settings")).toHaveLength(1));
    expect(fake.to("PATCH", "/api/v1/repos/10/settings")[0]?.body).toMatchObject({
      min_severity: null,
      custom_instructions: "Check auth.",
    });
  });

  it("can switch reviews off", async () => {
    const fake = mockApi([...routes(), { method: "PATCH", path: "/api/v1/repos/10/settings", body: repository({ enabled: false }) }]);
    renderApp("/repos/1/10");

    await userEvent.click(await screen.findByRole("checkbox", { name: "Review pull requests in this repository" }));
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => expect(fake.to("PATCH", "/api/v1/repos/10/settings")).toHaveLength(1));
    expect(fake.to("PATCH", "/api/v1/repos/10/settings")[0]?.body).toMatchObject({ enabled: false });
  });

  it("shows what the server did not like, field by field", async () => {
    mockApi([
      ...routes(),
      {
        method: "PATCH",
        path: "/api/v1/repos/10/settings",
        status: 422,
        body: { detail: [{ loc: ["body", "ignore_paths"], msg: "Value error, each path must be a short relative folder or file pattern" }] },
      },
    ]);
    renderApp("/repos/1/10");

    await userEvent.type(await screen.findByLabelText("Paths to ignore"), "../etc");
    await userEvent.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("ignore_paths: Value error, each path must be a short relative");
    expect(screen.queryByText("Saved.")).not.toBeInTheDocument();
  });

  it("counts the notes and stops at the limit", async () => {
    mockApi(routes());
    renderApp("/repos/1/10");

    const notes = await screen.findByLabelText("Notes for the reviewer");
    expect(notes).toHaveAttribute("maxlength", String(MAX_NOTES));
    await userEvent.type(notes, "abc");
    expect(screen.getByText(/^3\/2000/)).toBeInTheDocument();
  });

  it("is read-only for a member", async () => {
    mockApi(routes("member"));

    renderApp("/repos/1/10");

    expect(await screen.findByText(/Only the owner of this installation/)).toBeInTheDocument();
    expect(screen.getByLabelText("Paths to ignore")).toBeDisabled();
    expect(screen.getByLabelText("Notes for the reviewer")).toBeDisabled();
    expect(screen.getByLabelText("Smallest severity to report")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save settings" })).not.toBeInTheDocument();
  });

  it("says not found for a repository that is not in the list", async () => {
    mockApi(routes());

    renderApp("/repos/1/999");

    expect(await screen.findByRole("alert")).toHaveTextContent("Repository not found");
  });

  it("shows the server's answer when the installation is not yours", async () => {
    mockApi([
      ...loggedIn(),
      { path: "/api/v1/installations", body: [installation()] },
      { path: "/api/v1/installations/9/repos", status: 404, body: { detail: "Installation not found" } },
    ]);

    renderApp("/repos/9/10");

    expect(await screen.findByRole("alert")).toHaveTextContent("Installation not found");
  });
});
