import { describe, expect, it } from "vitest";
import { ago, money, number, pullRequestUrl, shortSha } from "./format";

describe("money", () => {
  it.each([
    ["0.000200", "$0.0002"],
    ["0.009900", "$0.0099"], // just under a cent keeps four places
    ["0.010000", "$0.01"],
    ["0.010000", "$0.01"],
    ["1.5", "$1.50"],
    ["12.345", "$12.35"],
    ["0", "$0.00"],
    [0, "$0.00"],
    [null, "unknown"],
    [undefined, "unknown"],
    ["abc", "unknown"],
  ])("shows %j as %s", (input, expected) => {
    expect(money(input)).toBe(expected);
  });
});

describe("ago", () => {
  const now = new Date("2026-12-25T12:00:00Z");
  it.each([
    ["2026-12-25T11:59:50Z", "just now"],
    ["2026-12-25T11:59:00Z", "1 minute ago"],
    ["2026-12-25T11:15:00Z", "45 minutes ago"],
    ["2026-12-25T10:00:00Z", "2 hours ago"],
    ["2026-12-24T12:00:00Z", "1 day ago"],
    ["2026-12-01T12:00:00Z", "24 days ago"],
  ])("%s is %s", (iso, expected) => {
    expect(ago(iso, now)).toBe(expected);
  });

  it("shows nothing for a date it cannot read", () => {
    expect(ago("not a date", now)).toBe("");
  });
});

describe("small helpers", () => {
  it("shortens a commit id", () => {
    expect(shortSha("abc1234def5678")).toBe("abc1234");
  });

  it("groups digits", () => {
    expect(number(1234567)).toBe("1,234,567");
  });
});

describe("pullRequestUrl", () => {
  it("links to the pull request", () => {
    expect(pullRequestUrl("octo/repo", 7)).toBe("https://github.com/octo/repo/pull/7");
  });

  it.each(["octo", "octo/repo/extra", "../x", "a/../b", "octo/re po", "javascript:alert(1)//x"])(
    "builds no link from %j",
    (repo) => {
      expect(pullRequestUrl(repo, 1)).toBeNull();
    },
  );
});
