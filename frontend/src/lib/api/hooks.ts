"use client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

export type ReturnsResponse = components["schemas"]["ReturnsResponse"];
export type ReturnsRow = components["schemas"]["ReturnsRow"];
export type ReturnCell = components["schemas"]["ReturnCell"];
export type Provenance = components["schemas"]["Provenance"];

export interface ReturnsFilters {
  year?: number;
  strategy?: string;
  status?: string;
}

export function useReturns(f: ReturnsFilters) {
  return useQuery({
    queryKey: ["returns", f],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/returns", {
        params: { query: { ...f, limit: 200, offset: 0 } },
      });
      if (error) throw error;
      return data;
    },
  });
}

export function useFundStrategies() {
  return useQuery({
    queryKey: ["fund-strategies"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/funds", {
        params: { query: { limit: 1, offset: 0 } },
      });
      if (error) throw error;
      return data.strategies;
    },
  });
}

/* ── Funds ─────────────────────────────────────────────────────── */

export type FundListResponse = components["schemas"]["FundListResponse"];
export type FundListItem = components["schemas"]["FundListItem"];
export type FundProfile = components["schemas"]["FundProfile"];
export type FundIdentity = components["schemas"]["FundIdentity"];
export type ShareClassOut = components["schemas"]["ShareClassOut"];
export type FundTerm = components["schemas"]["FundTerm"];
export type MonthCell = components["schemas"]["MonthCell"];
export type FundStats = components["schemas"]["FundStats"];
export type AliasOut = components["schemas"]["AliasOut"];
export type SourceDocOut = components["schemas"]["SourceDocOut"];
export type FundReturnsSeries = components["schemas"]["FundReturnsSeries"];
export type ReturnPoint = components["schemas"]["ReturnPoint"];

export interface FundsFilters {
  q?: string;
  strategy?: string;
  limit: number;
  offset: number;
}

export function useFunds(f: FundsFilters) {
  return useQuery({
    queryKey: ["funds", f],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/funds", {
        params: {
          query: { q: f.q, strategy: f.strategy, limit: f.limit, offset: f.offset },
        },
      });
      if (error) throw error;
      return data;
    },
  });
}

export function useFund(id: string) {
  return useQuery({
    queryKey: ["fund", id],
    enabled: !!id,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/funds/{fund_id}", {
        params: { path: { fund_id: id } },
      });
      if (error) throw error;
      return data;
    },
  });
}

export function useFundReturns(id: string, shareClassId?: string) {
  return useQuery({
    queryKey: ["fund-returns", id, shareClassId ?? null],
    enabled: !!id,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/funds/{fund_id}/returns", {
        params: {
          path: { fund_id: id },
          query: { share_class_id: shareClassId },
        },
      });
      if (error) throw error;
      return data;
    },
  });
}

/* ── Documents ─────────────────────────────────────────────────── */

export type ConnectionStatus = components["schemas"]["ConnectionStatus"];
export type DocumentListResponse = components["schemas"]["DocumentListResponse"];
export type DocumentOut = components["schemas"]["DocumentOut"];

/** POST /api/sync result — the backend returns a flat `{ key: count }` map. */
export interface SyncResult {
  new: number;
  updated: number;
  removed: number;
  skipped: number;
}

export interface DocumentFilters {
  status?: string;
  q?: string;
  limit: number;
  offset: number;
}

export function useConnections() {
  return useQuery({
    queryKey: ["connections"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/connections", {});
      if (error) throw error;
      return data;
    },
  });
}

export function useDocuments(f: DocumentFilters) {
  return useQuery({
    queryKey: ["documents", f],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/documents", {
        params: {
          query: { status: f.status, q: f.q, limit: f.limit, offset: f.offset },
        },
      });
      if (error) throw error;
      return data;
    },
  });
}

export function useSync() {
  const qc = useQueryClient();
  return useMutation<SyncResult>({
    mutationFn: async () => {
      const { data, error } = await api.POST("/api/sync", {});
      if (error) throw error;
      // Response is typed as Record<string, number>; normalise to SyncResult.
      const r = (data ?? {}) as Record<string, number>;
      return {
        new: r.new ?? 0,
        updated: r.updated ?? 0,
        removed: r.removed ?? 0,
        skipped: r.skipped ?? 0,
      };
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["documents"] });
      void qc.invalidateQueries({ queryKey: ["connections"] });
    },
  });
}

export function useReprocess() {
  const qc = useQueryClient();
  return useMutation<{ document_id: string; status: string }, Error, string>({
    mutationFn: async (documentId: string) => {
      const { data, error } = await api.POST("/api/documents/{document_id}/reprocess", {
        params: { path: { document_id: documentId } },
      });
      if (error) throw error;
      const r = (data ?? {}) as Record<string, string>;
      return { document_id: r.document_id ?? documentId, status: r.status ?? "" };
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["documents"] });
    },
  });
}

export function useUpload() {
  const qc = useQueryClient();
  const base = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";
  return useMutation<{ document_id: string }, Error, File>({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${base}/api/upload`, { method: "POST", body: form });
      if (!res.ok) throw new Error(`Upload failed (${res.status})`);
      return (await res.json()) as { document_id: string };
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["documents"] });
    },
  });
}

/* ── Drive folder picker ───────────────────────────────────────── */

/** One selectable Drive folder. The folders endpoint returns an unnamed
 *  `{folder_id, name}` shape, so we model it here against the live contract. */
export interface DriveFolder {
  folder_id: string;
  name: string;
}

/** Request body for POST /api/google/folder — the form fields the route expects. */
export type SetFolderBody = components["schemas"]["Body_set_folder_api_google_folder_post"];

/** GET /api/google/folders — the Drive folders the connected account can watch.
 *  `enabled` lets the caller defer the fetch until the picker actually opens. */
export function useFolders(enabled: boolean) {
  return useQuery({
    queryKey: ["google-folders"],
    enabled,
    // Folder lists are cheap and the test account churns folders; don't serve stale.
    staleTime: 0,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/google/folders", {});
      if (error) throw error;
      // Response is { folders: [{folder_id, name}, ...] }; narrow to our shape.
      const raw = (data?.folders ?? []) as Array<Record<string, string>>;
      const folders: DriveFolder[] = [];
      for (const f of raw) {
        if (typeof f.folder_id === "string" && typeof f.name === "string") {
          folders.push({ folder_id: f.folder_id, name: f.name });
        }
      }
      return folders;
    },
  });
}

/** POST /api/google/folder — set the watched folder. The route reads
 *  form-encoded fields (`Form(...)`), so this serialises the body as
 *  `application/x-www-form-urlencoded` rather than the client default JSON. */
export function useSetFolder() {
  const qc = useQueryClient();
  return useMutation<DriveFolder, Error, DriveFolder>({
    mutationFn: async (folder: DriveFolder) => {
      const body: SetFolderBody = { folder_id: folder.folder_id, name: folder.name };
      const { data, error } = await api.POST("/api/google/folder", {
        body,
        bodySerializer: (b: SetFolderBody) => new URLSearchParams(b).toString(),
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
      });
      if (error) throw error;
      const r = (data ?? {}) as Record<string, string>;
      return { folder_id: r.folder_id ?? folder.folder_id, name: r.name ?? folder.name };
    },
    onSuccess: () => {
      // Flip the connection bar to "· <folder>" so the poller takes over.
      void qc.invalidateQueries({ queryKey: ["connections"] });
    },
  });
}

/** POST /api/google/disconnect — drop the stored Google connection so the owner can
 *  switch accounts. The backend best-effort revokes the grant then deletes the
 *  connection row (idempotent; documents are kept). On success we invalidate
 *  `["connections"]` (the bar falls back to "Connect Google Drive") and
 *  `["google-folders"]` (the now-stale folder list for the old account). */
export function useDisconnect() {
  const qc = useQueryClient();
  return useMutation<components["schemas"]["DisconnectResponse"], Error, void>({
    mutationFn: async () => {
      const { data, error } = await api.POST("/api/google/disconnect", {});
      if (error) throw error;
      return data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["connections"] });
      void qc.invalidateQueries({ queryKey: ["google-folders"] });
    },
  });
}

/* ── Review ────────────────────────────────────────────────────── */

export type ReviewListResponse = components["schemas"]["ReviewListResponse"];
export type ReviewItemOut = components["schemas"]["ReviewItemOut"];
export type ReviewContext = components["schemas"]["ReviewContext"];
export type ReviewStats = components["schemas"]["ReviewStats"];
export type ResolveRequest = components["schemas"]["ResolveRequest"];

/** Resolution action as used in the UI. Mapped to the backend's enum
 * (`accepted` | `corrected` | `rejected`) in {@link useResolve} — the API rejects
 * any other value with 422 "unknown action", so the mapping is load-bearing. */
export type ResolveAction = "accept" | "correct" | "reject";

/** UI verb → the exact action string the backend's `ResolveRequest` accepts. */
const RESOLVE_ACTION: Record<ResolveAction, "accepted" | "corrected" | "rejected"> = {
  accept: "accepted",
  correct: "corrected",
  reject: "rejected",
};

export interface ResolveVars {
  itemId: string;
  action: ResolveAction;
  /** Only sent for `correct`; loosely typed object per the schema. */
  correctedValue?: Record<string, unknown> | null;
}

export function useReviewQueue() {
  return useQuery({
    queryKey: ["review"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/review", {
        params: { query: { unresolved_only: true } },
      });
      if (error) throw error;
      return data;
    },
  });
}

export function useReviewStats() {
  return useQuery({
    queryKey: ["review-stats"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/review/stats", {});
      if (error) throw error;
      return data;
    },
  });
}

export function useResolve() {
  const qc = useQueryClient();
  return useMutation<components["schemas"]["ResolveResponse"], Error, ResolveVars>({
    mutationFn: async ({ itemId, action, correctedValue }: ResolveVars) => {
      const backendAction = RESOLVE_ACTION[action];
      const body: ResolveRequest =
        action === "correct"
          ? { action: backendAction, corrected_value: correctedValue ?? null }
          : { action: backendAction };
      const { data, error } = await api.POST("/api/review/{item_id}/resolve", {
        params: { path: { item_id: itemId } },
        body,
      });
      if (error) throw error;
      return data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["review"] });
      void qc.invalidateQueries({ queryKey: ["review-stats"] });
      void qc.invalidateQueries({ queryKey: ["returns"] });
    },
  });
}

/* ── Observability ─────────────────────────────────────────────── */

export type PipelineStats = components["schemas"]["PipelineStats"];
export type CostPerDocItem = components["schemas"]["CostPerDocItem"];
export type StageP95Item = components["schemas"]["StageP95Item"];
export type LlmStats = components["schemas"]["LlmStats"];
export type CostPerDayItem = components["schemas"]["CostPerDayItem"];
export type Totals = components["schemas"]["Totals"];
export type EvalsOverview = components["schemas"]["EvalsOverview"];
export type EvalRunSummary = components["schemas"]["EvalRunSummary"];
export type EvalRunResults = components["schemas"]["EvalRunResults"];
export type EvalRunListResponse = components["schemas"]["EvalRunListResponse"];
export type EvalRunOut = components["schemas"]["EvalRunOut"];
export type ConversationListResponse = components["schemas"]["ConversationListResponse"];
export type ConversationListItem = components["schemas"]["ConversationListItem"];
export type ConversationDetail = components["schemas"]["ConversationDetail"];
export type MessageOut = components["schemas"]["MessageOut"];
export type ClaimOut = components["schemas"]["ClaimOut"];
export type AskResponse = components["schemas"]["AskResponse"];
export type AskRequest = components["schemas"]["AskRequest"];
export type SqlRunOut = components["schemas"]["SqlRunOut"];
export type TraceDetail = components["schemas"]["TraceDetail"];
export type TraceMeta = components["schemas"]["TraceMeta"];
export type SpanNode = components["schemas"]["SpanNode"];
export type LlmCallOut = components["schemas"]["LlmCallOut"];

export function usePipelineStats() {
  return useQuery({
    queryKey: ["observability", "pipeline"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/observability/pipeline", {});
      if (error) throw error;
      return data;
    },
  });
}

export function useLlmStats() {
  return useQuery({
    queryKey: ["observability", "llm"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/observability/llm", {});
      if (error) throw error;
      return data;
    },
  });
}

export function useEvalsOverview() {
  return useQuery({
    queryKey: ["observability", "evals"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/observability/evals", {});
      if (error) throw error;
      return data;
    },
  });
}

export function useEvalRuns() {
  return useQuery({
    queryKey: ["eval-runs"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/evals", {});
      if (error) throw error;
      return data;
    },
  });
}

export function useConversations() {
  return useQuery({
    queryKey: ["conversations"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/conversations", {});
      if (error) throw error;
      return data;
    },
  });
}

export function useTrace(id?: string) {
  return useQuery({
    queryKey: ["trace", id ?? null],
    enabled: !!id,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/traces/{trace_id}", {
        params: { path: { trace_id: id as string } },
      });
      if (error) throw error;
      return data;
    },
  });
}

/* ── Ask ───────────────────────────────────────────────────────── */

/** GET /api/conversations/{id} — the chat thread for one conversation. */
export function useConversation(id?: string) {
  return useQuery({
    queryKey: ["conversation", id ?? null],
    enabled: !!id,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/conversations/{conversation_id}", {
        params: { path: { conversation_id: id as string } },
      });
      if (error) throw error;
      return data;
    },
  });
}

export interface AskVars {
  question: string;
  conversationId?: string | null;
}

/**
 * POST /api/ask — ask a grounded question. On success we invalidate the history
 * list, refresh the active conversation, and hand the (possibly new) conversation
 * id back to the caller so it can switch the thread to it.
 *
 * NOTE: a live answer needs an OPENAI_API_KEY on the API; without one the request
 * errors. Callers should surface that gracefully (the mutation just rejects).
 */
export function useAsk(onConversation?: (conversationId: string) => void) {
  const qc = useQueryClient();
  return useMutation<AskResponse, Error, AskVars>({
    mutationFn: async ({ question, conversationId }: AskVars) => {
      const body: AskRequest = { question, conversation_id: conversationId ?? null };
      const { data, error } = await api.POST("/api/ask", { body });
      if (error) throw error;
      return data;
    },
    onSuccess: (data) => {
      void qc.invalidateQueries({ queryKey: ["conversations"] });
      void qc.invalidateQueries({ queryKey: ["conversation", data.conversation_id] });
      onConversation?.(data.conversation_id);
    },
  });
}

/* ── Universe (Memo Builder) ───────────────────────────────────── */

export type DatasetList = components["schemas"]["DatasetList"];
export type DatasetSummary = components["schemas"]["DatasetSummary"];
export type DatasetDetail = components["schemas"]["DatasetDetail"];
export type DatasetFunds = components["schemas"]["DatasetFunds"];
export type UniverseFundRow = components["schemas"]["UniverseFundRow"];
export type HeaderMapping = components["schemas"]["HeaderMapping"];
export type ColumnMapping = components["schemas"]["ColumnMapping"];
export type ValidationReport = components["schemas"]["ValidationReport"];
export type ValidationIssue = components["schemas"]["ValidationIssue"];
export type ConfirmMappingBody = components["schemas"]["ConfirmMappingBody"];

/** Canonical mapping targets (runtime list for the <select>; type-checked against the schema union). */
export const CANONICAL_FIELDS = [
  "fund_name", "strategy", "management_fee_pct", "incentive_fee_pct",
  "redemption_frequency", "notice_days", "gate_pct", "lockup_months",
  "aum_musd", "notes", "return_month", "ignore",
] as const satisfies readonly ColumnMapping["canonical"][];

/**
 * Human labels for the canonical fields. The canonical snake_case stays the
 * value sent to the API; this map is presentation-only and is shared by both the
 * read-only mapping table and the editable <select> so they never drift.
 */
export const FIELD_LABELS: Record<ColumnMapping["canonical"], string> = {
  fund_name: "Fund name",
  strategy: "Strategy",
  management_fee_pct: "Management fee %",
  incentive_fee_pct: "Incentive fee %",
  redemption_frequency: "Redemption frequency",
  notice_days: "Notice (days)",
  gate_pct: "Gate %",
  lockup_months: "Lock-up (months)",
  aum_musd: "AUM ($mm)",
  notes: "Notes",
  return_month: "Return month",
  ignore: "Ignore column",
};

/** Display label for a canonical field, tolerant of an unknown value. */
export function fieldLabel(canonical: ColumnMapping["canonical"]): string {
  return FIELD_LABELS[canonical] ?? canonical;
}

const IN_FLIGHT = new Set(["received", "processing"]);

export function useDatasets() {
  return useQuery({
    queryKey: ["datasets"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/universe", {});
      if (error) throw error;
      return data;
    },
    // poll while any dataset is mid-pipeline; B has no SSE (by design — fast jobs)
    refetchInterval: (q) =>
      q.state.data?.items.some((d) => IN_FLIGHT.has(d.status)) ? 2500 : false,
  });
}

export function useDataset(id?: string) {
  return useQuery({
    queryKey: ["dataset", id ?? null],
    enabled: !!id,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/universe/{dataset_id}", {
        params: { path: { dataset_id: id as string } },
      });
      if (error) throw error;
      return data;
    },
    refetchInterval: (q) =>
      q.state.data && IN_FLIGHT.has(q.state.data.status) ? 2000 : false,
  });
}

export function useDatasetFunds(id?: string, enabled = true) {
  return useQuery({
    queryKey: ["dataset-funds", id ?? null],
    enabled: !!id && enabled,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/universe/{dataset_id}/funds", {
        params: { path: { dataset_id: id as string } },
      });
      if (error) throw error;
      return data;
    },
  });
}

export function useUploadUniverse() {
  const qc = useQueryClient();
  const base = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";
  return useMutation<{ dataset_id: string; status: string }, Error, File>({
    mutationFn: async (file: File) => {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch(`${base}/api/universe`, { method: "POST", body: form });
      if (!res.ok) throw new Error(`Upload failed (${res.status})`);
      return (await res.json()) as { dataset_id: string; status: string };
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["datasets"] }),
  });
}

/* ── Universe Drive watch (mirrors Documents' connection bar) ───── */

export type UniverseWatchStatus = components["schemas"]["UniverseWatchStatus"];
export type UniverseSyncResult = components["schemas"]["UniverseSyncResult"];

/** Request body for POST /api/universe/watch — the form fields the route expects
 *  (identical shape to Option A's set-folder body). */
export type SetUniverseWatchBody =
  components["schemas"]["Body_set_universe_watch_api_universe_watch_post"];

/**
 * GET /api/universe/watch — the watched CSV folder + shared-connection status.
 * `connected` reflects the shared GoogleConnection (same one Option A uses);
 * `status` is "active" | "stale" | "disconnected"; `folder_id`/`folder_name`
 * are null until a folder is picked. Drives {@link UniverseConnectionBar}.
 */
export function useUniverseWatch() {
  return useQuery({
    queryKey: ["universe-watch"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/universe/watch", {});
      if (error) throw error;
      return data;
    },
  });
}

/**
 * POST /api/universe/watch — set the watched universe folder. Like Option A's
 * {@link useSetFolder} the route reads form-encoded fields (`Form(...)`), so the
 * body is serialised as `application/x-www-form-urlencoded` (mirrored verbatim).
 * Takes the shared {@link DriveFolder} shape so the reused FolderPicker can call
 * it uniformly. On success the watch status flips to "· <folder>".
 */
export function useSetUniverseFolder() {
  const qc = useQueryClient();
  return useMutation<DriveFolder, Error, DriveFolder>({
    mutationFn: async (folder: DriveFolder) => {
      const body: SetUniverseWatchBody = { folder_id: folder.folder_id, name: folder.name };
      const { data, error } = await api.POST("/api/universe/watch", {
        body,
        bodySerializer: (b: SetUniverseWatchBody) => new URLSearchParams(b).toString(),
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
      });
      if (error) throw error;
      const r = (data ?? {}) as Record<string, string>;
      return { folder_id: r.folder_id ?? folder.folder_id, name: r.name ?? folder.name };
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["universe-watch"] });
    },
  });
}

/**
 * POST /api/universe/sync (202) — poll the watched folder once, ingesting any new
 * universe CSVs. Returns `{ created, superseded, skipped }`. On success we
 * invalidate the watch status AND the datasets list so freshly-ingested Drive
 * datasets appear in the table.
 */
export function useUniverseSync() {
  const qc = useQueryClient();
  return useMutation<UniverseSyncResult, Error, void>({
    mutationFn: async () => {
      const { data, error } = await api.POST("/api/universe/sync", {});
      if (error) throw error;
      return data;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["universe-watch"] });
      void qc.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
}

export function useConfirmMapping(datasetId: string) {
  const qc = useQueryClient();
  return useMutation<{ dataset_id: string; status: string }, Error, ConfirmMappingBody>({
    mutationFn: async (body) => {
      const { data, error } = await api.POST("/api/universe/{dataset_id}/mapping", {
        params: { path: { dataset_id: datasetId } },
        body,
      });
      if (error) throw error;
      return data as { dataset_id: string; status: string };
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["dataset", datasetId] });
      void qc.invalidateQueries({ queryKey: ["dataset-funds", datasetId] });
      void qc.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
}

/* ── Memo Builder: dashboard/mandates/memos ────────────────────── */

export type MetricsTable = components["schemas"]["MetricsTable"];
export type MetricRow = components["schemas"]["MetricRow"];
export type MetricValue = components["schemas"]["MetricValue"];
export type MetricFlags = components["schemas"]["MetricFlags"];
export type BenchmarkInfo = components["schemas"]["BenchmarkInfo"];
export type FundSeries = components["schemas"]["FundSeries"];
export type BenchmarkStatusList = components["schemas"]["BenchmarkStatusList"];
export type BenchmarkStatus = components["schemas"]["BenchmarkStatus"];
export type CreateMandateBody = components["schemas"]["CreateMandateBody"];
export type MandateParamsIn = components["schemas"]["MandateParamsIn"];
export type MandateSummary = components["schemas"]["MandateSummary"];
export type MandateDetail = components["schemas"]["MandateDetail"];
export type MandateList = components["schemas"]["MandateList"];
export type MandateListItem = components["schemas"]["MandateListItem"];
export type ScreeningResult = components["schemas"]["ScreeningResult"];
export type EffectiveLiquidityOut = components["schemas"]["EffectiveLiquidityOut"];
export type FailedFilterOut = components["schemas"]["FailedFilterOut"];
export type RedFlagOut = components["schemas"]["RedFlagOut"];
export type KeyMetrics = components["schemas"]["KeyMetrics"];
export type MemoList = components["schemas"]["MemoList"];
export type MemoListItem = components["schemas"]["MemoListItem"];
export type MemoDetail = components["schemas"]["MemoDetail"];
export type MemoStats = components["schemas"]["MemoStats"];
export type SectionDetail = components["schemas"]["SectionDetail"];
export type BlockDetail = components["schemas"]["BlockDetail"];
export type ClaimDetail = components["schemas"]["ClaimDetail"];
export type ClaimRefOut = components["schemas"]["ClaimRefOut"];
export type FactEvidence = components["schemas"]["FactEvidence"];
export type FieldEvidence = components["schemas"]["FieldEvidence"];
export type BenchmarkEvidence = components["schemas"]["BenchmarkEvidence"];

/** GET /api/universe/{dataset_id}/metrics — the funds × metrics table for a ready dataset. */
export function useDatasetMetrics(id?: string) {
  return useQuery({
    queryKey: ["dataset-metrics", id ?? null],
    enabled: !!id,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/universe/{dataset_id}/metrics", {
        params: { path: { dataset_id: id as string } },
      });
      if (error) throw error;
      return data;
    },
  });
}

/** GET /api/universe/{dataset_id}/funds/{fund_id}/series — wealth/drawdown/returns for the drill-in. */
export function useFundSeries(datasetId?: string, fundId?: string) {
  return useQuery({
    queryKey: ["fund-series", datasetId ?? null, fundId ?? null],
    enabled: !!datasetId && !!fundId,
    queryFn: async () => {
      const { data, error } = await api.GET(
        "/api/universe/{dataset_id}/funds/{fund_id}/series",
        { params: { path: { dataset_id: datasetId as string, fund_id: fundId as string } } },
      );
      if (error) throw error;
      return data;
    },
  });
}

/** GET /api/benchmarks — the available benchmark series + their freshness. */
export function useBenchmarks() {
  return useQuery({
    queryKey: ["benchmarks"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/benchmarks", {});
      if (error) throw error;
      return data;
    },
  });
}

/**
 * POST /api/universe/{dataset_id}/recompute — re-run metrics for a dataset (202).
 * On success we invalidate the metrics table (and the dataset, which carries
 * status) so the table refreshes once the recompute lands.
 */
export function useRecompute(datasetId: string) {
  const qc = useQueryClient();
  return useMutation<{ [key: string]: string }, Error, void>({
    mutationFn: async () => {
      const { data, error } = await api.POST("/api/universe/{dataset_id}/recompute", {
        params: { path: { dataset_id: datasetId } },
      });
      if (error) throw error;
      return (data ?? {}) as { [key: string]: string };
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["dataset-metrics", datasetId] });
      void qc.invalidateQueries({ queryKey: ["dataset", datasetId] });
    },
  });
}

/**
 * POST /api/mandates — run a mandate screening. Returns the summary (mandate_id +
 * pass counts); callers fetch the full results via {@link useMandate}. On success
 * we invalidate the dataset's mandate list so the prior-mandates panel refreshes.
 */
export function useCreateMandate() {
  const qc = useQueryClient();
  return useMutation<MandateSummary, Error, CreateMandateBody>({
    mutationFn: async (body) => {
      const { data, error } = await api.POST("/api/mandates", { body });
      if (error) throw error;
      return data;
    },
    onSuccess: (summary) => {
      void qc.invalidateQueries({ queryKey: ["mandates", summary.dataset_id] });
    },
  });
}

/** GET /api/mandates/{mandate_id} — full screening results for one mandate. */
export function useMandate(id?: string) {
  return useQuery({
    queryKey: ["mandate", id ?? null],
    enabled: !!id,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/mandates/{mandate_id}", {
        params: { path: { mandate_id: id as string } },
      });
      if (error) throw error;
      return data;
    },
  });
}

/** GET /api/mandates?dataset_id=… — prior mandates for a dataset (newest first). */
export function useMandates(datasetId?: string) {
  return useQuery({
    queryKey: ["mandates", datasetId ?? null],
    enabled: !!datasetId,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/mandates", {
        params: { query: { dataset_id: datasetId as string } },
      });
      if (error) throw error;
      return data;
    },
  });
}

export interface MemoFilters {
  datasetId?: string;
  mandateId?: string;
}

/** GET /api/memos — the memo list, optionally filtered by dataset and/or mandate. */
export function useMemos(filters: MemoFilters = {}) {
  return useQuery({
    queryKey: ["memos", filters.datasetId ?? null, filters.mandateId ?? null],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/memos", {
        params: {
          query: {
            dataset_id: filters.datasetId ?? null,
            mandate_id: filters.mandateId ?? null,
          },
        },
      });
      if (error) throw error;
      return data;
    },
  });
}

/**
 * GET /api/memos/{memo_id} — one memo with its sections, claims, and stats.
 * Named `useMemoDetail` to avoid colliding with React's `useMemo`.
 */
export function useMemoDetail(memoId?: string) {
  return useQuery({
    queryKey: ["memo", memoId ?? null],
    enabled: !!memoId,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/memos/{memo_id}", {
        params: { path: { memo_id: memoId as string } },
      });
      if (error) throw error;
      return data;
    },
  });
}
