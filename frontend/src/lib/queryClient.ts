import { QueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";

/** Do not retry what cannot get better by waiting (not logged in, not found, bad input). */
export function shouldRetry(failures: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failures < 2;
}

export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: shouldRetry, staleTime: 15_000, refetchOnWindowFocus: false },
    },
  });
}
