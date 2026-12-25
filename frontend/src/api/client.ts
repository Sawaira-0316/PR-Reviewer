// One place that talks to the backend. Every request carries the login cookie. A failed request
// becomes an ApiError with a message that is safe to show.

export const API_BASE: string = import.meta.env.VITE_API_BASE ?? "";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

interface Options {
  method?: "GET" | "POST" | "PATCH";
  body?: unknown;
  params?: Record<string, string | number | undefined | null>;
}

/** FastAPI answers `detail` as a string, or as a list of problems (HTTP 422). */
export function detailOf(body: unknown, fallback: string): string {
  if (typeof body !== "object" || body === null || !("detail" in body)) return fallback;
  const detail = (body as { detail: unknown }).detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (typeof item !== "object" || item === null) return null;
        const { msg, loc } = item as { msg?: unknown; loc?: unknown };
        if (typeof msg !== "string") return null;
        const field = Array.isArray(loc) ? loc.filter((p) => p !== "body").join(".") : "";
        return field ? `${field}: ${msg}` : msg;
      })
      .filter((m): m is string => m !== null);
    if (messages.length) return messages.join("; ");
  }
  return fallback;
}

export function url(path: string, params?: Options["params"]): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
  }
  const text = query.toString();
  return `${API_BASE}/api/v1${path}${text ? `?${text}` : ""}`;
}

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const { method = "GET", body, params } = options;
  let response: Response;
  try {
    response = await fetch(url(path, params), {
      method,
      credentials: "include",
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Is the API running?");
  }

  if (response.status === 204) return undefined as T;

  let data: unknown = null;
  try {
    data = await response.json();
  } catch {
    // an answer that is not JSON: handled below
  }
  if (!response.ok) {
    throw new ApiError(response.status, detailOf(data, `Request failed (HTTP ${response.status})`));
  }
  return data as T;
}
