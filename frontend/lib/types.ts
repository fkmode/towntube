export type PublicationStatus =
  | "DRAFT"
  | "QUEUED"
  | "UPLOADING"
  | "PROCESSING"
  | "SCHEDULED"
  | "PUBLISHED"
  | "FAILED"
  | "CANCELLED";

export type PrivacyStatus = "public" | "unlisted" | "private";

export interface JobInfo {
  id: string;
  type: string;
  status: string;
  attempts: number;
  last_error: string | null;
  available_at: string | null;
}

export interface Publication {
  id: string;
  client_token: string | null;
  is_simulation: boolean;
  source: string;
  title: string;
  description: string;
  tags: string[];
  category_id: string;
  language: string;
  privacy_status: PrivacyStatus;
  publish_at: string | null;
  status: PublicationStatus;
  upload_progress: number;
  upload_offset: number;
  upload_total: number;
  video_original_name: string | null;
  video_size: number;
  video_mime: string | null;
  video_available: boolean;
  video_url: string | null;
  source_cleaned: boolean;
  thumbnail_available: boolean;
  thumbnail_url: string | null;
  thumbnail_original_name: string | null;
  thumbnail_size: number;
  thumbnail_status: "NONE" | "PENDING" | "SENT" | "FAILED";
  thumbnail_error: string | null;
  youtube_video_id: string | null;
  youtube_url: string | null;
  youtube_thumbnail_url: string | null;
  youtube_processing_status: string | null;
  youtube_privacy_status: string | null;
  youtube_publish_at: string | null;
  uploaded_at: string | null;
  published_at: string | null;
  attempts: number;
  next_attempt_at: string | null;
  last_error: string | null;
  error_code: string | null;
  cancel_requested: boolean;
  created_at: string | null;
  updated_at: string | null;
  display_thumbnail: string | null;
  jobs: JobInfo[];
}

export interface ChannelInfo {
  channel_id: string;
  title: string;
  thumbnail_url: string | null;
  status: "connected" | "reauth_required" | string;
  connected_at: string | null;
  token_expires_at: string | null;
  scopes: string[];
  last_error: string | null;
  is_simulation: boolean;
}

export interface MethodUsage {
  units: number;
  calls: number;
}

export interface QuotaError {
  at: string;
  method: string;
  http_status: number | null;
  detail: string | null;
}

export interface QuotaInfo {
  date_pacific: string;
  timezone: string;
  reset_at: string;
  units_used: number;
  units_limit: number;
  units_remaining: number;
  uploads_used: number;
  uploads_limit: number;
  uploads_remaining: number;
  by_method: Record<string, MethodUsage>;
  costs: Record<string, number>;
  note: string;
  quota_errors: QuotaError[];
}

export interface Option {
  id?: string;
  code?: string;
  name: string;
}

export interface AppSettings {
  timezone: string;
  default_category_id: string;
  default_language: string;
  default_privacy: PrivacyStatus;
  simulation_mode: boolean;
  app_base_url: string;
  oauth_redirect_uri: string;
  google_configured: boolean;
  encryption_key_configured: boolean;
  oauth_scopes: string[];
  cleanup_source_after_upload: boolean;
  max_video_mb: number;
  max_thumbnail_mb: number;
  categories: { id: string; name: string }[];
  languages: { code: string; name: string }[];
  timezones: string[];
}

export interface SettingsResponse {
  settings: AppSettings;
  channel: ChannelInfo | null;
  quota: QuotaInfo;
  worker_alive: boolean;
  auth_required: boolean;
}

export interface SessionInfo {
  auth_required: boolean;
  authenticated: boolean;
  simulation_mode: boolean;
  app_name: string;
  google_configured: boolean;
}

export interface DashboardResponse {
  counts: Record<string, number>;
  recent: Publication[];
  quota: QuotaInfo;
  channel: ChannelInfo | null;
  worker_alive: boolean;
}

export interface HealthResponse {
  status: string;
  db: boolean;
  worker_alive: boolean;
  simulation_mode: boolean;
  version: string;
}

export interface ListResponse<T> {
  items: T[];
  count: number;
}
