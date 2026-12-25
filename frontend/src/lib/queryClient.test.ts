import { describe, expect, it } from "vitest";
import { ApiError } from "../api/client";
import { makeQueryClient, shouldRetry } from "./queryClient";

describe("shouldRetry", () => {
  it.each([400, 401, 403, 404, 409, 422])("does not retry an HTTP %i, waiting cannot fix it", (status) => {
    expect(shouldRetry(0, new ApiError(status, "no"))).toBe(false);
  });

  it.each([500, 502, 503])("retries an HTTP %i twice", (status) => {
    const error = new ApiError(status, "later");
    expect([0, 1, 2, 3].map((failures) => shouldRetry(failures, error))).toEqual([true, true, false, false]);
  });

  it("retries when the server could not be reached", () => {
    expect(shouldRetry(0, new ApiError(0, "unreachable"))).toBe(true);
  });

  it("retries an unknown kind of error, but not forever", () => {
    expect(shouldRetry(1, new Error("odd"))).toBe(true);
    expect(shouldRetry(2, new Error("odd"))).toBe(false);
  });
});

describe("makeQueryClient", () => {
  it("does not refetch just because the window was focused", () => {
    const options = makeQueryClient().getDefaultOptions().queries;
    expect(options?.refetchOnWindowFocus).toBe(false);
    expect(options?.retry).toBe(shouldRetry);
  });
});
