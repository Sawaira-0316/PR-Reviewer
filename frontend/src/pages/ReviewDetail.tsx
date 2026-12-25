import { Link, useParams } from "react-router-dom";
import { useRerun, useReview, useVote } from "../api/hooks";
import type { Finding } from "../api/types";
import { Button, Card, ErrorBox, Loading, SeverityBadge, StatusBadge } from "../components/ui";
import { ago, money, number, pullRequestUrl, shortSha } from "../lib/format";

export function ReviewDetailPage() {
  const params = useParams();
  const id = Number(params.id);
  const valid = Number.isInteger(id) && id > 0;
  const review = useReview(id, valid);
  const rerun = useRerun(id);
  const vote = useVote(id);

  if (!valid) return <ErrorBox error={new Error("This review does not exist")} />;
  if (review.isPending) return <Loading what="Loading the review" />;
  if (review.error) return <ErrorBox error={review.error} onRetry={() => void review.refetch()} />;

  const data = review.data;
  const link = pullRequestUrl(data.repo, data.pr_number);
  const busy = data.status === "queued" || data.status === "running";

  // Findings grouped by file, in the order of the file's lines.
  const byFile = new Map<string, Finding[]>();
  for (const finding of data.findings_list) {
    byFile.set(finding.file_path, [...(byFile.get(finding.file_path) ?? []), finding]);
  }

  return (
    <div className="space-y-4">
      <p className="text-sm">
        <Link to="/reviews" className="text-blue-700 hover:underline">
          ← All reviews
        </Link>
      </p>

      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-semibold">
            {data.repo}#{data.pr_number}
          </h1>
          <StatusBadge status={data.status} />
          <span className="font-mono text-xs text-slate-500">
            {shortSha(data.head_sha)} · run {data.run}
          </span>
          {link && (
            <a href={link} target="_blank" rel="noreferrer noopener" className="text-sm text-blue-700 hover:underline">
              Open on GitHub
            </a>
          )}
          <div className="ml-auto">
            <Button disabled={busy || rerun.isPending} onClick={() => rerun.mutate()}>
              Review again
            </Button>
          </div>
        </div>
        <p className="mt-2 text-xs text-slate-500">
          A new review costs tokens and counts towards the monthly limit. The diff itself is not
          stored here: open the pull request on GitHub to see it next to the comments.
        </p>
        {rerun.error && <div className="mt-2"><ErrorBox error={rerun.error} /></div>}
        {rerun.isSuccess && (
          <p role="status" className="mt-2 text-sm text-green-700">
            Queued. This page updates when the review changes.
          </p>
        )}

        <dl className="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <div>
            <dt className="text-slate-500">Cost</dt>
            <dd>{money(data.cost_usd)}</dd>
          </div>
          <div>
            <dt className="text-slate-500">Tokens (in / out)</dt>
            <dd>
              {number(data.tokens_in)} / {number(data.tokens_out)}
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Model</dt>
            <dd>{data.model ?? "none"}</dd>
          </div>
          <div>
            <dt className="text-slate-500">Updated</dt>
            <dd>{ago(data.updated_at)}</dd>
          </div>
        </dl>
      </Card>

      {data.error && (
        <div role="alert" className="rounded border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {data.error}
        </div>
      )}

      {data.summary && (
        <Card>
          <h2 className="mb-1 font-semibold">Summary</h2>
          {/* Text from the model is shown as plain text, never as HTML. */}
          <p className="whitespace-pre-wrap text-sm">{data.summary}</p>
        </Card>
      )}

      <Card>
        <h2 className="mb-3 font-semibold">Findings ({data.findings_list.length})</h2>
        {data.findings_list.length === 0 && (
          <p className="text-sm text-slate-500">No findings for this review.</p>
        )}
        <div className="space-y-5">
          {[...byFile.entries()].map(([file, findings]) => (
            <div key={file}>
              <h3 className="mb-2 font-mono text-sm text-slate-700">{file}</h3>
              <ul className="space-y-3">
                {[...findings]
                  .sort((a, b) => a.line - b.line)
                  .map((finding) => (
                    <li key={finding.id} className="rounded border border-slate-200 p-3">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <SeverityBadge severity={finding.severity} />
                        <span className="text-slate-500">{finding.category}</span>
                        <span className="font-mono text-slate-500">line {finding.line}</span>
                        <span className="text-slate-400">
                          {finding.posted_inline ? "posted as a comment on the line" : "in the review text only"}
                        </span>
                      </div>
                      <p className="mt-2 whitespace-pre-wrap text-sm">{finding.message}</p>
                      {finding.suggestion && (
                        <pre className="mt-2 overflow-x-auto whitespace-pre-wrap rounded bg-slate-100 p-2 text-xs">
                          {finding.suggestion}
                        </pre>
                      )}
                      <div className="mt-2 flex items-center gap-2 text-sm">
                        <Button
                          aria-label="Helpful"
                          aria-pressed={finding.my_vote === 1}
                          className={finding.my_vote === 1 ? "!border-green-500 !bg-green-50" : ""}
                          disabled={vote.isPending}
                          onClick={() => vote.mutate({ findingId: finding.id, vote: 1 })}
                        >
                          👍 {finding.votes_up}
                        </Button>
                        <Button
                          aria-label="Not helpful"
                          aria-pressed={finding.my_vote === -1}
                          className={finding.my_vote === -1 ? "!border-red-500 !bg-red-50" : ""}
                          disabled={vote.isPending}
                          onClick={() => vote.mutate({ findingId: finding.id, vote: -1 })}
                        >
                          👎 {finding.votes_down}
                        </Button>
                      </div>
                    </li>
                  ))}
              </ul>
            </div>
          ))}
        </div>
        {vote.error && <div className="mt-3"><ErrorBox error={vote.error} /></div>}
      </Card>

      {data.notes && (
        <Card>
          <details>
            <summary className="cursor-pointer font-semibold">Files that were not reviewed</summary>
            <pre className="mt-2 whitespace-pre-wrap text-xs text-slate-600">{data.notes}</pre>
          </details>
        </Card>
      )}
    </div>
  );
}
