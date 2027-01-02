# Dashboard

React + TypeScript + Vite, TanStack Query for data, Tailwind for styling, Recharts for the usage chart.
It only shows what the API (`/api/v1`) gives it; it holds no secrets.

## Run it

The API must be running (`docker compose up -d --wait`) with `FRONTEND_ORIGIN=http://localhost:5173`
(the default) and the login set up (see `docs/github-app-setup.md`, "Login for the dashboard").

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. In development, Vite sends everything under `/api` to the API on port 8000,
so the browser sees one site and the login cookie works.
To point it at another API (for example a test one), set `API_URL` first: `API_URL=http://localhost:8011 npm run dev`.

## Checks

```powershell
npm run typecheck
npm test
npm run build
```

CI runs the same three.

## Pages

| Address | Page |
|---|---|
| `/login` | Log in with GitHub |
| `/reviews` | Live list of reviews, filters, load more |
| `/reviews/:id` | Findings by file, thumbs up/down, review again |
| `/repos` | Installations: monthly limit, repositories on/off |
| `/repos/:installationId/:repoId` | Ignore paths, minimum severity, notes for the reviewer |
| `/usage` | Cost, tokens, reviews per day |
| `/admin` | Operators only: webhook log, replay, dead letters |

## Rules the code follows

- Text that came from the model or from a pull request is shown as text. There is no `dangerouslySetInnerHTML`.
- The page never reads the login cookie (it is HttpOnly). A 401 from the API sends the person to `/login`.
- Which buttons to show is only a convenience. The API decides what is allowed.
- Links to GitHub are built only from repository names that pass a strict check.
