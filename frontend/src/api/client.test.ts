import { describe, expect, it, vi } from "vitest";
import { ApiError, api, detailOf, url } from "./client";
import { mockApi } from "../test/utils";

describe("url", () => {
  it("builds the address and leaves out empty filters", () => {
    expect(url("/reviews", { status: "done", repo: "", cursor: undefined, limit: 20 })).toBe(
      "/api/v1/reviews?status=done&limit=20",
    );
    expect(url("/me")).toBe("/api/v1/me");
  });

  it("escapes what is put in the query", () => {
    expect(url("/reviews", { repo: "a/b&c=d" })).toBe("/api/v1/reviews?repo=a%2Fb%26c%3Dd");
  });
});

describe("detailOf", () => {
  it("reads a plain message", () => {
    expect(detailOf({ detail: "Not logged in" }, "x")).toBe("Not logged in");
  });

  it("joins the list FastAPI sends for bad input and names the field", () => {
    const body = {
      detail: [
        { loc: ["body", "ignore_paths", 0], msg: "Value error, bad path", type: "value_error" },
        { loc: ["body", "min_severity"], msg: "Input should be 'low'", type: "literal_error" },
      ],
    };
    expect(detailOf(body, "x")).toBe(
      "ignore_paths.0: Value error, bad path; min_severity: Input should be 'low'",
    );
  });

  it.each([null, "text", {}, { detail: 5 }, { detail: [] }, { detail: [null, { msg: 3 }] }])(
    "falls back for %j",
    (body) => {
      expect(detailOf(body, "fallback")).toBe("fallback");
    },
  );
});

describe("api", () => {
  it("sends the login cookie and reads the answer", async () => {
    const fake = mockApi([{ path: "/api/v1/me", body: { login: "alice" } }]);

    await expect(api("/me")).resolves.toEqual({ login: "alice" });

    expect(fake.calls[0]).toMatchObject({ method: "GET", credentials: "include" });
  });

  it("sends a body as JSON", async () => {
    const fake = mockApi([{ method: "PATCH", path: "/api/v1/x", body: {} }]);

    await api("/x", { method: "PATCH", body: { enabled: false } });

    expect(fake.calls[0]?.body).toEqual({ enabled: false });
    const init = vi.mocked(fetch).mock.calls[0]?.[1];
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
  });

  it("sends no content type when there is no body", async () => {
    mockApi([{ method: "POST", path: "/api/v1/x", body: {} }]);

    await api("/x", { method: "POST" });

    expect(vi.mocked(fetch).mock.calls[0]?.[1]?.headers).toBeUndefined();
  });

  it("returns nothing for 204", async () => {
    mockApi([{ method: "POST", path: "/api/v1/auth/logout", status: 204 }]);

    await expect(api("/auth/logout", { method: "POST" })).resolves.toBeUndefined();
  });

  it("turns an error answer into an ApiError with the server's words", async () => {
    mockApi([{ path: "/api/v1/me", status: 401, body: { detail: "Not logged in" } }]);

    await expect(api("/me")).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
      message: "Not logged in",
    });
  });

  it("copes with an error answer that is not JSON", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>boom</html>", { status: 502 })));

    await expect(api("/me")).rejects.toMatchObject({ status: 502, message: "Request failed (HTTP 502)" });
  });

  it("says so when the server cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));

    const error = await api("/me").catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 0, message: "Cannot reach the server. Is the API running?" });
  });
});
