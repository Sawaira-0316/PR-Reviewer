import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { App } from "../App";
import type {
  Finding,
  Installation,
  Me,
  Repository,
  Review,
  ReviewDetail,
} from "../api/types";

// --- a fake backend ------------------------------------------------------------------------

export interface Call {
  method: string;
  path: string;
  params: URLSearchParams;
  body: unknown;
  credentials: RequestCredentials | undefined;
}

export interface Route {
  method?: string;
  path: string | RegExp;
  status?: number | ((call: Call) => number);
  /** The JSON answer, or a function that makes it from the request. */
  body?: unknown | ((call: Call) => unknown);
}

export const unmatchedCalls: string[] = [];

export interface FakeApi {
  calls: Call[];
  /** The calls made to one route, in order. */
  to(method: string, path: string | RegExp): Call[];
}

/** Replace `fetch` with answers from `routes`. Anything else is recorded as a mistake. */
export function mockApi(routes: Route[]): FakeApi {
  const calls: Call[] = [];
  const fake = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const call: Call = {
      method: init?.method ?? "GET",
      path: url.pathname,
      params: url.searchParams,
      body: typeof init?.body === "string" ? JSON.parse(init.body) : undefined,
      credentials: init?.credentials,
    };
    calls.push(call);
    const route = routes.find(
      (r) =>
        (r.method ?? "GET") === call.method &&
        (typeof r.path === "string" ? r.path === call.path : r.path.test(call.path)),
    );
    if (!route) {
      unmatchedCalls.push(`${call.method} ${call.path}`);
      return new Response(JSON.stringify({ detail: "not mocked" }), { status: 599 });
    }
    const status = typeof route.status === "function" ? route.status(call) : (route.status ?? 200);
    if (status === 204) return new Response(null, { status });
    const body = typeof route.body === "function" ? route.body(call) : route.body;
    return new Response(JSON.stringify(body ?? {}), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fake);
  return {
    calls,
    to: (method, path) =>
      calls.filter(
        (c) => c.method === method && (typeof path === "string" ? c.path === path : path.test(c.path)),
      ),
  };
}

// --- a fake EventSource --------------------------------------------------------------------

export class FakeEventSource {
  static instances: FakeEventSource[] = [];
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  private listeners = new Map<string, (() => void)[]>();

  constructor(
    public url: string,
    public options?: { withCredentials?: boolean },
  ) {
    FakeEventSource.instances.push(this);
  }

  addEventListener(name: string, listener: () => void) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), listener]);
  }

  close() {
    this.closed = true;
  }

  // helpers for tests
  open() {
    this.onopen?.();
  }
  fail() {
    this.onerror?.();
  }
  emit(name: string) {
    for (const listener of this.listeners.get(name) ?? []) listener();
  }
}

// --- rendering -----------------------------------------------------------------------------

export function renderApp(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0 } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

// --- sample data ---------------------------------------------------------------------------

export const me = (overrides: Partial<Me> = {}): Me => ({
  id: 1,
  login: "alice",
  avatar_url: null,
  is_admin: false,
  installations: [],
  ...overrides,
});

export const installation = (overrides: Partial<Installation> = {}): Installation => ({
  id: 1,
  github_installation_id: 7001,
  account_login: "alice",
  account_type: "User",
  role: "owner",
  monthly_cost_cap_usd: null,
  spent_this_month_usd: "0.500000",
  suspended: false,
  ...overrides,
});

export const repository = (overrides: Partial<Repository> = {}): Repository => ({
  id: 10,
  full_name: "alice/app",
  enabled: true,
  ignore_paths: [],
  min_severity: null,
  custom_instructions: "",
  ...overrides,
});

export const review = (overrides: Partial<Review> = {}): Review => ({
  id: 100,
  repo: "alice/app",
  pr_number: 7,
  head_sha: "abc1234def5678abc1234def5678abc1234def56",
  run: 1,
  status: "done",
  error: null,
  summary: null,
  model: "claude-haiku-5-5",
  tokens_in: 1000,
  tokens_out: 200,
  cost_usd: "0.000200",
  findings: 0,
  created_at: "2026-12-25T10:00:00Z",
  updated_at: "2026-12-25T10:00:00Z",
  finished_at: "2026-12-25T10:00:30Z",
  ...overrides,
});

export const finding = (overrides: Partial<Finding> = {}): Finding => ({
  id: 1,
  file_path: "app/a.py",
  line: 2,
  severity: "high",
  category: "security",
  message: "Do not import evil.",
  suggestion: null,
  posted_inline: true,
  votes_up: 0,
  votes_down: 0,
  my_vote: null,
  ...overrides,
});

export const reviewDetail = (overrides: Partial<ReviewDetail> = {}): ReviewDetail => ({
  ...review(),
  notes: null,
  findings_list: [],
  ...overrides,
});

/** The routes every logged-in page needs. */
export const loggedIn = (user: Partial<Me> = {}): Route[] => [
  { path: "/api/v1/me", body: me(user) },
];
