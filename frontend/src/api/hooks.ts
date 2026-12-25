import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type {
  DailyUsage,
  DeadJob,
  EventPage,
  Installation,
  Me,
  Repository,
  RepositorySettingsInput,
  Review,
  ReviewDetail,
  ReviewPage,
  ReviewStatus,
  UsageSummary,
  WebhookEventDetail,
} from "./types";

export const useMe = () =>
  useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/me"), retry: false, staleTime: 60_000 });

export const useInstallations = () =>
  useQuery({ queryKey: ["installations"], queryFn: () => api<Installation[]>("/installations") });

export const useRepositories = (installationId: number) =>
  useQuery({
    queryKey: ["repos", installationId],
    queryFn: () => api<Repository[]>(`/installations/${installationId}/repos`),
  });

export interface ReviewFilters {
  status?: ReviewStatus | "";
  repo?: string;
}

export const useReviews = (filters: ReviewFilters) =>
  useInfiniteQuery({
    queryKey: ["reviews", filters],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) =>
      api<ReviewPage>("/reviews", {
        params: { status: filters.status, repo: filters.repo, limit: 20, cursor: pageParam },
      }),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });

export const useReview = (id: number, enabled = true) =>
  useQuery({
    queryKey: ["review", id],
    queryFn: () => api<ReviewDetail>(`/reviews/${id}`),
    enabled,
  });

export function useVote(reviewId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ findingId, vote }: { findingId: number; vote: 1 | -1 }) =>
      api(`/findings/${findingId}/feedback`, { method: "POST", body: { vote } }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["review", reviewId] });
      void client.invalidateQueries({ queryKey: ["usage"] });
    },
  });
}

export function useRerun(reviewId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api<Review>(`/reviews/${reviewId}/rerun`, { method: "POST" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["review", reviewId] });
      void client.invalidateQueries({ queryKey: ["reviews"] });
    },
  });
}

export function useUpdateInstallation(installationId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (monthly_cost_cap_usd: string | null) =>
      api<Installation>(`/installations/${installationId}/settings`, {
        method: "PATCH",
        body: { monthly_cost_cap_usd },
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["installations"] }),
  });
}

export function useUpdateRepository(installationId: number, repositoryId: number) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (settings: RepositorySettingsInput) =>
      api<Repository>(`/repos/${repositoryId}/settings`, { method: "PATCH", body: settings }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["repos", installationId] }),
  });
}

export interface UsageFilters {
  days: number;
  installationId?: number;
}

export const useUsageSummary = ({ days, installationId }: UsageFilters) =>
  useQuery({
    queryKey: ["usage", "summary", days, installationId ?? null],
    queryFn: () =>
      api<UsageSummary>("/usage/summary", { params: { days, installation_id: installationId } }),
  });

export const useDailyUsage = ({ days, installationId }: UsageFilters) =>
  useQuery({
    queryKey: ["usage", "daily", days, installationId ?? null],
    queryFn: () =>
      api<DailyUsage[]>("/usage/daily", { params: { days, installation_id: installationId } }),
  });

export const useAdminEvents = (status: string) =>
  useInfiniteQuery({
    queryKey: ["admin", "events", status],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) =>
      api<EventPage>("/admin/events", { params: { status, limit: 20, cursor: pageParam } }),
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  });

export const useEventDetail = (id: number | null) =>
  useQuery({
    queryKey: ["admin", "event", id],
    queryFn: () => api<WebhookEventDetail>(`/admin/events/${id}`),
    enabled: id !== null,
  });

export const useReplay = () =>
  useMutation({
    mutationFn: (eventId: number) =>
      api<{ job_id: number }>(`/admin/events/${eventId}/replay`, { method: "POST" }),
  });

export const useDeadLetters = () =>
  useQuery({ queryKey: ["admin", "dead"], queryFn: () => api<DeadJob[]>("/admin/dead-letter") });

export function useRetryDead() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (jobId: number) =>
      api<{ job_id: number }>(`/admin/dead-letter/${jobId}/retry`, { method: "POST" }),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["admin", "dead"] }),
  });
}
