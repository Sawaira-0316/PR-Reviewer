import { useState } from "react";
import {
  useAdminEvents,
  useDeadLetters,
  useEventDetail,
  useMe,
  useReplay,
  useRetryDead,
} from "../api/hooks";
import { Button, Card, Empty, ErrorBox, Loading, PageTitle } from "../components/ui";
import { ago } from "../lib/format";

const STARTS_A_REVIEW = new Set(["opened", "reopened", "synchronize"]);
const EVENT_STATUSES = ["", "received", "ignored", "processed", "failed"];

export function Admin() {
  const me = useMe();
  const [tab, setTab] = useState<"events" | "dead">("events");

  if (me.isPending) return <Loading />;
  if (!me.data?.is_admin) {
    return (
      <Card>
        <p role="alert">This page is for the operators of the service only.</p>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      <PageTitle>Operator tools</PageTitle>
      <div role="tablist" className="flex gap-2">
        {(["events", "dead"] as const).map((name) => (
          <Button
            key={name}
            role="tab"
            aria-selected={tab === name}
            variant={tab === name ? "primary" : "secondary"}
            onClick={() => setTab(name)}
          >
            {name === "events" ? "Webhook events" : "Dead letters"}
          </Button>
        ))}
      </div>
      {tab === "events" ? <EventsTab /> : <DeadTab />}
    </div>
  );
}

function EventsTab() {
  const [status, setStatus] = useState("");
  const [viewing, setViewing] = useState<number | null>(null);
  const events = useAdminEvents(status);
  const replay = useReplay();
  const items = events.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className="space-y-3">
      <label className="text-sm">
        <span className="mb-1 block text-slate-600">Status</span>
        <select
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          className="rounded border border-slate-300 px-2 py-1.5"
        >
          {EVENT_STATUSES.map((s) => (
            <option key={s} value={s}>
              {s || "All"}
            </option>
          ))}
        </select>
      </label>

      {events.isPending && <Loading what="Loading events" />}
      {events.error && <ErrorBox error={events.error} onRetry={() => void events.refetch()} />}
      {events.data && items.length === 0 && <Empty>No events.</Empty>}
      {replay.isSuccess && (
        <p role="status" className="text-sm text-green-700">
          Queued as job {replay.data.job_id}.
        </p>
      )}
      {replay.error && <ErrorBox error={replay.error} />}

      {items.length > 0 && (
        <Card className="overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-2">Event</th>
                <th className="px-4 py-2">Status</th>
                <th className="px-4 py-2">Received</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody>
              {items.map((event) => (
                <tr key={event.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-4 py-2">
                    {event.event_type}
                    {event.action ? ` · ${event.action}` : ""}
                    <div className="font-mono text-xs text-slate-500">{event.delivery_id}</div>
                  </td>
                  <td className="px-4 py-2">
                    {event.status}
                    {event.error && <div className="text-xs text-red-700">{event.error}</div>}
                  </td>
                  <td className="px-4 py-2 text-slate-500">{ago(event.received_at)}</td>
                  <td className="space-x-2 px-4 py-2 text-right">
                    <Button aria-label={`View event ${event.id}`} onClick={() => setViewing(event.id)}>
                      View
                    </Button>
                    {event.event_type === "pull_request" && event.action && STARTS_A_REVIEW.has(event.action) && (
                      <Button
                        aria-label={`Replay event ${event.id}`}
                        disabled={replay.isPending}
                        onClick={() => replay.mutate(event.id)}
                      >
                        Replay
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      {events.hasNextPage && (
        <Button disabled={events.isFetchingNextPage} onClick={() => void events.fetchNextPage()}>
          Load more
        </Button>
      )}
      {viewing !== null && <EventPayload id={viewing} onClose={() => setViewing(null)} />}
    </div>
  );
}

function EventPayload({ id, onClose }: { id: number; onClose: () => void }) {
  const detail = useEventDetail(id);
  return (
    <Card>
      <div className="mb-2 flex items-center justify-between">
        <h2 className="font-semibold">Event {id}</h2>
        <Button onClick={onClose}>Close</Button>
      </div>
      {detail.isPending && <Loading />}
      {detail.error && <ErrorBox error={detail.error} />}
      {/* The payload can hold anything a stranger typed, so it is shown as plain text. */}
      {detail.data && (
        <pre aria-label="Event payload" className="max-h-96 overflow-auto rounded bg-slate-100 p-2 text-xs">
          {JSON.stringify(detail.data.payload, null, 2)}
        </pre>
      )}
    </Card>
  );
}

function DeadTab() {
  const dead = useDeadLetters();
  const retry = useRetryDead();

  return (
    <div className="space-y-3">
      {dead.isPending && <Loading what="Loading dead jobs" />}
      {dead.error && <ErrorBox error={dead.error} onRetry={() => void dead.refetch()} />}
      {dead.data?.length === 0 && <Empty>No dead jobs. Everything that failed was retried successfully.</Empty>}
      {retry.error && <ErrorBox error={retry.error} />}
      {dead.data && dead.data.length > 0 && (
        <Card className="overflow-x-auto p-0">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-2">Job</th>
                <th className="px-4 py-2">Attempts</th>
                <th className="px-4 py-2">Last error</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody>
              {dead.data.map((job) => (
                <tr key={job.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-4 py-2">
                    #{job.id} {job.type}
                  </td>
                  <td className="px-4 py-2">{job.attempts}</td>
                  <td className="max-w-md px-4 py-2 text-xs text-red-800">{job.last_error ?? "none"}</td>
                  <td className="px-4 py-2 text-right">
                    <Button
                      aria-label={`Retry job ${job.id}`}
                      disabled={retry.isPending}
                      onClick={() => retry.mutate(job.id)}
                    >
                      Retry
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
