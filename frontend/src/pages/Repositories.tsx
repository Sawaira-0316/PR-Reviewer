import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useInstallations, useRepositories, useUpdateInstallation, useUpdateRepository } from "../api/hooks";
import type { Installation, Repository } from "../api/types";
import { Button, Card, Empty, ErrorBox, Loading, PageTitle } from "../components/ui";
import { money } from "../lib/format";

const MONEY_INPUT = /^\d{1,6}(\.\d{1,2})?$/;

export function Repositories() {
  const installations = useInstallations();

  return (
    <div className="space-y-6">
      <PageTitle>Repositories</PageTitle>
      {installations.isPending && <Loading what="Loading installations" />}
      {installations.error && (
        <ErrorBox error={installations.error} onRetry={() => void installations.refetch()} />
      )}
      {installations.data?.length === 0 && (
        <Empty>
          No installations yet. Install the GitHub App on an account, then log out and log in again:
          the list is read from GitHub when you log in.
        </Empty>
      )}
      {installations.data?.map((installation) => (
        <InstallationCard key={installation.id} installation={installation} />
      ))}
    </div>
  );
}

function InstallationCard({ installation }: { installation: Installation }) {
  const owner = installation.role === "owner";
  const cap = installation.monthly_cost_cap_usd;
  const share = cap && Number(cap) > 0 ? Math.min(100, (Number(installation.spent_this_month_usd) / Number(cap)) * 100) : 0;

  return (
    <Card>
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-lg font-semibold">{installation.account_login}</h2>
        <span className="text-xs text-slate-500">{installation.account_type}</span>
        <span className="rounded bg-slate-100 px-2 py-0.5 text-xs">{installation.role}</span>
        {installation.suspended && (
          <span className="rounded bg-red-100 px-2 py-0.5 text-xs text-red-800">
            suspended or removed: no reviews
          </span>
        )}
      </div>

      <p className="mt-3 text-sm">
        Spent this month: <strong>{money(installation.spent_this_month_usd)}</strong>
        {cap !== null ? <> of a limit of <strong>{money(cap)}</strong></> : <> (no limit set)</>}
      </p>
      {cap !== null && Number(cap) > 0 && (
        <div
          role="progressbar"
          aria-label="Share of the monthly limit used"
          aria-valuenow={Math.round(share)}
          aria-valuemin={0}
          aria-valuemax={100}
          className="mt-1 h-2 w-full max-w-xs overflow-hidden rounded bg-slate-200"
        >
          <div className={`h-full ${share >= 100 ? "bg-red-500" : "bg-blue-500"}`} style={{ width: `${share}%` }} />
        </div>
      )}

      {owner ? (
        <CapForm key={cap ?? "none"} installation={installation} />
      ) : (
        <p className="mt-2 text-xs text-slate-500">Only the owner can change the monthly limit.</p>
      )}

      <RepositoryTable installation={installation} />
    </Card>
  );
}

function CapForm({ installation }: { installation: Installation }) {
  const [value, setValue] = useState(installation.monthly_cost_cap_usd ?? "");
  const [problem, setProblem] = useState<string | null>(null);
  const update = useUpdateInstallation(installation.id);

  function save(event: FormEvent) {
    event.preventDefault();
    const text = value.trim();
    if (!MONEY_INPUT.test(text)) {
      setProblem("Enter an amount in dollars, like 5 or 12.50.");
      return;
    }
    setProblem(null);
    update.mutate(text);
  }

  return (
    <form onSubmit={save} className="mt-3 flex flex-wrap items-end gap-2">
      <label className="text-sm">
        <span className="mb-1 block text-slate-600">Monthly limit (USD)</span>
        <input
          value={value}
          onChange={(e) => setValue(e.target.value)}
          inputMode="decimal"
          className="w-28 rounded border border-slate-300 px-2 py-1.5"
        />
      </label>
      <Button type="submit" variant="primary" disabled={update.isPending}>
        Save limit
      </Button>
      {installation.monthly_cost_cap_usd !== null && (
        <Button disabled={update.isPending} onClick={() => update.mutate(null)}>
          Remove limit
        </Button>
      )}
      {problem && <p role="alert" className="w-full text-sm text-red-700">{problem}</p>}
      {update.error && <div className="w-full"><ErrorBox error={update.error} /></div>}
    </form>
  );
}

function RepositoryTable({ installation }: { installation: Installation }) {
  const repos = useRepositories(installation.id);

  if (repos.isPending) return <div className="mt-4"><Loading what="Loading repositories" /></div>;
  if (repos.error) return <div className="mt-4"><ErrorBox error={repos.error} onRetry={() => void repos.refetch()} /></div>;
  if (repos.data.length === 0) {
    return (
      <p className="mt-4 text-sm text-slate-500">
        No repositories yet. They appear here after the first pull request is reviewed.
      </p>
    );
  }
  return (
    <table className="mt-4 w-full text-left text-sm">
      <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
        <tr>
          <th className="py-2">Repository</th>
          <th className="py-2">Reviews</th>
          <th className="py-2">Settings</th>
        </tr>
      </thead>
      <tbody>
        {repos.data.map((repo) => (
          <RepositoryRow key={repo.id} installation={installation} repo={repo} />
        ))}
      </tbody>
    </table>
  );
}

function RepositoryRow({ installation, repo }: { installation: Installation; repo: Repository }) {
  const owner = installation.role === "owner";
  const update = useUpdateRepository(installation.id, repo.id);
  const extras = [
    repo.ignore_paths.length ? `${repo.ignore_paths.length} ignored path(s)` : null,
    repo.min_severity ? `min. severity ${repo.min_severity}` : null,
    repo.custom_instructions ? "notes for the reviewer" : null,
  ].filter(Boolean);

  return (
    <tr className="border-b border-slate-100 last:border-0">
      <td className="py-2 font-medium">{repo.full_name}</td>
      <td className="py-2">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={repo.enabled}
            disabled={!owner || update.isPending}
            onChange={(e) => update.mutate({ enabled: e.target.checked })}
            aria-label={`Reviews for ${repo.full_name}`}
          />
          <span className="text-xs text-slate-500">{repo.enabled ? "on" : "off"}</span>
        </label>
        {update.error && <ErrorBox error={update.error} />}
      </td>
      <td className="py-2">
        <Link to={`/repos/${installation.id}/${repo.id}`} className="text-blue-700 hover:underline">
          {owner ? "Edit" : "View"}
        </Link>
        {extras.length > 0 && <span className="ml-2 text-xs text-slate-500">{extras.join(" · ")}</span>}
      </td>
    </tr>
  );
}
