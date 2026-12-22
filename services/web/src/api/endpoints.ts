import { apiFetch, apiUrl } from "./client";
import type {
  AccessOverview,
  AuditEntry,
  AuthConfig,
  ApiKeyPurpose,
  AuthMe,
  CallDetail,
  CallStatus,
  CallSummary,
  CommentItem,
  CoachingAction,
  ConnectorsStatus,
  ConnectorImportRejection,
  DealDetail,
  DealSummary,
  FollowUpDraft,
  GeminiSettings,
  ImportHistory,
  ImportPage,
  HealthResponse,
  OrgSettings,
  PlaybookSettings,
  StagePlaybookSettings,
  PlaybookPreview,
  PlaybookReview,
  PlaybookReviewUpdate,
  PlatformOrg,
  PlatformInvitation,
  PlatformAuditEntry,
  ReviewInbox,
  ReviewUpdate,
  ReviewView,
  SearchResponse,
  SharedSavedView,
  SavedViewFilters,
  ScorecardSettings,
  TrackerConfig,
  TrendsResponse,
} from "../types/api";

const JSON_HEADERS = { "content-type": "application/json" };

export const api = {
  coachingActions: (callId: string | undefined, offset: number, queue = "all", today?: string) =>
    apiFetch<{ actions: CoachingAction[]; assignees: string[]; has_more: boolean }>(
      `/v1/coaching-actions?offset=${offset}${queue === "all" ? "" : `&queue=${encodeURIComponent(queue)}`}${today ? `&today=${encodeURIComponent(today)}` : ""}${callId ? `&call_id=${encodeURIComponent(callId)}` : ""}`),
  createCoachingAction: (callId: string, data: { segment_idx: number; assignee: string; due_on: string; instruction: string }) =>
    apiFetch<CoachingAction>(`/v1/calls/${encodeURIComponent(callId)}/coaching-actions`, {
      method: "POST", headers: JSON_HEADERS, body: JSON.stringify(data),
    }),
  updateCoachingAction: (id: string, action: "acknowledge" | "complete") =>
    apiFetch<CoachingAction>(`/v1/coaching-actions/${encodeURIComponent(id)}`, {
      method: "PATCH", headers: JSON_HEADERS, body: JSON.stringify({ action }),
    }),

  health: () => apiFetch<HealthResponse>("/health"),

  authConfig: async (): Promise<AuthConfig> => {
    const res = await fetch(apiUrl("/auth/config"), { credentials: "include" });
    if (!res.ok) return { sso: false, google: false };
    return res.json();
  },

  me: () => apiFetch<AuthMe>("/auth/me"),

  platformMe: () => apiFetch<AuthMe>("/auth/platform-me"),

  acceptInvitation: (token: string) => apiFetch<{ accepted: boolean }>("/auth/invitations/accept", {
    method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ token }),
  }),

  platformOrgs: () => apiFetch<PlatformOrg[]>("/v1/platform/orgs"),

  createPlatformOrg: (name: string) => apiFetch<PlatformOrg>("/v1/platform/orgs", {
    method: "POST", headers: JSON_HEADERS, body: JSON.stringify({ name }),
  }),

  platformInvitations: (orgId: string) => apiFetch<PlatformInvitation[]>(
    `/v1/platform/invitations?org_id=${encodeURIComponent(orgId)}`,
  ),

  createPlatformInvitation: (payload: { org_id: string; email: string; role: "member" | "admin" }) =>
    apiFetch<Pick<PlatformInvitation, "id" | "email" | "role" | "expires_at">>("/v1/platform/invitations", {
      method: "POST", headers: JSON_HEADERS, body: JSON.stringify(payload),
    }),

  revokePlatformInvitation: (id: string) => apiFetch<void>(`/v1/platform/invitations/${encodeURIComponent(id)}`, {
    method: "DELETE",
  }),

  platformAudit: () => apiFetch<PlatformAuditEntry[]>("/v1/platform/audit"),

  logout: () => apiFetch<void>("/auth/logout", { method: "POST" }),

  listCalls: (params: {
    q?: string; status?: CallStatus | ""; limit?: number; source?: string; rep?: string;
    fromDate?: string; toDate?: string; severity?: "high" | "medium" | "low" | "info"; tracker?: string;
  }) => {
    const search = new URLSearchParams({ limit: String(params.limit ?? 200) });
    if (params.q?.trim()) search.set("q", params.q.trim());
    if (params.status) search.set("status", params.status);
    if (params.source?.trim()) search.set("source", params.source.trim());
    if (params.rep?.trim()) search.set("rep", params.rep.trim());
    if (params.fromDate) search.set("from_date", params.fromDate);
    if (params.toDate) search.set("to_date", params.toDate);
    if (params.severity) search.set("severity", params.severity);
    if (params.tracker) search.set("tracker", params.tracker);
    return apiFetch<CallSummary[]>(`/v1/calls?${search.toString()}`);
  },

  sharedSavedViews: () => apiFetch<SharedSavedView[]>("/v1/saved-views"),

  createSharedSavedView: (payload: { name: string; filters: SavedViewFilters }) =>
    apiFetch<SharedSavedView>("/v1/saved-views", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  deleteSharedSavedView: (id: string) =>
    apiFetch<void>("/v1/saved-views/" + encodeURIComponent(id), { method: "DELETE" }),

  imports: (status: CallStatus | "", limit: number, offset: number) => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (status) params.set("status", status);
    return apiFetch<ImportPage>(`/v1/imports?${params}`);
  },

  rejectedConnectorImports: (limit: number) =>
    apiFetch<ConnectorImportRejection[]>(`/v1/imports/rejected-connectors?limit=${limit}`),

  importHistory: (id: string) =>
    apiFetch<ImportHistory>(`/v1/imports/${encodeURIComponent(id)}/history`),

  retryImport: (id: string) =>
    apiFetch<{ id: string; status: "queued" }>(`/v1/imports/${encodeURIComponent(id)}/retry`, { method: "POST" }),

  reviews: (view: ReviewView, limit: number, offset: number) =>
    apiFetch<ReviewInbox>(`/v1/reviews?view=${view}&limit=${limit}&offset=${offset}`),

  updateReview: (id: string, payload: ReviewUpdate) =>
    apiFetch<unknown>(`/v1/calls/${encodeURIComponent(id)}/review`, {
      method: "PATCH",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  getCall: (id: string) => apiFetch<CallDetail>(`/v1/calls/${encodeURIComponent(id)}`),

  deleteCall: (id: string) => apiFetch<void>(`/v1/calls/${encodeURIComponent(id)}`, { method: "DELETE" }),

  reanalyzeCall: (id: string) => apiFetch<CallDetail>(`/v1/calls/${encodeURIComponent(id)}/reanalyze`, { method: "POST" }),

  updateSpeakers: (id: string, payload: { names: Record<string, string>; rep: string | null }) =>
    apiFetch<CallDetail>(`/v1/calls/${encodeURIComponent(id)}/speakers`, {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  analyzeText: (payload: { call_id: string; transcript: string }) =>
    apiFetch<{ id: string }>("/v1/analyze", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  uploadRecording: (form: FormData) =>
    apiFetch<{ id: string; status: string }>("/v1/calls/upload", {
      method: "POST",
      body: form,
    }),

  followUp: (callId: string) => apiFetch<FollowUpDraft>(`/v1/calls/${encodeURIComponent(callId)}/follow-up`),

  addComment: (callId: string, segmentId: number, body: string) =>
    apiFetch<CommentItem>(`/v1/calls/${encodeURIComponent(callId)}/comments`, {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ segment_id: segmentId, body }),
    }),

  deleteComment: (callId: string, commentId: string) =>
    apiFetch<void>(`/v1/calls/${encodeURIComponent(callId)}/comments/${encodeURIComponent(commentId)}`, {
      method: "DELETE",
    }),

  linkCallDeal: (callId: string, dealId: string | null) =>
    apiFetch<{ deal: { id: string; name: string; source?: string } | null; crm_note: string | null }>(
      `/v1/calls/${encodeURIComponent(callId)}/deal`,
      {
        method: "PUT",
        headers: JSON_HEADERS,
        body: JSON.stringify({ deal_id: dealId }),
      },
    ),

  searchMeaning: (q: string, limit = 30) =>
    apiFetch<SearchResponse>(`/v1/search?${new URLSearchParams({ q, limit: String(limit) }).toString()}`),

  trends: (days: number) => apiFetch<TrendsResponse>(`/v1/trends?days=${days}`),

  listDeals: () => apiFetch<DealSummary[]>("/v1/deals"),

  createDeal: (payload: { name: string; amount: number | null }) =>
    apiFetch<DealSummary>("/v1/deals", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  getDeal: (id: string) => apiFetch<DealDetail>(`/v1/deals/${encodeURIComponent(id)}`),

  auditLog: (limit = 200) => apiFetch<AuditEntry[]>(`/v1/audit?limit=${limit}`),

  getSettings: () => apiFetch<OrgSettings>("/v1/settings"),

  updateSettings: (payload: { competitors?: string[]; trackers?: TrackerConfig[] }) =>
    apiFetch<OrgSettings>("/v1/settings", {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  getScorecard: () => apiFetch<ScorecardSettings>("/v1/settings/scorecard"),

  updateScorecard: (weights: Record<string, number> | null) =>
    apiFetch<ScorecardSettings>("/v1/settings/scorecard", {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify({ weights }),
    }),

  getPlaybook: () => apiFetch<PlaybookSettings | null>("/v1/settings/playbook"),

  getStagePlaybooks: () => apiFetch<StagePlaybookSettings[]>("/v1/settings/playbook/stages"),

  updateStagePlaybook: (payload: Pick<StagePlaybookSettings, "stage" | "name" | "criteria">) =>
    apiFetch<StagePlaybookSettings>("/v1/settings/playbook/stages", {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  deleteStagePlaybook: (stage: string) =>
    apiFetch<void>(`/v1/settings/playbook/stages?${new URLSearchParams({ stage }).toString()}`, { method: "DELETE" }),

  updatePlaybook: (payload: Pick<PlaybookSettings, "name" | "criteria">) =>
    apiFetch<PlaybookSettings>("/v1/settings/playbook", {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  previewPlaybook: (payload: Pick<PlaybookSettings, "name" | "criteria"> & { call_id: string }) =>
    apiFetch<PlaybookPreview>("/v1/settings/playbook/preview", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  updatePlaybookReview: (callId: string, criterionKey: string, payload: PlaybookReviewUpdate) =>
    apiFetch<PlaybookReview | void>(`/v1/calls/${encodeURIComponent(callId)}/playbook-reviews/${encodeURIComponent(criterionKey)}`, {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  deletePlaybook: () => apiFetch<void>("/v1/settings/playbook", { method: "DELETE" }),

  getGeminiSettings: () => apiFetch<GeminiSettings>("/v1/settings/gemini"),

  updateGeminiSettings: (payload: { api_key?: string; model?: string }) =>
    apiFetch<GeminiSettings>("/v1/settings/gemini", {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  connectors: () => apiFetch<ConnectorsStatus>("/v1/connectors"),

  setZoomSecret: (secret: string) =>
    apiFetch<void>("/v1/connectors/zoom", {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify({ secret }),
    }),

  setHubspotToken: (secret: string) =>
    apiFetch<void>("/v1/connectors/hubspot", {
      method: "PUT",
      headers: JSON_HEADERS,
      body: JSON.stringify({ secret }),
    }),

  syncHubspot: () => apiFetch<{ created: number; updated: number }>("/v1/connectors/hubspot/sync", { method: "POST" }),

  connectGoogle: () => apiFetch<{ url: string }>("/v1/connectors/google/connect", { method: "POST" }),

  disconnectGoogle: (id: string) =>
    apiFetch<void>(`/v1/connectors/google/${encodeURIComponent(id)}`, { method: "DELETE" }),

  accessOverview: () => apiFetch<AccessOverview>("/v1/access"),

  createKey: (payload: { name: string; purpose: ApiKeyPurpose; expires_in_days: number }) =>
    apiFetch<{ id: string; name: string; key: string; expires_at: string }>("/v1/keys", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    }),

  revokeKey: (id: string) => apiFetch<void>(`/v1/keys/${encodeURIComponent(id)}`, { method: "DELETE" }),

  removeDomain: (domain: string) => apiFetch<void>(`/v1/domains/${encodeURIComponent(domain)}`, { method: "DELETE" }),

  grantAdmin: (email: string) =>
    apiFetch<{ email: string }>("/v1/admins", {
      method: "POST",
      headers: JSON_HEADERS,
      body: JSON.stringify({ email }),
    }),

  revokeAdmin: (email: string) => apiFetch<void>(`/v1/admins/${encodeURIComponent(email)}`, { method: "DELETE" }),

  startReanalysisAll: () => apiFetch<{ marked: number; pending: number }>("/v1/reanalysis", { method: "POST" }),

  reanalysisProgress: () => apiFetch<{ pending: number }>("/v1/reanalysis"),
};
