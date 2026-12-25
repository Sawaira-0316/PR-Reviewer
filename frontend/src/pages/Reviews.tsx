import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useReviews } from "../api/hooks";
import type { ReviewStatus } from "../api/types";
import { Button, Card, Empty, ErrorBox, Loading, PageTitle, StatusBadge } from "../components/ui";
import { ago, money, shortSha } from "../lib/format";
import { useLiveReviews, type LiveState } from "../lib/live";

const STATUSES: ReviewStatus[] = ["queued", "running", "done", "failed", "skipped"];

const LIVE_TEXT: Record<LiveState, string> = {
  connecting: "Connecting…",
  live: "Live",
  offline: "Offline: reload the page to try again",
};

export function Reviews() {
  const [status, setStatus] = useState<ReviewStatus | "">("");
  const [repoInput, setRepoInput] = useState("");
  const [repo, setRepo] = useState("");
  const live = useLiveReviews();
  const reviews = useReviews({ status, repo });

  function applyRepo(event: FormEvent) {
    event.preventDefault();
    setRepo(repoInput.trim());
  }

  const items = reviews.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <div>
      <div className="flex items-baseline justify-between">
        <PageTitle>Reviews</PageTitle>
        <p aria-live="polite" className="text-xs text-slate-500">
          <span
            aria-hidden
            className={`mr-1 inline-block h-2 w-2 rounded-full ${live === "live" ? "bg-green-500" : "bg-slate-400"}`}
          />
          {LIVE_TEXT[live]}
        </p>
      </div>

      <Card className="mb-4">
        <form onSubmit={applyRepo} className="flex flex-wrap items-end gap-3">
          <label className="text-sm">
            <span className="mb-1 block text-slate-600">Status</span>
            <select
              value={status}
              onChange={(e) => setStatus(e.target.value as ReviewStatus | "")}
              className="rounded border border-slate-300 px-2 py-1.5"
            >
              <option value="">All</option>
              {STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </label>
          <label className="text-sm">
            <span className="mb-1 block text-slate-600">Repository</span>
            <input
              value={repoInput}
              onChange={(e) => setRepoInput(e.target.value)}
              placeholder="owner/name"
              className="rounded border border-slate-300 px-2 py-1.5"
            />
          </label>
          <Button type="submit" variant="primary">
            Filter
          </Button>
        </form>
      </Card>

      {reviews.isPending && <Loading what="Loading reviews" />}
      {reviews.error && <ErrorBox error={reviews.error} onRetry={() => void reviews.refetch()} />}
      {reviews.data && items.length === 0 && (
        <Empty>
          No reviews yet. Open a pull request in a repository where the App is installed.
        </Empty>
      )}
      {items.length > 0 && (
        <Card className="overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-2">Pull request</th>
                <th className="px-4 py-2">Status</th>
                <th className="px-4 py-2">Findings</th>
                <th className="px-4 py-2">Cost</th>
                <th className="px-4 py-2">Updated</th>
              </tr>
            </thead>
            <tbody>
              {items.map((review) => (
                <tr key={review.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-4 py-2">
                    <Link to={`/reviews/${review.id}`} className="font-medium text-blue-700 hover:underline">
                      {review.repo}#{review.pr_number}
                    </Link>
                    <span className="ml-2 font-mono text-xs text-slate-500">
                      {shortSha(review.head_sha)}
                      {review.run > 1 && ` · run ${review.run}`}
                    </span>
                  </td>
                  <td className="px-4 py-2">
                    <StatusBadge status={review.status} />
                  </td>
                  <td className="px-4 py-2">{review.findings}</td>
                  <td className="px-4 py-2">{money(review.cost_usd)}</td>
                  <td className="px-4 py-2 text-slate-500">{ago(review.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      {reviews.hasNextPage && (
        <Button className="mt-4" disabled={reviews.isFetchingNextPage} onClick={() => void reviews.fetchNextPage()}>
          {reviews.isFetchingNextPage ? "Loading…" : "Load more"}
        </Button>
      )}
    </div>
  );
}
