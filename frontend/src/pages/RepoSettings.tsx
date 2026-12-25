import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { useInstallations, useRepositories, useUpdateRepository } from "../api/hooks";
import type { Installation, Repository, Severity } from "../api/types";
import { Button, Card, ErrorBox, Loading, PageTitle } from "../components/ui";

export const MAX_NOTES = 2000;

/** One path per line; blank lines and spaces around a path are ignored. */
export function parseLines(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

export function RepoSettings() {
  const params = useParams();
  const installationId = Number(params.installationId);
  const repoId = Number(params.repoId);
  const installations = useInstallations();
  const repos = useRepositories(installationId);

  if (installations.error) return <ErrorBox error={installations.error} />;
  if (repos.error) return <ErrorBox error={repos.error} />;
  if (!installations.data || !repos.data) return <Loading />;

  const installation = installations.data.find((i) => i.id === installationId);
  const repo = repos.data.find((r) => r.id === repoId);
  if (!installation || !repo) return <ErrorBox error={new Error("Repository not found")} />;

  return <SettingsForm key={repo.id} installation={installation} repo={repo} />;
}

function SettingsForm({ installation, repo }: { installation: Installation; repo: Repository }) {
  const owner = installation.role === "owner";
  const [enabled, setEnabled] = useState(repo.enabled);
  const [paths, setPaths] = useState(repo.ignore_paths.join("\n"));
  const [severity, setSeverity] = useState<Severity | "">(repo.min_severity ?? "");
  const [notes, setNotes] = useState(repo.custom_instructions);
  const update = useUpdateRepository(installation.id, repo.id);

  function save(event: FormEvent) {
    event.preventDefault();
    update.mutate({
      enabled,
      ignore_paths: parseLines(paths),
      min_severity: severity === "" ? null : severity,
      custom_instructions: notes.trim() === "" ? null : notes.trim(),
    });
  }

  return (
    <div>
      <p className="mb-2 text-sm">
        <Link to="/repos" className="text-blue-700 hover:underline">
          ← Repositories
        </Link>
      </p>
      <PageTitle>{repo.full_name}</PageTitle>
      {!owner && (
        <p className="mb-3 rounded border border-slate-200 bg-slate-100 p-2 text-sm">
          Only the owner of this installation can change these settings.
        </p>
      )}
      <Card>
        <form onSubmit={save} className="space-y-4">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={enabled} disabled={!owner} onChange={(e) => setEnabled(e.target.checked)} />
            Review pull requests in this repository
          </label>

          <div className="text-sm">
            <label htmlFor="ignore-paths" className="mb-1 block font-medium">
              Paths to ignore
            </label>
            <textarea
              id="ignore-paths"
              aria-describedby="ignore-paths-help"
              value={paths}
              onChange={(e) => setPaths(e.target.value)}
              disabled={!owner}
              rows={4}
              className="w-full rounded border border-slate-300 p-2 font-mono text-xs"
              placeholder={"docs/\n*.md"}
            />
            <p id="ignore-paths-help" className="text-xs text-slate-500">
              One per line. A folder ends with a slash (docs/), a file type starts with a star (*.md).
            </p>
          </div>

          <div className="text-sm">
            <label htmlFor="min-severity" className="mb-1 block font-medium">
              Smallest severity to report
            </label>
            <select
              id="min-severity"
              value={severity}
              onChange={(e) => setSeverity(e.target.value as Severity | "")}
              disabled={!owner}
              className="rounded border border-slate-300 px-2 py-1.5"
            >
              <option value="">Default</option>
              <option value="low">low</option>
              <option value="medium">medium</option>
              <option value="high">high</option>
            </select>
          </div>

          <div className="text-sm">
            <label htmlFor="notes" className="mb-1 block font-medium">
              Notes for the reviewer
            </label>
            <textarea
              id="notes"
              aria-describedby="notes-help"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              disabled={!owner}
              maxLength={MAX_NOTES}
              rows={4}
              className="w-full rounded border border-slate-300 p-2 text-sm"
              placeholder="For example: we use SQLAlchemy, please look closely at database queries."
            />
            <p id="notes-help" className="text-xs text-slate-500">
              {notes.length}/{MAX_NOTES}. These are preferences. They cannot switch off the reviewer's rules.
            </p>
          </div>

          {owner && (
            <Button type="submit" variant="primary" disabled={update.isPending}>
              {update.isPending ? "Saving…" : "Save settings"}
            </Button>
          )}
          {update.isSuccess && <p role="status" className="text-sm text-green-700">Saved.</p>}
          {update.error && <ErrorBox error={update.error} />}
        </form>
      </Card>
    </div>
  );
}
