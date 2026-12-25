// The shapes the backend answers with (see backend/app/api). Money arrives as a string so that
// no cent is lost on the way; it is only turned into a number to be shown.

export type ReviewStatus = "queued" | "running" | "done" | "failed" | "skipped";
export type Severity = "low" | "medium" | "high";

export interface Me {
  id: number;
  login: string;
  avatar_url: string | null;
  is_admin: boolean;
  installations: { id: number; account_login: string; account_type: string; role: string }[];
}

export interface Installation {
  id: number;
  github_installation_id: number;
  account_login: string;
  account_type: string;
  role: "owner" | "member";
  monthly_cost_cap_usd: string | null;
  spent_this_month_usd: string;
  suspended: boolean;
}

export interface Repository {
  id: number;
  full_name: string;
  enabled: boolean;
  ignore_paths: string[];
  min_severity: Severity | null;
  custom_instructions: string;
}

export interface RepositorySettingsInput {
  enabled?: boolean;
  ignore_paths?: string[];
  min_severity?: Severity | null;
  custom_instructions?: string | null;
}

export interface Review {
  id: number;
  repo: string;
  pr_number: number;
  head_sha: string;
  run: number;
  status: ReviewStatus;
  error: string | null;
  summary: string | null;
  model: string | null;
  tokens_in: number;
  tokens_out: number;
  cost_usd: string | null;
  findings: number;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
}

export interface ReviewPage {
  items: Review[];
  next_cursor: number | null;
}

export interface Finding {
  id: number;
  file_path: string;
  line: number;
  severity: Severity;
  category: string;
  message: string;
  suggestion: string | null;
  posted_inline: boolean;
  votes_up: number;
  votes_down: number;
  my_vote: 1 | -1 | null;
}

export interface ReviewDetail extends Review {
  notes: string | null;
  findings_list: Finding[];
}

export interface UsageSummary {
  days: number;
  reviews: Partial<Record<ReviewStatus, number>>;
  tokens_in: number;
  tokens_out: number;
  cost_usd: string;
  unpriced_reviews: number;
  spent_this_month_usd: string;
  thumbs_up: number;
  thumbs_down: number;
}

export interface DailyUsage {
  date: string;
  reviews: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: string;
}

export interface WebhookEvent {
  id: number;
  delivery_id: string;
  event_type: string;
  action: string | null;
  installation_id: number | null;
  status: string;
  error: string | null;
  received_at: string;
  processed_at: string | null;
}

export interface WebhookEventDetail extends WebhookEvent {
  payload: Record<string, unknown>;
}

export interface EventPage {
  items: WebhookEvent[];
  next_cursor: number | null;
}

export interface DeadJob {
  id: number;
  type: string;
  attempts: number;
  last_error: string | null;
  created_at: string;
  payload: Record<string, unknown>;
}
