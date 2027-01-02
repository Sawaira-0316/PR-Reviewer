import { useState, type ReactNode } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useDailyUsage, useInstallations, useUsageSummary } from "../api/hooks";
import type { DailyUsage } from "../api/types";
import { Card, ErrorBox, Loading, PageTitle } from "../components/ui";
import { money, number } from "../lib/format";

const DAY_CHOICES = [7, 30, 90];

export function Usage() {
  const [days, setDays] = useState(30);
  const [installationId, setInstallationId] = useState<number | undefined>(undefined);
  const installations = useInstallations();
  const filters = { days, installationId };
  const summary = useUsageSummary(filters);
  const daily = useDailyUsage(filters);

  const reviewTotal = Object.values(summary.data?.reviews ?? {}).reduce((a, b) => a + b, 0);

  return (
    <div className="space-y-4">
      <PageTitle>Usage and cost</PageTitle>

      <Card className="flex flex-wrap gap-4">
        <label className="text-sm">
          <span className="mb-1 block text-slate-600">Period</span>
          <select
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="rounded border border-slate-300 px-2 py-1.5"
          >
            {DAY_CHOICES.map((d) => (
              <option key={d} value={d}>
                Last {d} days
              </option>
            ))}
          </select>
        </label>
        <label className="text-sm">
          <span className="mb-1 block text-slate-600">Account</span>
          <select
            value={installationId ?? ""}
            onChange={(e) => setInstallationId(e.target.value ? Number(e.target.value) : undefined)}
            className="rounded border border-slate-300 px-2 py-1.5"
          >
            <option value="">All accounts</option>
            {installations.data?.map((i) => (
              <option key={i.id} value={i.id}>
                {i.account_login}
              </option>
            ))}
          </select>
        </label>
      </Card>

      {summary.isPending && <Loading what="Loading numbers" />}
      {summary.error && <ErrorBox error={summary.error} onRetry={() => void summary.refetch()} />}
      {summary.data && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Tile label="Cost in this period" value={money(summary.data.cost_usd)} />
          <Tile label="Spent this month" value={money(summary.data.spent_this_month_usd)} />
          <Tile label="Reviews" value={number(reviewTotal)} note={statusLine(summary.data.reviews)} />
          <Tile
            label="Tokens (in / out)"
            value={`${number(summary.data.tokens_in)} / ${number(summary.data.tokens_out)}`}
          />
          <Tile
            label="Feedback"
            value={`👍 ${summary.data.thumbs_up}  👎 ${summary.data.thumbs_down}`}
          />
          {summary.data.unpriced_reviews > 0 && (
            <Tile
              label="Without a known price"
              value={String(summary.data.unpriced_reviews)}
              note="The real cost is higher than shown."
            />
          )}
        </div>
      )}

      {daily.isPending && <Loading what="Loading the chart" />}
      {daily.error && <ErrorBox error={daily.error} onRetry={() => void daily.refetch()} />}
      {daily.data && (
        <>
          <Chart title="Cost per day (USD)" rows={daily.data} valueOf={(r) => Number(r.cost_usd)} decimals />
          <Chart title="Reviews per day" rows={daily.data} valueOf={(r) => r.reviews} />
          <DailyTable rows={daily.data} />
        </>
      )}
    </div>
  );
}

function statusLine(reviews: Partial<Record<string, number>>): string {
  return Object.entries(reviews)
    .map(([status, count]) => `${count} ${status}`)
    .join(", ");
}

function Tile({ label, value, note }: { label: string; value: string; note?: string }): ReactNode {
  return (
    <Card>
      <p className="text-xs text-slate-500">{label}</p>
      <p className="mt-1 text-lg font-semibold">{value}</p>
      {note && <p className="mt-1 text-xs text-slate-500">{note}</p>}
    </Card>
  );
}

function Chart({
  title,
  rows,
  valueOf,
  decimals = false,
}: {
  title: string;
  rows: DailyUsage[];
  valueOf: (row: DailyUsage) => number;
  /** Costs are tiny fractions of a dollar, counts are whole numbers. */
  decimals?: boolean;
}) {
  const data = rows.map((row) => ({ date: row.date.slice(5), value: valueOf(row) }));
  return (
    <Card>
      <h2 className="mb-2 font-semibold">{title}</h2>
      <div aria-hidden className="h-56 w-full">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data}>
            <CartesianGrid strokeDasharray="3 3" />
            <XAxis dataKey="date" tick={{ fontSize: 11 }} />
            <YAxis tick={{ fontSize: 11 }} allowDecimals={decimals} />
            <Tooltip />
            <Bar dataKey="value" fill="#334155" />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </Card>
  );
}

/** The same numbers as a table, for screen readers (the chart is only a picture). */
function DailyTable({ rows }: { rows: DailyUsage[] }) {
  return (
    <table className="sr-only">
      <caption>Daily usage</caption>
      <thead>
        <tr>
          <th>Date</th>
          <th>Reviews</th>
          <th>Cost</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.date}>
            <td>{row.date}</td>
            <td>{row.reviews}</td>
            <td>{money(row.cost_usd)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
