export interface Distribution {
  distinct?: number | null;
  kind: "number" | "category" | "month" | "year";
  count: number;
  other: number;
  summary: { median?: number; average?: number; min?: number; max?: number };
  groups: { label: string | number; end: number | null; count: number }[];
}

export type LlmProvider = "gemini" | "ollama" | "openai_compatible";

export interface HealthInfo {
  status: string;
  service: string;
  version: string;
  provider: LlmProvider;
  api_key_configured: boolean;
  models: {
    fast: string;
    deep: string;
  };
  max_upload_mb: number;
  features?: {
    python_sandbox: boolean;
    multi_provider: boolean;
    data_health: boolean;
  };
}

export interface LlmSettings {
  gemini_fallback_model?: string;
  fallback_model?: string;
  provider: LlmProvider;
  configured: boolean;
  fast_model: string;
  deep_model: string;
  gemini_api_key_set: boolean;
  gemini_api_key_masked: string;
  openai_api_key_set: boolean;
  openai_api_key_masked: string;
  ollama_base_url: string;
  openai_base_url: string;
}

export interface ColumnProfile {
  name: string;
  type: string;
  is_numeric: boolean;
  is_temporal: boolean;
  unique_count: number;
  null_pct: number;
  min: string | null;
  max: string | null;
  avg: string | null;
  top_values: string[];
}

export interface ImportFinding {
  kind: "trend" | "concentration";
  title: string;
  text: string;
  question: string;
}

export interface TableProfile {
  name: string;
  row_count: number;
  column_count: number;
  columns: ColumnProfile[];
}

export interface RelationshipInfo {
  from_table: string;
  from_column: string;
  to_table: string;
  to_column: string;
  source: string;
  sql: string;
}

export interface DataHealthIssue {
  severity: "high" | "warn" | "info";
  category: string;
  table: string;
  column: string | null;
  message: string;
}

export interface DataHealth {
  score: number;
  issues: DataHealthIssue[];
}

export interface SessionFileInfo {
  filename: string;
  size_bytes: number;
  tables: string[];
}

type ChartUnit = "currency" | "money" | "percent" | "number" | "USD" | "GBP" | "CHF" | "INR" | "$" | "¥";

export interface KpiItem {
  label: string;
  value: string | number;
  is_numeric: boolean;
  unit?: ChartUnit | "text";
}

export interface HeatmapData {
  x_labels: string[];
  y_labels: string[];
  points: [number, number, number][];
  min: number;
  max: number;
  diverging?: boolean;
}

export interface GaugeSegment {
  name: string;
  value: number;
}

export interface GaugeData {
  value: number;
  label: string;
  segments: GaugeSegment[];
}

export type ChartType =
  | "kpi"
  | "gauge"
  | "bar"
  | "stacked_bar"
  | "line"
  | "area"
  | "combo"
  | "pie"
  | "scatter"
  | "heatmap"
  | "treemap"
  | "histogram"
  | "waterfall"
  | "none";

export interface ChartConfig {
  type: ChartType;
  data: Record<string, string | number | null>[];
  x_key: string;
  y_keys: string[];
  secondary_y_key?: string | null;
  units?: Record<string, ChartUnit>;
  horizontal?: boolean;
  available_types?: ChartType[];
  kpis?: KpiItem[];
  heatmap?: HeatmapData | null;
  gauge?: GaugeData | null;
}

export interface ToolStep {
  tool: string;
  summary: string;
  sql?: string;
  python_code?: string;
  duration_ms?: number;
  row_count?: number;
  ok: boolean;
  error?: string | null;
  warning?: string | null;
}

export interface TableData {
  columns: string[];
  rows: (string | number | boolean | null)[][];
}

export interface ResultArtifact {
  id: string;
  kind: "sql" | "python" | "forecast";
  insights?: ResultInsights;
  title: string;
  sql: string;
  python_code?: string | null;
  duration_ms: number;
  total_rows: number;
  truncated: boolean;
  warning?: string | null;
  metrics?: Record<string, unknown> | null;
  stat_test?: StatTest | null;
  chart: ChartConfig;
  table: TableData;
}

/** Ergebnis von compare_groups / compare_shares (Backend: services/stat_tools.py). */
export interface StatTest {
  kind: "groups" | "shares";
  value_label: string;
  group_label: string;
  unit: string;
  diff_unit: string;
  verdict: "yes" | "no" | "unclear";
  headline: string;
  summary: string;
  chance: string;
  effect: { name: string; value: number; label: string; share_pct?: number };
  tests: { name: string; statistic: number | null; p: number }[];
  groups: { name: string; n: number; value: number; low: number; high: number; median?: number; hits?: number }[];
  pairs: { a: string; b: string; diff: number; low: number; high: number; p: number }[];
  max_plausible_diff: number | null;
  n: number;
  digits: number;
  notes: string[];
}

export interface ResultInsights {
  cards: {label: string; value: string; context: string}[];
  notes: string[];
}

export interface ChatMessage {
  fallback_from?: string;
  fallback_reason?: string;
  id: string;
  created_at: string;
  question: string;
  mode: "fast" | "deep" | "sql" | "python";
  model: string;
  success: boolean;
  error: string | null;
  warning?: string | null;
  sql: string;
  python_code?: string | null;
  answer: string;
  chart: ChartConfig;
  table: TableData;
  artifacts?: ResultArtifact[];
  total_rows: number;
  truncated: boolean;
  duration_ms: number;
  steps: ToolStep[];
  followups: string[];
  pinned?: boolean;
  /** Nur während des Streamings: Werte, wegen derer die erste Fassung verworfen wurde. */
  revision?: string[];
  revision_draft?: string;
  usage?: {
    requests: number; llm_ms: number; total_ms: number; wait_ms?: number; prompt_tokens: number;
    cached_tokens: number; completion_tokens: number; cost: number; tool_result_chars: number;
  };
}

export interface SessionSummary {
  session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  table_count: number;
  row_count: number;
  table_names: string[];
  file_count: number;
  message_count: number;
}

export interface FormatCheck {
  table: string;
  column: string;
  kind: "percent" | "mixed" | "date" | "thousands" | "header" | "summary";
  sample: string;
  current?: string;
  alternative?: string;
  selected?: string;
  result?: string;
}

export interface SessionDetail {
  format_checks?: FormatCheck[];
  session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  filename: string;
  files: SessionFileInfo[];
  table_count: number;
  row_count: number;
  table_names: string[];
  profile: {
    tables: TableProfile[];
    relationships: RelationshipInfo[];
    findings?: ImportFinding[];
  };
  data_health: DataHealth;
  schema_prompt: string;
  starter_questions: string[];
  semantic_context: string;
  messages: ChatMessage[];
}

export interface TablePreview {
  table_name: string;
  columns: string[];
  rows: (string | number | boolean | null)[][];
  offset: number;
  limit: number;
  total_rows: number;
  duration_ms: number;
}

export type StreamEvent =
  | { type: "status"; step: string; detail: string; values?: string[] }
  | ({ type: "tool_step" } & ToolStep)
  | ({ type: "result_data" } & ResultArtifact)
  | { type: "answer_delta"; text: string }
  | { type: "done"; message: ChatMessage }
  | { type: "error"; error: string };
