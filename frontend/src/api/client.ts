import type {
  ChatMessage,
  Distribution,
  HealthInfo,
  LlmProvider,
  LlmSettings,
  SessionDetail,
  SessionSummary,
  StreamEvent,
  TablePreview,
} from "../types";

const BASE = "/api";

async function parseError(res: Response): Promise<string> {
  try {
    const data = await res.json();
    if (typeof data?.detail === "string") return data.detail;
    if (typeof data?.error === "string") return data.error;
  } catch {
    // ignore
  }
  return `Anfrage fehlgeschlagen (HTTP ${res.status}).`;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    throw new Error(await parseError(res));
  }
  return (await res.json()) as T;
}

export const api = {
  confirmFormat: (id: string, check: import("../types").FormatCheck, alternative: boolean) =>
    requestJson<SessionDetail>(`${BASE}/sessions/${encodeURIComponent(id)}/format`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ table: check.table, column: check.column, kind: check.kind, alternative }),
    }),
  reanalyze: (id: string) =>
    requestJson<SessionDetail>(`${BASE}/sessions/${encodeURIComponent(id)}/reanalyze`, { method: "POST" }),
  compare: (id: string, table: string, group: string, metric: string, method: string, denominator?: string, forecast = false,
            filter?: { column: string; value: string }) =>
    requestJson<ChatMessage>(`${BASE}/sessions/${encodeURIComponent(id)}/compare`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ table, group, metric, method, denominator, forecast,
        filter_column: filter?.column, filter_value: filter?.value }),
    }),
  distribution: (id: string, table: string, column: string, signal: AbortSignal) =>
    requestJson<Distribution>(
      `${BASE}/sessions/${encodeURIComponent(id)}/tables/${encodeURIComponent(table)}/distribution?column=${encodeURIComponent(column)}`,
      { signal }
    ),
  health: (): Promise<HealthInfo> => requestJson<HealthInfo>(`${BASE}/health`),

  getSettings: (): Promise<LlmSettings> => requestJson<LlmSettings>(`${BASE}/settings`),

  updateSettings: (payload: {
    provider?: LlmProvider;
    fast_model?: string;
    deep_model?: string;
    fallback_model?: string;
    gemini_api_key?: string;
    openai_api_key?: string;
    ollama_base_url?: string;
    openai_base_url?: string;
  }): Promise<LlmSettings> =>
    requestJson<LlmSettings>(`${BASE}/settings`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  listSessions: async (): Promise<SessionSummary[]> => {
    const data = await requestJson<{ sessions: SessionSummary[] }>(`${BASE}/sessions`);
    return data.sessions;
  },

  getSession: async (sessionId: string): Promise<SessionDetail> => {
    const session = await requestJson<SessionDetail>(`${BASE}/sessions/${encodeURIComponent(sessionId)}`);
    if (session.files[0]?.filename === "nordlicht_handel_demo.duckdb" && session.files[0].size_bytes === 0) {
      const { default: examples } = await import("../components/examples.json");
      for (const msg of session.messages) {
        const demo = examples.find(e => e.question === msg.question && e.code === (msg.python_code || msg.sql));
        if (demo && msg.success) msg.answer = demo.insight;
      }
    }
    return session;
  },

  deleteSession: (sessionId: string): Promise<{ deleted: boolean }> =>
    requestJson<{ deleted: boolean }>(`${BASE}/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
    }),

  uploadFiles: (files: File[]): Promise<SessionDetail> => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return requestJson<SessionDetail>(`${BASE}/upload`, {
      method: "POST",
      body: form,
    });
  },

  importPaste: (text: string, tableName: string): Promise<SessionDetail> =>
    requestJson<SessionDetail>(`${BASE}/import/paste`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, table_name: tableName || "eingefuegte_daten" }),
    }),

  importUrl: (url: string, title?: string): Promise<SessionDetail> =>
    requestJson<SessionDetail>(`${BASE}/import/url`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, title }),
    }),

  importDatabase: (payload: {
    db_type: "postgres" | "mysql" | "sqlite";
    connection_string: string;
    tables?: string[];
    title?: string;
  }): Promise<SessionDetail> =>
    requestJson<SessionDetail>(`${BASE}/import/database`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  addFilesToSession: (sessionId: string, files: File[]): Promise<SessionDetail> => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return requestJson<SessionDetail>(
      `${BASE}/sessions/${encodeURIComponent(sessionId)}/files`,
      { method: "POST", body: form }
    );
  },

  createDemo: (): Promise<SessionDetail> =>
    requestJson<SessionDetail>(`${BASE}/demo`, { method: "POST" }),

  updateContext: (
    sessionId: string,
    payload: { title?: string; semantic_context?: string }
  ): Promise<{ session_id: string; title: string; semantic_context: string; updated_at: string }> =>
    requestJson(`${BASE}/sessions/${encodeURIComponent(sessionId)}/context`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteMessage: (sessionId: string, messageId: string): Promise<{ deleted: boolean }> =>
    requestJson<{ deleted: boolean }>(
      `${BASE}/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}`,
      { method: "DELETE" }
    ),

  togglePinMessage: (
    sessionId: string,
    messageId: string,
    pinned?: boolean
  ): Promise<{ message_id: string; pinned: boolean }> =>
    requestJson(
      `${BASE}/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/pin`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pinned }),
      }
    ),

  previewTable: (
    sessionId: string,
    tableName: string,
    limit = 50,
    offset = 0
  ): Promise<TablePreview> =>
    requestJson<TablePreview>(
      `${BASE}/sessions/${encodeURIComponent(sessionId)}/tables/${encodeURIComponent(tableName)}/preview?limit=${limit}&offset=${offset}`
    ),

  runSql: (
    sessionId: string,
    sql: string,
    options?: { save_to_history?: boolean; label?: string }
  ): Promise<ChatMessage> =>
    requestJson<ChatMessage>(`${BASE}/sessions/${encodeURIComponent(sessionId)}/sql`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sql,
        save_to_history: options?.save_to_history ?? false,
        label: options?.label,
      }),
    }),

  runPython: (
    sessionId: string,
    code: string,
    options?: { save_to_history?: boolean; label?: string }
  ): Promise<ChatMessage> =>
    requestJson<ChatMessage>(`${BASE}/sessions/${encodeURIComponent(sessionId)}/python`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        code,
        save_to_history: options?.save_to_history ?? false,
        label: options?.label,
      }),
    }),

  exportQuery: async (
    sessionId: string,
    payload: {
      sql?: string;
      columns?: string[];
      rows?: (string | number | boolean | null)[][];
      format: "csv" | "json";
      filename?: string;
    }
  ): Promise<void> => {
    const fname = payload.filename || "datachat_export";
    const res = await fetch(`${BASE}/sessions/${encodeURIComponent(sessionId)}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sql: payload.sql || undefined,
        columns: payload.columns,
        rows: payload.rows,
        format: payload.format,
        filename: fname,
      }),
    });
    if (!res.ok) {
      throw new Error(await parseError(res));
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${fname}.${payload.format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  queryStream: async (
    sessionId: string,
    question: string,
    mode: "fast" | "deep",
    onEvent: (event: StreamEvent) => void,
    signal?: AbortSignal
  ): Promise<void> => {
    const res = await fetch(`${BASE}/query/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, question, mode }),
      signal,
    });
    if (!res.ok) {
      throw new Error(await parseError(res));
    }
    if (!res.body) {
      throw new Error("Streaming wird vom Browser nicht unterstützt.");
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
      let completed = false;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() ?? "";
      for (const chunk of chunks) {
        const line = chunk.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
          const event = JSON.parse(line.slice(6)) as StreamEvent;
          completed ||= event.type === "done" || event.type === "error";
          onEvent(event);
      }
    }
      if (!completed) throw new Error("Die Verbindung wurde unterbrochen. Bitte versuche es erneut.");
  },
};
