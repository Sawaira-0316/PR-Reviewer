/** Money arrives as a string like "0.010000". Show cents, or four places for tiny amounts. */
export function money(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return "unknown";
  const n = Number(value);
  if (!Number.isFinite(n)) return "unknown";
  if (n === 0) return "$0.00";
  return n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toFixed(2)}`;
}

export function number(value: number): string {
  return new Intl.NumberFormat("en-US").format(value);
}

export function shortSha(sha: string): string {
  return sha.slice(0, 7);
}

/** "5 minutes ago". `now` can be given so that tests do not depend on the clock. */
export function ago(iso: string, now: Date = new Date()): string {
  const seconds = Math.round((now.getTime() - new Date(iso).getTime()) / 1000);
  if (!Number.isFinite(seconds)) return "";
  if (seconds < 45) return "just now";
  const units: [number, string][] = [
    [60 * 60 * 24, "day"],
    [60 * 60, "hour"],
    [60, "minute"],
  ];
  for (const [size, name] of units) {
    if (seconds >= size) {
      const count = Math.floor(seconds / size);
      return `${count} ${name}${count === 1 ? "" : "s"} ago`;
    }
  }
  return "just now";
}

const REPO_NAME = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

/** A link to the pull request on GitHub, or null if the name looks odd. */
export function pullRequestUrl(repo: string, number: number): string | null {
  if (!REPO_NAME.test(repo) || repo.includes("..")) return null;
  return `https://github.com/${repo}/pull/${number}`;
}
