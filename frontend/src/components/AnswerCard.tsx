import { lazy, Suspense, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronRight,
  Code2,
  Cpu,
  FlaskConical,
  Info,
  Layers,
  Pin,
  RotateCcw,
  Terminal,
  Trash2,
  User,
  XCircle,
} from "lucide-react";
import type { ChatMessage, ResultArtifact } from "../types";
import { DataTable } from "./DataTable";
import { Findings } from "./Findings";
import { StatCard } from "./StatCard";
import { SqlEditor } from "./SqlEditor";

const ChartView = lazy(() => import("./ChartView"));

interface Props {
  sessionId: string;
  message: ChatMessage;
  streamingStatus?: string | null;
  onFollowupClick?: (question: string) => void;
  onRerunSql?: (messageId: string, newSql: string) => Promise<void>;
  onTogglePin?: (messageId: string) => void;
  onDelete?: (messageId: string) => void;
  onRegenerate?: (question: string) => void;
}

function renderInline(text: string): ReactNode[] {
  const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  const parts = text.split(tokenRe);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold" style={{ color: "var(--text-primary)" }}>
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={idx}
          className="px-1.5 py-0.5 rounded text-[12.5px] font-mono border"
          style={{
            background: "var(--bg-subtle)",
            borderColor: "var(--border)",
            color: "var(--text-primary)",
          }}
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <span key={idx}>{part}</span>;
  });
}

function MarkdownText({ text }: { text: string }) {
  const lines = text.split("\n");
  const blocks: ReactNode[] = [];
  let listItems: string[] = [];

  const flushList = (keyPrefix: string) => {
    if (!listItems.length) return;
    blocks.push(
      <ul key={`${keyPrefix}-ul`} className="list-disc pl-5 space-y-1.5 my-2">
        {listItems.map((item, i) => (
          <li key={i} className="text-[14.5px] leading-relaxed" style={{ color: "var(--text-primary)" }}>
            {renderInline(item)}
          </li>
        ))}
      </ul>
    );
    listItems = [];
  };

  lines.forEach((rawLine, i) => {
    const line = rawLine.trim();
    if (!line) {
      flushList(`b-${i}`);
      return;
    }
    if (/^[-•*]\s+/.test(line)) {
      listItems.push(line.replace(/^[-•*]\s+/, ""));
      return;
    }
    flushList(`p-${i}`);
    if (line.startsWith("### ")) {
      blocks.push(
        <h4 key={i} className="font-semibold text-sm mt-3 mb-1" style={{ color: "var(--text-primary)" }}>
          {renderInline(line.slice(4))}
        </h4>
      );
    } else if (line.startsWith("## ")) {
      blocks.push(
        <h3 key={i} className="font-bold text-base mt-3 mb-1" style={{ color: "var(--text-primary)" }}>
          {renderInline(line.slice(3))}
        </h3>
      );
    } else {
      blocks.push(
        <p key={i} className="text-[14.5px] leading-relaxed my-1.5" style={{ color: "var(--text-primary)" }}>
          {renderInline(line)}
        </p>
      );
    }
  });
  flushList("end");
  return <div>{blocks}</div>;
}

// Erste Zeile ist die direkte Antwort, der Rest die ausführliche Begründung.
export function splitAnswer(text: string): { lead: string; rest: string } {
  const lines = text.split("\n");
  const first = lines.findIndex((l) => l.trim());
  if (first < 0) return { lead: "", rest: "" };
  const lead = lines[first].trim();
  if (/^([-•*]\s+|#)/.test(lead)) return { lead: "", rest: text.trim() };
  return { lead: lead.replace(/^\*\*(.+)\*\*$/, "$1"), rest: lines.slice(first + 1).join("\n").trim() };
}

function Disclosure({ open, onToggle, icon, children }: { open: boolean; onToggle: () => void; icon?: ReactNode; children: ReactNode }) {
  return (
    <button type="button" onClick={onToggle} aria-expanded={open} className="answer-toggle">
      <ChevronRight className="w-3.5 h-3.5 transition-transform" style={{ transform: open ? "rotate(90deg)" : "none" }} />
      {icon}
      <span>{children}</span>
    </button>
  );
}

const seconds = (ms: number) => (ms / 1000).toLocaleString("de-DE", { maximumFractionDigits: 1 }) + " s";

// Eine Zeile für Nachprüfende: wie lange, wie viele Modellanfragen, was es gekostet hat.
function runSummary(message: ChatMessage): string {
  const model = message.model?.replace(/^(gemini|openai_compatible|ollama):/, "");
  const u = message.usage;
  if (!u) return `${model} · Rechenzeit der Abfragen ${message.duration_ms} ms`;
  return [
    model,
    `Gesamt ${seconds(u.total_ms)}`,
    u.wait_ms ? `davon ${seconds(u.wait_ms)} Warten auf ausgefallenes Modell` : "",
    `Modell ${seconds(u.llm_ms)} in ${u.requests} ${u.requests === 1 ? "Anfrage" : "Anfragen"}`,
    `Abfragen ${message.duration_ms} ms`,
    u.prompt_tokens ? `${u.prompt_tokens.toLocaleString("de-DE")} Tokens gelesen (${Math.round(100 * u.cached_tokens / u.prompt_tokens)} % aus Cache), ${u.completion_tokens.toLocaleString("de-DE")} geschrieben` : "",
    u.cost ? `${u.cost.toLocaleString("de-DE", { maximumFractionDigits: 4 })} $` : "",
  ].filter(Boolean).join(" · ");
}

function PythonCodeViewer({ code }: { code: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-2.5">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1.5 text-xs font-mono transition-colors"
        style={{ color: "var(--text-tertiary)" }}
      >
        <ChevronRight
          className="w-3.5 h-3.5 transition-transform"
          style={{ transform: open ? "rotate(90deg)" : "none" }}
        />
        <Code2 className="w-3.5 h-3.5" />
        <span>Python-Analyse anzeigen</span>
      </button>
      {open && (
        <pre
          className="mt-2 p-3.5 rounded-xl border font-mono text-xs leading-relaxed overflow-x-auto anim-fade-in"
          style={{
            background: "var(--bg-subtle)",
            borderColor: "var(--border)",
            color: "var(--text-primary)",
          }}
        >
          {code}
        </pre>
      )}
    </div>
  );
}

export function AnswerCard({
  sessionId,
  message,
  streamingStatus,
  onFollowupClick,
  onRerunSql,
  onTogglePin,
  onDelete,
  onRegenerate,
}: Props) {
  const [stepsOpen, setStepsOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [notesOpen, setNotesOpen] = useState(false);
  const [tab, setTab] = useState(0);
  const [touchX, setTouchX] = useState<number | null>(null);
  const isStreaming = Boolean(streamingStatus);

  // Normalisiere Artefakte (unterstützt 1..4 Visualisierungen pro Antwort)
  const artifacts: ResultArtifact[] =
    message.artifacts && message.artifacts.length > 0
      ? message.artifacts
      : message.chart?.type !== "none" || message.table?.columns?.length
        ? [
            {
              id: `${message.id}-main`,
              kind: message.python_code ? "python" : "sql",
              title: "",
              sql: message.sql,
              python_code: message.python_code,
              duration_ms: message.duration_ms,
              total_rows: message.total_rows,
              truncated: message.truncated,
              warning: message.warning,
              chart: message.chart,
              table: message.table,
            },
          ]
        : [];
  // Das letzte Artefakt ist das Endergebnis und steht vorne, Zwischenschritte folgen als Reiter.
  const primary = artifacts[artifacts.length - 1];
  const ordered = artifacts.length > 1 ? [primary, ...artifacts.slice(0, -1)] : artifacts;
  const active = Math.min(tab, Math.max(ordered.length - 1, 0));
  const tabTitle = (art: ResultArtifact, idx: number) =>
    art.title && art.title !== message.question ? art.title : idx === 0 ? "Ergebnis" : `Zwischenschritt ${idx}`;
  const move = (step: number) => setTab((active + step + ordered.length) % ordered.length);

  const { lead, rest } = splitAnswer(message.answer || "");
  const modelName = message.model?.replace(/^(gemini|openai_compatible|ollama):/, "");
  const notes: string[] = [];
  if (message.fallback_from) {
    notes.push(message.steps?.some((s) => s.tool === "fallback")
      ? `${message.fallback_from} fiel während der Analyse aus. Die Berechnungen sind vollständig, den Text hat ${modelName} geschrieben.`
      : `${message.fallback_from} war nicht verfügbar${message.fallback_reason ? ` (${message.fallback_reason})` : ""}. Diese Antwort stammt von ${modelName}.`);
  }
  if (message.revision && !isStreaming) {
    notes.push(`Eine erste Fassung nannte ${message.revision.length ? message.revision.join(", ") : "Werte"} ohne Berechnung und wurde verworfen. Diese Antwort ist nachgerechnet.`);
  }

  return (
    <article
      className="rounded-2xl border overflow-clip anim-fade-up transition-shadow"
      style={{
        background: "var(--surface)",
        borderColor: message.pinned ? "var(--accent-border)" : "var(--border)",
        boxShadow: "var(--shadow-sm)",
      }}
    >
      {/* Frage-Header, bleibt beim Scrollen sichtbar */}
      <div
        className="answer-head px-5 py-3.5 border-b flex items-start justify-between gap-3"
        style={{ background: "var(--bg-subtle)", borderColor: "var(--border)" }}
      >
        <div className="flex items-start gap-3 min-w-0">
          <div
            className="w-6 h-6 rounded-lg flex items-center justify-center shrink-0 mt-0.5"
            style={{
              background:
                message.mode === "sql" || message.mode === "python"
                  ? "var(--accent)"
                  : "var(--text-primary)",
              color: message.mode === "sql" || message.mode === "python" ? "#ffffff" : "var(--bg)",
            }}
          >
            {message.mode === "sql" ? (
              <Terminal className="w-3.5 h-3.5" />
            ) : message.mode === "python" ? (
              <FlaskConical className="w-3.5 h-3.5" />
            ) : (
              <User className="w-3.5 h-3.5" />
            )}
          </div>
          <h3
            className="font-semibold text-[14.5px] leading-snug tracking-tight break-words"
            style={{ color: "var(--text-primary)" }}
          >
            {message.question}
          </h3>
        </div>

        <div className="flex items-center gap-1.5 shrink-0 text-[11px] font-mono" style={{ color: "var(--text-tertiary)" }}>
          {notes.length > 0 && (
            <button
              type="button"
              onClick={() => setNotesOpen((v) => !v)}
              aria-expanded={notesOpen}
              title="Hinweise zu dieser Antwort"
              className="p-1 rounded-md hover:bg-[var(--bg-hover)] transition-colors"
              style={{ color: notesOpen ? "var(--accent)" : "var(--text-tertiary)" }}
            >
              <Info className="w-3.5 h-3.5" />
            </button>
          )}
          {!isStreaming && onTogglePin && (
            <button
              type="button"
              onClick={() => onTogglePin(message.id)}
              title={message.pinned ? "Vom Bericht entfernen" : "An Bericht anpinnen"}
              className="p-1 rounded-md hover:bg-[var(--bg-hover)] transition-colors"
              style={{ color: message.pinned ? "var(--accent)" : "var(--text-tertiary)" }}
            >
              <Pin className="w-3.5 h-3.5" />
            </button>
          )}
          {!isStreaming && onRegenerate && message.mode !== "sql" && message.mode !== "python" && (
            <button
              type="button"
              onClick={() => onRegenerate(message.question)}
              title="Frage erneut ausführen"
              className="p-1 rounded-md hover:bg-[var(--bg-hover)] transition-colors"
              style={{ color: "var(--text-tertiary)" }}
            >
              <RotateCcw className="w-3.5 h-3.5" />
            </button>
          )}
          {!isStreaming && onDelete && (
            <button
              type="button"
              onClick={() => onDelete(message.id)}
              title="Antwort löschen"
              className="p-1 rounded-md hover:bg-[var(--red-bg)] transition-colors"
              style={{ color: "var(--text-tertiary)" }}
            >
              <Trash2 className="w-3.5 h-3.5 hover:text-[var(--red)]" />
            </button>
          )}
        </div>
      </div>

      {/* Body */}
      <div className="px-5 py-4">
        {notesOpen && notes.length > 0 && (
          <div className="answer-notes anim-fade-in">
            {notes.map((n) => <p key={n}>{n}</p>)}
          </div>
        )}

        {isStreaming && (
          <div
            role="status"
            className="mb-3 px-3 py-2 rounded-xl border flex items-center gap-2.5 text-xs"
            style={{
              background: message.revision ? "var(--amber-bg)" : "var(--accent-dim)",
              borderColor: message.revision ? "rgba(180,83,9,0.25)" : "var(--accent-border)",
              color: message.revision ? "var(--amber)" : "var(--accent)",
            }}
          >
            <span className="w-2 h-2 rounded-full animate-pulse shrink-0" style={{ background: "currentColor" }} />
            <span>
              {message.revision
                ? `Erste Fassung verworfen, weil ${message.revision.length ? message.revision.join(", ") : "Werte"} nicht berechnet war. DataChat rechnet nach.`
                : streamingStatus}
            </span>
          </div>
        )}

        {/* Fehler */}
        {!message.success && message.error && !isStreaming && (
          <div
            className="mb-3 px-3.5 py-3 rounded-xl border text-xs"
            style={{
              background: "var(--red-bg)",
              borderColor: "rgba(220,38,38,0.22)",
              color: "var(--red)",
            }}
          >
            <div className="font-semibold flex items-center gap-1.5 mb-1">
              <XCircle className="w-4 h-4" />
              Abfrage fehlgeschlagen
            </div>
            <p className="font-mono break-words opacity-90">{message.error}</p>
          </div>
        )}

        {/* Warnung */}
        {message.warning && (
          <div
            className="mb-3 px-3.5 py-2 rounded-xl border text-xs flex items-center gap-2"
            style={{
              background: "var(--amber-bg)",
              borderColor: "rgba(180,83,9,0.25)",
              color: "var(--amber)",
            }}
          >
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{message.warning}</span>
          </div>
        )}

        {/* Direkte Antwort, darunter die ausführliche Fassung zum Aufklappen */}
        {message.answer ? (
          <>
            {lead && <p className="answer-lead">{renderInline(lead)}</p>}
            {rest && (lead ? (
              <>
                <Disclosure open={detailsOpen} onToggle={() => setDetailsOpen((v) => !v)}>
                  Ausführliche Antwort
                </Disclosure>
                {detailsOpen && <div className="answer-details anim-fade-in"><MarkdownText text={rest} /></div>}
              </>
            ) : <MarkdownText text={rest} />)}
          </>
        ) : isStreaming && message.revision_draft ? (
          // Erste Fassung blass stehen lassen, bis die nachgerechnete Antwort kommt.
          <div className="answer-draft" aria-hidden="true"><MarkdownText text={message.revision_draft} /></div>
        ) : isStreaming ? (
          <div className="space-y-2 py-1">
            <div className="shimmer h-3.5 rounded w-4/5" />
            <div className="shimmer h-3.5 rounded w-3/5" />
          </div>
        ) : null}

        {/* Ergebnisse: bei mehreren als Reiter, auf dem Handy wischbar */}
        {ordered.length > 1 && (
          <div className="result-tabs-bar">
          <div className="result-tabs" role="tablist" aria-label="Ergebnisse">
            {ordered.map((art, idx) => (
              <button
                key={art.id}
                type="button"
                role="tab"
                aria-selected={idx === active}
                title={tabTitle(art, idx)}
                onClick={() => setTab(idx)}
              >
                {tabTitle(art, idx)}
              </button>
            ))}
          </div>
          <span className="result-count">{active + 1} / {ordered.length}</span>
          </div>
        )}
        {ordered.slice(active, active + 1).map((art) => {
          const hasChart =
            art.chart &&
            art.chart.type !== "none" &&
            ((art.chart.data && art.chart.data.length > 0) ||
              (art.chart.kpis && art.chart.kpis.length > 0) ||
              Boolean(art.chart.heatmap));
          const hasTable = art.table && art.table.columns && art.table.columns.length > 0;
          const isPrimary = art === primary;

          return (
            <div
              key={art.id}
              role={ordered.length > 1 ? "tabpanel" : undefined}
              onTouchStart={(e) => setTouchX(e.touches[0].clientX)}
              onTouchEnd={(e) => {
                if (touchX === null || ordered.length < 2) return;
                const dx = e.changedTouches[0].clientX - touchX;
                if (Math.abs(dx) > 60) move(dx < 0 ? 1 : -1);
                setTouchX(null);
              }}
            >
              {art.truncated && (
                <p className="text-xs mt-3 text-[var(--amber)]">
                  Vorschau der ersten {art.table.rows.length} von {art.total_rows.toLocaleString("de-DE")} Zeilen.
                  {hasChart && " Das Diagramm zeigt nur diesen Ausschnitt."}
                </p>
              )}
              <Findings data={art.insights} />
              {art.stat_test && <StatCard test={art.stat_test} />}
              {hasChart && (
                <Suspense fallback={<div className="mt-4 h-64 rounded-xl shimmer" />}>
                  <ChartView
                    chart={art.chart}
                    title={ordered.length === 1 && art.title !== message.question ? art.title : undefined}
                  />
                </Suspense>
              )}

              {(hasTable || art.sql || art.python_code) && (
                <div className="mt-4 pt-3 border-t" style={{ borderColor: "var(--border)" }}>
                  {hasTable && (
                    <DataTable
                      sessionId={sessionId}
                      sql={art.kind === "sql" ? art.sql : ""}
                      table={art.table}
                      totalRows={art.total_rows || art.table.rows.length}
                      truncated={art.truncated}
                      defaultOpen={!hasChart}
                    />
                  )}
                  {art.python_code && <PythonCodeViewer code={art.python_code} />}
                  {art.sql && (
                    <SqlEditor
                      sql={art.sql}
                      defaultOpen={!message.success}
                      onExecuteSql={
                        isPrimary && art.kind !== "forecast" && onRerunSql
                          ? async (newSql) => {
                              await onRerunSql(message.id, newSql);
                            }
                          : undefined
                      }
                    />
                  )}
                </div>
              )}
            </div>
          );
        })}

        {/* Fallback SQL-Editor bei Fehler ohne Artefakt */}
        {artifacts.length === 0 && message.sql && (
          <div className="mt-4 pt-3 border-t" style={{ borderColor: "var(--border)" }}>
            <SqlEditor
              sql={message.sql}
              defaultOpen
              onExecuteSql={
                onRerunSql
                  ? async (newSql) => {
                      await onRerunSql(message.id, newSql);
                    }
                  : undefined
              }
            />
          </div>
        )}

        {/* Rechenschritte, für Nachprüfende */}
        {message.steps && message.steps.length > 0 && (
          <div className="mt-3">
            <Disclosure open={stepsOpen} onToggle={() => setStepsOpen((v) => !v)} icon={<Layers className="w-3 h-3" />}>
              Rechenweg
            </Disclosure>
            {stepsOpen && (
              <div
                className="mt-2 rounded-xl border divide-y text-xs anim-fade-in"
                style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
              >
                <p className="px-3 py-2">{runSummary(message)}</p>
                {message.steps.map((st, idx) => (
                  <div
                    key={idx}
                    className="px-3 py-2 flex items-start justify-between gap-3"
                    style={{ borderColor: "var(--border)" }}
                  >
                    <div className="flex items-start gap-2 min-w-0">
                      {st.ok ? (
                        <CheckCircle2 className="w-3.5 h-3.5 shrink-0 mt-0.5" style={{ color: "var(--green)" }} />
                      ) : (
                        <XCircle className="w-3.5 h-3.5 shrink-0 mt-0.5" style={{ color: "var(--red)" }} />
                      )}
                      <div className="min-w-0">
                        <p className="font-medium" style={{ color: "var(--text-primary)" }}>
                          <span className="font-mono text-[10.5px] mr-1.5 opacity-60">[{st.tool}]</span>
                          {st.summary}
                        </p>
                        {st.error && (
                          <p className="font-mono text-[11px] mt-0.5 break-all" style={{ color: "var(--red)" }}>
                            {st.error}
                          </p>
                        )}
                      </div>
                    </div>
                    <div className="font-mono text-[11px] shrink-0" style={{ color: "var(--text-tertiary)" }}>
                      {st.row_count !== undefined && `${st.row_count} Z.`}
                      {st.duration_ms !== undefined && ` · ${st.duration_ms} ms`}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Follow-up-Vorschläge */}
        {!isStreaming && message.followups && message.followups.length > 0 && onFollowupClick && (
          <div className="mt-4 pt-3 border-t" style={{ borderColor: "var(--border)" }}>
            <p
              className="text-[11px] font-mono uppercase tracking-wider mb-2 flex items-center gap-1.5"
              style={{ color: "var(--text-tertiary)" }}
            >
              <Cpu className="w-3 h-3" />
              Weiterfragen
            </p>
            <div className="flex flex-wrap gap-1.5">
              {message.followups.map((q, idx) => (
                <button
                  key={idx}
                  type="button"
                  onClick={() => onFollowupClick(q)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs border text-left transition-all hover:border-[var(--accent)]"
                  style={{
                    background: "var(--bg-subtle)",
                    borderColor: "var(--border)",
                    color: "var(--text-secondary)",
                  }}
                >
                  <span>{q}</span>
                  <ArrowRight className="w-3 h-3 shrink-0 opacity-60" />
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </article>
  );
}
