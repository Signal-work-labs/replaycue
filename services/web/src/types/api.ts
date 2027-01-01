export type CallStatus = "queued" | "processing" | "done" | "failed";
export type Severity = "high" | "medium" | "low" | "info";

export interface SavedViewFilters {
  query: string;
  status: CallStatus | "";
  meaning: boolean;
  source: string;
  rep: string;
  fromDate: string;
  toDate: string;
  severity: Severity | "";
  tracker: string;
}

export interface SharedSavedView {
  id: string;
  name: string;
  filters: SavedViewFilters;
  created_by: string;
  created_at: string;
}

export interface HealthResponse {
  status: string;
  version: string;
}

export interface AuthConfig {
  sso: boolean;
  google: boolean;
}

export interface AuthMe {
  actor: string;
  org_id: string | null;
  admin: boolean;
  semantic_search: boolean;
  super_admin?: boolean;
  subject?: string;
  key_purpose?: ApiKeyPurpose;
}

export interface PlatformOrg {
  id: string;
  name: string;
  created_at: string;
}

export interface PlatformInvitation {
  id: string;
  email: string;
  role: "member" | "admin";
  invited_by: string;
  created_at: string;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
}

export interface PlatformAuditEntry {
  actor_email: string;
  action: string;
  target: string | null;
  details: Record<string, unknown>;
  at: string;
}

export interface EvidenceItem {
  segment_id: number;
  start_s: number;
  speaker: string;
  quote: string;
}

export interface InsightItem {
  kind: string;
  title: string;
  detail: string | null;
  severity: Severity;
  evidence: EvidenceItem[];
}

export interface SegmentItem {
  id: number;
  start_s: number;
  speaker: string;
  text: string;
}

export interface CommentItem {
  id: string;
  segment_id: number;
  author: string;
  author_subject?: string | null;
  body: string;
  created_at: string;
}

export interface ScorecardSettings {
  criteria: { key: string; label: string; description: string; weight: number; default_weight: number }[];
}

export interface RubricRow {
  explanation?: string;
  label: string;
  points: number;
  weight: number;
}

export interface CallStats {
  score: number;
  rep: string;
  longest_monologue_s: number;
  questions: number;
  switches_per_min: number;
  rubric?: RubricRow[];
  playbook?: PlaybookEvaluation;
}

export interface PlaybookCriterionConfig {
  key: string;
  label: string;
  guidance: string;
  weight: number;
}

export interface PlaybookSettings {
  name: string;
  version: number;
  criteria: PlaybookCriterionConfig[];
}

export interface StagePlaybookSettings extends PlaybookSettings {
  stage: string;
}

export interface PlaybookEvaluation {
  name: string;
  version: number;
  status: "scored" | "not_evaluated";
  score?: number | null;
  reason?: string;
  rubric?: {
    key: string;
    label: string;
    guidance: string;
    weight: number;
    rating: "met" | "partially_met" | "not_met" | "not_applicable" | null;
    points: number | null;
    explanation: string;
    evidence: EvidenceItem[];
  }[];
}

export interface PlaybookReview {
  criterion_key: string;
  rating: "met" | "partially_met" | "not_met" | "not_applicable";
  note: string;
  reviewed_by: string;
  updated_at: string;
}

export interface PlaybookReviewUpdate {
  version: number;
  rating: PlaybookReview["rating"] | null;
  note: string;
}

export interface PlaybookPreview {
  call_id: string;
  playbook: PlaybookEvaluation;
}

export interface TrackerHit {
  segment_id: number;
  start_s: number;
  speaker: string;
  quote: string;
}

export interface TrackerMatch {
  name: string;
  count: number;
  hits: TrackerHit[];
}

export interface CallDealLink {
  id: string;
  name: string;
  crm_note_ref?: string | null;
}

export interface CallSummary {
  id: string;
  external_id: string | null;
  source: string;
  rep_speaker?: string | null;
  status: CallStatus;
  duration_s: number | null;
  created_at: string;
  score: number | null;
  transcription_status?: "partial" | null;
  insight_count: number;
  high_count: number;
  medium_count: number;
}

export type ReviewCueKind = "decision" | "follow_up";
export interface ReviewCue {
  kind: ReviewCueKind;
  segment_id: number;
  start_s: number;
  phrase: string;
}
export interface ReviewCues {
  cues: ReviewCue[];
  counts: Record<ReviewCueKind, number>;
  limit_per_kind: number;
}

export interface CallDetail {
  id: string;
  call_id: string | null;
  source: string;
  status: CallStatus;
  error: string | null;
  has_recording: boolean;
  recording_link: string | null;
  rep_speaker: string | null;
  created_at: string;
  duration_s: number | null;
  speakers: string[];
  talk_share: Record<string, number> | null;
  summary: string | null;
  speaker_attribution?: "unverified" | null;
  transcription_status?: "partial" | null;
  unclear_audio?: { start_s: number; end_s: number }[];
  stats: CallStats | { speaker_attribution: "unverified"; transcription_status?: "partial"; unclear_audio?: { start_s: number; end_s: number }[] } | null;
  playbook_reviews?: PlaybookReview[];
  insights: InsightItem[];
  review_cues?: ReviewCues | null;
  segments: SegmentItem[];
  comments: CommentItem[];
  trackers: TrackerMatch[];
  deal: CallDealLink | null;
}

export interface FollowUpDraft {
  email: string;
  source: "llm" | "rules" | string;
}

export interface SearchHit {
  call_id: string;
  call_name: string | null;
  created_at: string;
  idx: number;
  start_s: number;
  speaker: string;
  text: string;
  score: number;
}

export interface SearchResponse {
  results: SearchHit[];
  calls_pending: number;
}

export interface TrendsResponse {
  days: number;
  totals: {
    calls: number;
    avg_score: number | null;
    calls_without_next_step: number;
    calls_with_high: number;
  };
  kinds: Array<{ kind: string; calls: number }>;
  competitors: Array<{ name: string; calls: number }>;
  trackers: Array<{ name: string; calls: number; mentions: number }>;
  weekly: Array<{ week: string; calls: number; calls_with_high: number }>;
  needs_attention: Array<{
    id: string;
    external_id: string | null;
    created_at: string;
    high_count: number;
    medium_count: number;
  }>;
  reps: Array<{
    rep: string;
    calls: number;
    score: number;
    talk_share: number;
    longest_monologue_s: number;
    questions: number;
  }>;
}

export interface DealSummary {
  id: string;
  name: string;
  stage: string | null;
  amount: number | null;
  source: string;
  calls: number;
  last_call_at: string | null;
  avg_score: number | null;
  risks: string[];
}

export interface DealCallRow {
  id: string;
  external_id: string | null;
  status: CallStatus;
  created_at: string;
  duration_s: number | null;
  summary: string | null;
  score: number | null;
}

export interface DealDetail extends DealSummary {
  call_list: DealCallRow[];
}

export interface AuditEntry {
  actor: string;
  action: string;
  target: string | null;
  details: Record<string, unknown> | null;
  at: string;
}

export interface TrackerConfig {
  name: string;
  phrases: string[];
}

export interface OrgSettings {
  competitors: string[];
  trackers: TrackerConfig[];
}

export interface GeminiSettings {
  configured: boolean;
  env_configured: boolean;
  model: string;
  default_model: string;
}

export interface GoogleConnection {
  id: string;
  actor: string;
  created_at: string;
  last_synced_at: string | null;
  last_error: string | null;
}

export interface ConnectorsStatus {
  zoom: {
    configured: boolean;
    webhook_url: string;
  };
  google_meet: {
    configured: boolean;
    redirect_uri: string;
    connections: GoogleConnection[];
  };
  hubspot: {
    configured: boolean;
  };
}

export type ApiKeyPurpose = "workspace" | "import" | "read" | "export";

export interface AccessOverview {
  keys: Array<{
    id: string;
    name: string;
    admin: boolean;
    created_at: string;
    revoked_at: string | null;
    purpose?: ApiKeyPurpose;
    expires_at?: string | null;
    expired?: boolean;
  }>;
  domains: Array<{
    domain: string;
    created_at: string;
  }>;
  admins: Array<{
    email: string;
    created_at: string;
  }>;
  sign_ins: Array<{
    email: string;
    last_sign_in: string;
    sign_ins: number;
  }>;
}

export type ReviewView = "open" | "mine" | "reviewed";

export interface CallReview {
  id: string;
  external_id: string | null;
  created_at: string;
  assignee: string | null;
  due_on: string | null;
  reviewed_at: string | null;
  reviewed_by: string | null;
  high_count: number;
  medium_count: number;
}

export interface ReviewInbox {
  calls: CallReview[];
  assignees: string[];
  has_more: boolean;
}

export interface ReviewUpdate {
  assignee?: string | null;
  due_on?: string | null;
  reviewed?: boolean;
}

export interface ImportEvent {
  status: CallStatus;
  failure_code: string | null;
  occurred_at: string;
}

export interface CallImport {
  id: string;
  external_id: string | null;
  source: string;
  status: CallStatus;
  transcription_status?: "partial" | null;
  created_at: string;
  failure_code: string | null;
  can_retry: boolean;
  needs_fresh_source?: boolean;
  can_resume_from_zoom?: boolean;
}

export interface ImportPage {
  imports: CallImport[];
  has_more: boolean;
}

export interface ImportHistory {
  events: ImportEvent[];
  has_older: boolean;
}

export interface ConnectorImportRejection {
  id: number;
  source: string;
  failure_code: "invalid_payload" | "unsafe_recording_url" | "invalid_transcript";
  occurred_at: string;
}

export type CoachingAction = {
  id: string;
  call_id: string;
  call_name: string;
  segment_idx: number;
  evidence_start_s: number;
  evidence_speaker: string;
  evidence_text: string;
  evidence_available: boolean;
  instruction: string;
  assignee: string;
  due_on: string;
  status: "assigned" | "acknowledged" | "completed";
  can_acknowledge: boolean;
  can_complete: boolean;
};
