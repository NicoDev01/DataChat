import { useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BookOpen,
  Calendar,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Database,
  Eye,
  FilePlus2,
  Hash,
  Info,
  Link2,
  Loader2,
  Plus,
  Table2,
  Trash2,
  Type,
} from "lucide-react";
import type { SessionDetail, SessionSummary } from "../types";

interface Props {
  sessions: SessionSummary[];
  activeSession: SessionDetail;
  onSelectSession: (sessionId: string) => void;
  onNewSession: () => void;
  onDeleteSession: (sessionId: string) => void;
  onAddFiles: (files: File[]) => Promise<void>;
  onPreviewTable: (tableName: string) => void;
  onSaveSemanticContext: (context: string) => Promise<void>;
}

import { ACCEPTED } from "./UploadZone";

export function Sidebar({
  sessions,
  activeSession,
  onSelectSession,
  onNewSession,
  onDeleteSession,
  onAddFiles,
  onPreviewTable,
  onSaveSemanticContext,
}: Props) {
  const [expandedTables, setExpandedTables] = useState<Record<string, boolean>>({});
  const [contextOpen, setContextOpen] = useState(false);
  const [healthOpen, setHealthOpen] = useState(false);
  const [contextDraft, setContextDraft] = useState(activeSession.semantic_context || "");
  const [savingCtx, setSavingCtx] = useState(false);
  const [savedCtx, setSavedCtx] = useState(false);
  const [addingFiles, setAddingFiles] = useState(false);
  const [addError, setAddError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const toggleTable = (name: string) => {
    setExpandedTables((prev) => ({ ...prev, [name]: !prev[name] }));
  };

  const handleSaveContext = async () => {
    setSavingCtx(true);
    try {
      await onSaveSemanticContext(contextDraft);
      setSavedCtx(true);
      setTimeout(() => setSavedCtx(false), 1800);
    } finally {
      setSavingCtx(false);
    }
  };

  const handleAddFilesChange = async (files: FileList | null) => {
    if (!files?.length) return;
    setAddingFiles(true);
    setAddError(null);
    try {
      await onAddFiles(Array.from(files));
    } catch (e: unknown) {
      setAddError(e instanceof Error ? e.message : "Datei konnte nicht hinzugefügt werden.");
    } finally {
      setAddingFiles(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  return (
    <aside
      className="sidebar w-72 max-w-[90vw] shrink-0 border-r flex flex-col h-[calc(100dvh-60px)] fixed lg:sticky z-40 lg:z-20 top-[60px] overflow-hidden"
      style={{ background: "var(--bg-subtle)", borderColor: "var(--border)" }}
    >
      {/* Sessions-Bereich */}
      <div className="p-3 border-b" style={{ borderColor: "var(--border)" }}>
        <div className="flex items-center justify-between mb-2">
          <span
            className="text-[11px] font-mono uppercase tracking-wider"
            style={{ color: "var(--text-tertiary)" }}
          >
            Analysen ({sessions.length})
          </span>
          <button
            type="button"
            onClick={onNewSession}
            className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs font-medium border transition-colors hover:bg-[var(--bg-hover)]"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border)",
              color: "var(--text-primary)",
            }}
          >
            <Plus className="w-3.5 h-3.5" />
            Neu
          </button>
        </div>

        <div className="space-y-1 max-h-36 overflow-y-auto pr-0.5">
          {sessions.map((s) => {
            const active = s.session_id === activeSession.session_id;
            return (
              <div
                key={s.session_id}
                className="group flex items-center justify-between gap-1 px-2.5 py-1.5 rounded-lg cursor-pointer transition-colors"
                style={{
                  background: active ? "var(--accent-soft)" : "transparent",
                  border: "1px solid transparent",
                }}
              >
                <button className="min-w-0 flex-1 text-left" onClick={() => onSelectSession(s.session_id)}>
                  <p
                    className="text-xs font-medium truncate"
                    style={{ color: active ? "var(--text-primary)" : "var(--text-secondary)" }}
                  >
                    {s.title}
                  </p>
                  <p className="text-[10.5px] font-mono truncate" style={{ color: "var(--text-tertiary)" }}>
                    {s.table_count} {s.table_count === 1 ? "Tabelle" : "Tabellen"} · {s.row_count.toLocaleString("de-DE")} Zeilen
                  </p>
                </button>
                <button
                  type="button"
                  title="Analyse löschen"
                  onClick={(e) => {
                    e.stopPropagation();
                    onDeleteSession(s.session_id);
                  }}
                  className="opacity-60 hover:opacity-100 p-1 rounded hover:bg-[var(--red-bg)] transition-opacity"
                  style={{ color: "var(--text-tertiary)" }}
                >
                  <Trash2 className="w-3.5 h-3.5 hover:text-[var(--red)]" />
                </button>
              </div>
            );
          })}
        </div>
      </div>

      {/* Tabellen & Schema-Explorer */}
      <div className="flex-1 overflow-y-auto p-3 space-y-3">
        <div>
          <div className="flex items-center justify-between mb-2">
            <span
              className="text-[11px] font-mono uppercase tracking-wider flex items-center gap-1.5"
              style={{ color: "var(--text-tertiary)" }}
            >
              <Database className="w-3 h-3" />
              Tabellen ({activeSession.table_count})
            </span>
            <button
              type="button"
              disabled={addingFiles}
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[11px] font-medium border transition-colors hover:bg-[var(--bg-hover)]"
              style={{
                background: "var(--surface)",
                borderColor: "var(--border)",
                color: "var(--accent)",
              }}
              title="Weitere Datei als Tabelle zu dieser Session hinzufügen"
            >
              {addingFiles ? <Loader2 className="w-3 h-3 animate-spin" /> : <FilePlus2 className="w-3 h-3" />}
              + Datei
            </button>
            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept={ACCEPTED}
              className="hidden"
              onChange={(e) => handleAddFilesChange(e.target.files)}
            />
          </div>

          {addError && (
            <p className="text-[11px] mb-2 px-2 py-1.5 rounded-lg" style={{ background: "var(--red-bg)", color: "var(--red)" }}>
              {addError}
            </p>
          )}

          <div className="space-y-1.5">
            {activeSession.profile.tables.map((tbl) => {
              const isOpen = Boolean(expandedTables[tbl.name]);
              return (
                <div
                  key={tbl.name}
                  className="rounded-xl border overflow-hidden"
                  style={{ background: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <div className="flex items-center justify-between px-2.5 py-2 gap-1">
                    <button
                      type="button"
                      onClick={() => toggleTable(tbl.name)}
                      aria-expanded={isOpen}
                      className="flex items-center gap-1.5 min-w-0 flex-1 text-left"
                    >
                      {isOpen ? (
                        <ChevronDown className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--text-tertiary)" }} />
                      ) : (
                        <ChevronRight className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--text-tertiary)" }} />
                      )}
                      <Table2 className="w-3.5 h-3.5 shrink-0" style={{ color: "var(--accent)" }} />
                      <span
                        className="font-mono text-xs font-semibold truncate"
                        style={{ color: "var(--text-primary)" }}
                        title={tbl.name}
                      >
                        {tbl.name}
                      </span>
                    </button>
                    <div className="flex items-center gap-1 shrink-0">
                      <span className="text-[10.5px] font-mono" style={{ color: "var(--text-tertiary)" }}>
                        {tbl.row_count.toLocaleString("de-DE")}
                      </span>
                      <button
                        type="button"
                        onClick={() => onPreviewTable(tbl.name)}
                        title={`Vorschau für ${tbl.name} öffnen`}
                        className="p-1 rounded-md hover:bg-[var(--bg-hover)]"
                        style={{ color: "var(--text-secondary)" }}
                      >
                        <Eye className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>

                  {isOpen && (
                    <div
                      className="schema-fields border-t px-3 py-1 max-h-64 overflow-y-auto"
                      style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
                    >
                      {tbl.columns.map((col) => (
                        <div key={col.name} className="text-[11.5px]">
                          <div className="flex items-center justify-between gap-2">
                            <span className="inline-flex items-center gap-1.5 min-w-0">
                              {col.is_numeric ? (
                                <Hash className="w-3 h-3 shrink-0" style={{ color: "var(--accent)" }} />
                              ) : col.is_temporal ? (
                                <Calendar className="w-3 h-3 shrink-0" style={{ color: "var(--green)" }} />
                              ) : (
                                <Type className="w-3 h-3 shrink-0" style={{ color: "var(--text-tertiary)" }} />
                              )}
                              <span
                                className="font-mono truncate"
                                style={{ color: "var(--text-primary)" }}
                                title={col.name}
                              >
                                {col.name}
                              </span>
                            </span>
                            <span
                              className="text-[10px] font-mono shrink-0"
                              style={{ color: "var(--text-tertiary)" }}
                            >
                              {col.type.split("(")[0]}
                            </span>
                          </div>
                          {(col.top_values.length > 0 || (col.min && col.max && (col.is_numeric || col.is_temporal))) && (
                            <p
                              className="pl-4.5 text-[10.5px] font-mono truncate mt-0.5"
                              style={{ color: "var(--text-tertiary)", paddingLeft: "18px" }}
                              title={
                                col.top_values.length > 0
                                  ? col.top_values.join(", ")
                                  : `${col.min} – ${col.max}`
                              }
                            >
                              {col.top_values.length > 0
                                ? col.top_values.slice(0, 4).join(", ")
                                : `${col.min} – ${col.max}`}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        {/* Erkannte JOIN-Beziehungen */}
        {activeSession.profile.relationships.length > 0 && (
          <details className="relations">
            <summary
              className="text-xs font-medium flex items-center gap-1.5 mb-2 cursor-pointer"
              style={{ color: "var(--text-tertiary)" }}
            >
              <Link2 className="w-3 h-3" />
              Verknüpfungen ({activeSession.profile.relationships.length}) <ChevronDown size={14} />
            </summary>
            <div className="space-y-1">
              {activeSession.profile.relationships.map((rel, idx) => (
                <div
                  key={idx}
                  className="px-2.5 py-1.5 rounded-lg border text-[11px] font-mono truncate"
                  style={{
                    background: "var(--surface)",
                    borderColor: "var(--border)",
                    color: "var(--text-secondary)",
                  }}
                  title={rel.sql}
                >
                  {rel.from_table}.{rel.from_column} → {rel.to_table}.{rel.to_column}
                </div>
              ))}
            </div>
          </details>
        )}

        {/* Datenqualitäts-Check (Data Health) */}
        {activeSession.data_health && (
          <div
            className="rounded-xl border overflow-hidden"
            style={{ background: "var(--surface)", borderColor: "var(--border)" }}
          >
            <button
              type="button"
              onClick={() => setHealthOpen((v) => !v)}
              className="w-full px-3 py-2.5 flex items-center justify-between text-xs font-medium"
              style={{ color: "var(--text-primary)" }}
            >
              <span className="inline-flex items-center gap-1.5">
                <Activity
                  className="w-3.5 h-3.5"
                  style={{
                    color:
                      activeSession.data_health.score >= 85
                        ? "var(--green)"
                        : activeSession.data_health.score >= 60
                          ? "var(--amber)"
                          : "var(--red)",
                  }}
                />
                Datenqualität
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span
                  className="font-mono text-[11px] font-semibold px-1.5 py-0.5 rounded"
                  style={{
                    background:
                      activeSession.data_health.score >= 85
                        ? "var(--green-bg)"
                        : activeSession.data_health.score >= 60
                          ? "var(--amber-bg)"
                          : "var(--red-bg)",
                    color:
                      activeSession.data_health.score >= 85
                        ? "var(--green)"
                        : activeSession.data_health.score >= 60
                          ? "var(--amber)"
                          : "var(--red)",
                  }}
                >
                  {activeSession.data_health.score}/100
                </span>
                <ChevronDown
                  className="w-3.5 h-3.5 transition-transform"
                  style={{
                    color: "var(--text-tertiary)",
                    transform: healthOpen ? "none" : "rotate(-90deg)",
                  }}
                />
              </span>
            </button>

            {healthOpen && (
              <div
                className="px-3 pb-3 pt-1 border-t space-y-1.5 max-h-48 overflow-y-auto anim-fade-in"
                style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
              >
                {activeSession.data_health.issues.length === 0 ? (
                  <p className="text-[11px] flex items-center gap-1.5 py-1" style={{ color: "var(--green)" }}>
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    Keine Auffälligkeiten erkannt.
                  </p>
                ) : (
                  activeSession.data_health.issues.map((iss, idx) => (
                    <div key={idx} className="flex items-start gap-1.5 text-[11px] leading-snug">
                      {iss.severity === "info" ? (
                        <Info className="w-3.5 h-3.5 shrink-0 mt-0.5" style={{ color: "var(--text-tertiary)" }} />
                      ) : (
                        <AlertTriangle
                          className="w-3.5 h-3.5 shrink-0 mt-0.5"
                          style={{ color: iss.severity === "high" ? "var(--red)" : "var(--amber)" }}
                        />
                      )}
                      <span style={{ color: "var(--text-secondary)" }}>{iss.message}</span>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        )}

        {/* Lightweight Semantic Layer: Fachregeln & Glossar */}
        <div
          className="rounded-xl border overflow-hidden"
          style={{ background: "var(--surface)", borderColor: "var(--border)" }}
        >
          <button
            type="button"
            onClick={() => {
              setContextDraft(activeSession.semantic_context || "");
              setContextOpen((v) => !v);
            }}
            className="w-full px-3 py-2.5 flex items-center justify-between text-xs font-medium"
            style={{ color: "var(--text-primary)" }}
          >
            <span className="inline-flex items-center gap-1.5">
              <BookOpen className="w-3.5 h-3.5" style={{ color: "var(--accent)" }} />
              Begriffe und Regeln
            </span>
            <ChevronDown
              className="w-3.5 h-3.5 transition-transform"
              style={{
                color: "var(--text-tertiary)",
                transform: contextOpen ? "none" : "rotate(-90deg)",
              }}
            />
          </button>

          {contextOpen && (
            <div className="p-2.5 pt-0 space-y-2 anim-fade-in">
              <p className="text-[11px] leading-snug" style={{ color: "var(--text-tertiary)" }}>
                Definiere Kennzahlen oder Filterregeln (z. B. Umsatzformel, Währung). Der KI-Analyst beachtet sie bei jeder Frage.
              </p>
              <textarea
                value={contextDraft}
                onChange={(e) => setContextDraft(e.target.value)}
                rows={4}
                placeholder="z. B. Netto-Umsatz = menge * preis * (1 - rabatt). Nur Status 'abgeschlossen' zählen."
                className="w-full p-2 rounded-lg border text-xs outline-none resize-y"
                style={{
                  background: "var(--bg-subtle)",
                  borderColor: "var(--border)",
                  color: "var(--text-primary)",
                }}
              />
              <button
                type="button"
                onClick={handleSaveContext}
                disabled={savingCtx}
                className="w-full py-1.5 rounded-lg text-xs font-medium inline-flex items-center justify-center gap-1.5 disabled:opacity-50"
                style={{
                  background: savedCtx ? "var(--green)" : "var(--text-primary)",
                  color: "var(--bg)",
                }}
              >
                {savingCtx ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : savedCtx ? (
                  <Check className="w-3.5 h-3.5" />
                ) : null}
                {savedCtx ? "Gespeichert" : "Regeln speichern"}
              </button>
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
