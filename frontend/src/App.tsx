import { lazy, Suspense, useEffect, useRef, useState } from "react";
import {
  ChevronDown,
  ChartNoAxesColumn,
  FileText,
  FlaskConical,
  History,
  Loader2,
  Moon,
  PanelLeft,
  Play,
  Settings,
  Sparkles,
  Sun,
  Terminal,
  Trash2,
  X,
} from "lucide-react";
import { api } from "./api/client";
import type {
  ChatMessage,
  HealthInfo,
  LlmSettings,
  SessionDetail,
  SessionSummary,
} from "./types";
import type { ExampleAnalysis } from "./components/ExamplesShowcase";
import { UploadZone } from "./components/UploadZone";
import { Sidebar } from "./components/Sidebar";
import { AnswerCard } from "./components/AnswerCard";
import { Overview } from "./components/Overview";
import { ChatInput } from "./components/ChatInput";
import { TablePreviewModal } from "./components/TablePreviewModal";
import { SettingsModal } from "./components/SettingsModal";

const ExamplesShowcase = lazy(() => import("./components/ExamplesShowcase"));
const ReportModal = lazy(() => import("./components/ReportModal").then((m) => ({ default: m.ReportModal })));

const LS_SESSION_KEY = "datachat_last_session_id";
const LS_THEME_KEY = "datachat_theme";

const AUTO_ANALYSIS_PROMPT =
  "Welche Kennzahlen und Auffälligkeiten sind am wichtigsten? Zeige mir in bis zu drei Diagrammen, wie sich die Werte entwickeln oder zwischen Gruppen unterscheiden. Erkläre kurz, was sich daraus ableiten lässt und welche Grenzen die Daten haben.";

function emptyChart() {
  return {
    type: "none" as const,
    data: [],
    x_key: "",
    y_keys: [],
    secondary_y_key: null,
    units: {},
    horizontal: false,
    available_types: [],
    kpis: [],
    heatmap: null,
    gauge: null,
  };
}

export default function App() {
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = localStorage.getItem(LS_THEME_KEY);
    if (saved === "dark" || saved === "light") return saved;
    return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  });

  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSession, setActiveSession] = useState<SessionDetail | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth >= 1024);
  useEffect(() => {
    const wide = window.matchMedia("(min-width: 1024px)");
    const sync = () => setSidebarOpen(wide.matches);
    const close = (e: KeyboardEvent) => { if (e.key === "Escape" && !wide.matches) setSidebarOpen(false); };
    wide.addEventListener("change", sync);
    window.addEventListener("keydown", close);
    return () => {
      wide.removeEventListener("change", sync);
      window.removeEventListener("keydown", close);
    };
  }, []);
  const [mode, setMode] = useState<"fast" | "deep">("fast");

  // Streaming state
  const [streaming, setStreaming] = useState(false);
  const [streamingStatus, setStreamingStatus] = useState<string | null>(null);
  const [liveMessage, setLiveMessage] = useState<ChatMessage | null>(null);
  const [globalError, setGlobalError] = useState<string | null>(null);
  const [failedQuestion, setFailedQuestion] = useState<{id: string; question: string} | null>(null);
  const demo = activeSession?.files[0]?.filename === "nordlicht_handel_demo.duckdb" && activeSession.files[0].size_bytes === 0;
  const abortRef = useRef<AbortController | null>(null);
  const lastAnswer = useRef<HTMLDivElement>(null);
  const examplesRef = useRef<HTMLDivElement>(null);
  const [showExamples, setShowExamples] = useState(false);
  useEffect(() => {
    const section = examplesRef.current;
    if (!section || showExamples || activeSession) return;
    if (!("IntersectionObserver" in window)) {
      setShowExamples(true);
      return;
    }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting)) setShowExamples(true);
    });
    observer.observe(section);
    return () => observer.disconnect();
  }, [activeSession, showExamples]);

  // Modals
  const [previewTableName, setPreviewTableName] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);

  // 2-Tab Konsole (SQL & Python)
  const [consoleOpen, setConsoleOpen] = useState(false);
  const [consoleTab, setConsoleTab] = useState<"sql" | "python">("sql");
  const [sqlDraft, setSqlDraft] = useState("");
  const [pythonDraft, setPythonDraft] = useState("");
  const [consoleRunning, setConsoleRunning] = useState(false);
  const [consoleError, setConsoleError] = useState<string | null>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem(LS_THEME_KEY, theme);
  }, [theme]);

  const refreshHealth = () => {
    api.health().then(setHealth).catch(() => null);
  };

  useEffect(() => {
    refreshHealth();
    api
      .listSessions()
      .then((list) => {
        setSessions(list);
        const lastId = localStorage.getItem(LS_SESSION_KEY);
        if (lastId && list.some((s) => s.session_id === lastId)) {
          api
            .getSession(lastId)
            .then(setActiveSession)
            .catch(() => localStorage.removeItem(LS_SESSION_KEY));
        }
      })
      .catch(() => null);
  }, []);

  useEffect(() => {
    if (activeSession?.messages.length || liveMessage) {
      const frame = requestAnimationFrame(() => lastAnswer.current?.scrollIntoView({ block: "start" }));
      return () => cancelAnimationFrame(frame);
    }
  }, [activeSession?.session_id, activeSession?.messages.length, liveMessage?.id]);

  useEffect(() => {
    if (!activeSession?.messages.length) window.scrollTo(0, 0);
    setSqlDraft("");
    setPythonDraft("");
    setConsoleOpen(false);
    setReportOpen(false);
    setPreviewTableName(null);
    if (window.innerWidth < 1024) setSidebarOpen(false);
  }, [activeSession?.session_id]);

  const refreshSessions = async () => {
    try {
      const list = await api.listSessions();
      setSessions(list);
    } catch {
      // ignore
    }
  };

  const handleSessionReady = (session: SessionDetail) => {
    setActiveSession(session);
    localStorage.setItem(LS_SESSION_KEY, session.session_id);
    setGlobalError(null);
    refreshSessions();
  };

  const handleSelectSession = async (sessionId: string) => {
    if (streaming) abortRef.current?.abort();
    setGlobalError(null);
    try {
      const detail = await api.getSession(sessionId);
      setActiveSession(detail);
      localStorage.setItem(LS_SESSION_KEY, detail.session_id);
    } catch (e: unknown) {
      setGlobalError(e instanceof Error ? e.message : "Session konnte nicht geladen werden.");
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    if (!window.confirm("Diese Analyse mit allen Tabellen und Antworten löschen?")) return;
    try {
      await api.deleteSession(sessionId);
      if (activeSession?.session_id === sessionId) {
        setActiveSession(null);
        localStorage.removeItem(LS_SESSION_KEY);
      }
      refreshSessions();
    } catch (e: unknown) {
      setGlobalError(e instanceof Error ? e.message : "Session konnte nicht gelöscht werden.");
    }
  };

  const handleGoHome = () => {
    if (streaming) abortRef.current?.abort();
    setActiveSession(null);
    localStorage.removeItem(LS_SESSION_KEY);
    setGlobalError(null);
  };

  const handleAddFiles = async (files: File[]) => {
    if (!activeSession) return;
    const updated = await api.addFilesToSession(activeSession.session_id, files);
    setActiveSession(prev => prev?.session_id === updated.session_id ? updated : prev);
    refreshSessions();
  };

  const handleSaveSemanticContext = async (context: string) => {
    if (!activeSession) return;
    const updated = await api.updateContext(activeSession.session_id, { semantic_context: context });
    setActiveSession((prev) =>
      prev?.session_id === activeSession.session_id ? { ...prev, semantic_context: updated.semantic_context } : prev
    );
  };

  const handleTryExample = async (example: ExampleAnalysis) => {
    setGlobalError(null);
    // Erstelle Demo-Session und führe die konkrete Beispiel-Analyse direkt live in DuckDB/Python aus!
    const demo = await api.createDemo();
    const resMsg =
      example.engine === "python"
        ? await api.runPython(demo.session_id, example.code, {
            save_to_history: true,
            label: example.question,
          })
        : await api.runSql(demo.session_id, example.code, {
            save_to_history: true,
            label: example.question,
          });

    if (!resMsg.success) throw new Error(resMsg.error || "Die Beispielrechnung ist fehlgeschlagen.");
    const enriched: ChatMessage = {
      ...resMsg,
      answer: example.insight,
    };
    const updatedSession: SessionDetail = {
      ...demo,
      messages: [enriched],
    };
    setActiveSession(updatedSession);
    localStorage.setItem(LS_SESSION_KEY, demo.session_id);
    refreshSessions();
  };

  const handleAsk = async (question: string) => {
    if (!activeSession || streaming) return;
    setGlobalError(null);
    setFailedQuestion(null);
    setStreaming(true);
    setStreamingStatus("Bereite Auswertung vor…");

    const draftMsg: ChatMessage = {
      id: `live-${Date.now()}`,
      created_at: new Date().toISOString(),
      question,
      mode,
      model:
        mode === "deep"
          ? health?.models.deep || "gemini-4-hydrogen"
          : health?.models.fast || "gemini-3.8-flash",
      success: true,
      error: null,
      warning: null,
      sql: "",
      python_code: null,
      answer: "",
      chart: emptyChart(),
      table: { columns: [], rows: [] },
      artifacts: [],
      total_rows: 0,
      truncated: false,
      duration_ms: 0,
      steps: [],
      followups: [],
      pinned: false,
    };
    setLiveMessage(draftMsg);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await api.queryStream(
        activeSession.session_id,
        question,
        mode,
        (event) => {
          if (controller.signal.aborted) return;
          if (event.type === "status") {
            setStreamingStatus(event.detail);
            if (event.step === "review") setLiveMessage(prev => prev ? { ...prev, answer: "", revision: event.values ?? [], revision_draft: prev.answer } : prev);
            if (event.step === "rewrite") setLiveMessage(prev => prev ? { ...prev, answer: "" } : prev);
          } else if (event.type === "tool_step") {
            const { type: _t, ...step } = event;
            setLiveMessage((prev) => (prev ? { ...prev, steps: [...prev.steps, step] } : prev));
          } else if (event.type === "result_data") {
            const { type: _t, ...art } = event;
            setLiveMessage((prev) => {
              if (!prev) return prev;
              const nextArts = [...(prev.artifacts || []), art].slice(-4);
              return {
                ...prev,
                sql: art.sql,
                python_code: art.python_code,
                duration_ms: art.duration_ms,
                total_rows: art.total_rows,
                truncated: art.truncated,
                warning: art.warning,
                chart: art.chart,
                table: art.table,
                artifacts: nextArts,
              };
            });
          } else if (event.type === "answer_delta") {
            setStreamingStatus("Formuliere Antwort…");
            setLiveMessage((prev) => (prev ? { ...prev, answer: prev.answer + event.text } : prev));
          } else if (event.type === "done") {
            setActiveSession((prev) =>
              prev?.session_id === activeSession.session_id ? { ...prev, messages: [...prev.messages, event.message] } : prev
            );
            setLiveMessage(null);
            setStreamingStatus(null);
            refreshSessions();
          } else if (event.type === "error") {
            setGlobalError(event.error);
            setFailedQuestion({id: activeSession.session_id, question});
            setLiveMessage(null);
            setStreamingStatus(null);
          }
        },
        controller.signal
      );
    } catch (e: unknown) {
      if (controller.signal.aborted) return;
      if ((e as { name?: string })?.name !== "AbortError") {
        setFailedQuestion({id: activeSession.session_id, question});
        setGlobalError(e instanceof Error ? e.message : "Anfrage fehlgeschlagen.");
      }
      setLiveMessage(null);
      setStreamingStatus(null);
    } finally {
      if (abortRef.current === controller) {
        setStreaming(false);
        setLiveMessage(null);
        setStreamingStatus(null);
        abortRef.current = null;
      }
    }
  };

  const handleStopStream = () => {
    abortRef.current?.abort();
    setStreaming(false);
    setStreamingStatus(null);
    setLiveMessage(null);
  };

  const handleRerunSqlOnMessage = async (_messageId: string, newSql: string) => {
    if (!activeSession) return;
    // Eine geänderte Abfrage darf nie mit der alten Interpretation im Bericht landen.
    const updated = await api.runSql(activeSession.session_id, newSql, {
      save_to_history: true, label: "Angepasste Abfrage",
    });
    if (!updated.success) throw new Error(updated.error || "SQL-Fehler");
    setActiveSession(prev => prev?.session_id === activeSession.session_id
      ? { ...prev, messages: [...prev.messages, updated] } : prev);
    refreshSessions();
  };

  const handleTogglePin = async (messageId: string) => {
    if (!activeSession) return;
    try {
      const res = await api.togglePinMessage(activeSession.session_id, messageId);
      setActiveSession((prev) =>
        prev
          ? {
              ...prev,
              messages: prev.messages.map((m) =>
                m.id === messageId ? { ...m, pinned: res.pinned } : m
              ),
            }
          : prev
      );
    } catch {
      // ignore
    }
  };

  const handleDeleteMessage = async (messageId: string) => {
    if (!activeSession) return;
    try {
      await api.deleteMessage(activeSession.session_id, messageId);
      setActiveSession((prev) =>
        prev ? { ...prev, messages: prev.messages.filter((m) => m.id !== messageId) } : prev
      );
      refreshSessions();
    } catch {
      // ignore
    }
  };

  const openConsole = (tab: "sql" | "python" = "sql", prefill?: string) => {
    setConsoleTab(tab);
    if (tab === "sql") {
      if (prefill) setSqlDraft(prefill);
      else if (!sqlDraft && activeSession?.table_names.length) {
        setSqlDraft(`SELECT *\nFROM "${activeSession.table_names[0]}"\nLIMIT 25`);
      }
    } else if (!pythonDraft && activeSession?.table_names.length) {
      const t0 = activeSession.table_names[0];
      setPythonDraft(
        `df = query('SELECT * FROM "${t0}"')\n` +
          `# Beispiel: Statistik-Überblick\n` +
          `result_df = df.describe(include='number').round(2)`
      );
    }
    setConsoleError(null);
    setConsoleOpen(true);
  };

  const handleRunConsole = async () => {
    if (!activeSession) return;
    const code = consoleTab === "sql" ? sqlDraft : pythonDraft;
    if (!code.trim()) return;
    setConsoleRunning(true);
    setConsoleError(null);
    try {
      const msg =
        consoleTab === "sql"
          ? await api.runSql(activeSession.session_id, code, {
              save_to_history: true,
              label: "SQL-Konsole",
            })
          : await api.runPython(activeSession.session_id, code, {
              save_to_history: true,
              label: "Python-Sandbox",
            });
      if (!msg.success) {
        setConsoleError(msg.error || "Ausführungsfehler");
        return;
      }
      setActiveSession((prev) => (prev?.session_id === activeSession.session_id ? { ...prev, messages: [...prev.messages, msg] } : prev));
      setConsoleOpen(false);
      refreshSessions();
    } catch (e: unknown) {
      setConsoleError(e instanceof Error ? e.message : "Ausführung fehlgeschlagen.");
    } finally {
      setConsoleRunning(false);
    }
  };

  const handleSettingsSaved = (_s: LlmSettings) => {
    refreshHealth();
  };

  const apiKeyMissing = !health?.api_key_configured;
  const pinnedMessages = activeSession?.messages.filter((m) => m.pinned) ?? [];

  return (
    <div className="min-h-screen flex flex-col" style={{ background: "var(--bg)" }}>
      {/* ── Top Header ── */}
      <header className={activeSession ? "topbar" : "topbar landing-bar"}>
        <div className="flex items-center gap-2.5 min-w-0">
          {activeSession && (
            <button
              type="button"
              onClick={() => setSidebarOpen((v) => !v)}
              aria-label="Seitenleiste umschalten"
              className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)] transition-colors"
              style={{ color: "var(--text-secondary)" }}
            >
              <PanelLeft className="w-4 h-4" />
            </button>
          )}
          <button
            type="button"
            onClick={handleGoHome}
            className="flex items-center gap-2.5 text-left"
          >
            <span className="brand-icon"><ChartNoAxesColumn size={23} strokeWidth={3} /></span>
            <span className="font-bold text-[19px] tracking-tight">
              DataChat
            </span>
          </button>

          {activeSession && (
            <div
              className="hidden sm:flex items-center gap-2 ml-2 pl-3 border-l min-w-0"
              style={{ borderColor: "var(--border)" }}
            >
              <span className="text-xs font-semibold truncate max-w-[200px]" style={{ color: "var(--text-primary)" }}>
                {activeSession.title}
              </span>

            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          {!activeSession && sessions.length > 0 && (
            <details className="recent">
              <summary><History size={17} /><span>Letzte Analysen</span></summary>
              <div>
                {sessions.map(s => (
                  <div key={s.session_id} className="flex items-center p-2 rounded-xl hover:bg-[var(--bg-hover)]">
                    <button className="min-w-0 flex-1 text-left" onClick={() => handleSelectSession(s.session_id)}>
                      <strong className="block truncate">{s.title}</strong>
                      <span className="text-xs text-[var(--text-secondary)]">{s.row_count.toLocaleString("de-DE")} Zeilen</span>
                    </button>
                    <button className="p-2" aria-label={s.title + " löschen"} onClick={() => handleDeleteSession(s.session_id)}>
                      <Trash2 size={16} />
                    </button>
                  </div>
                ))}
              </div>
            </details>
          )}
          {activeSession && pinnedMessages.length > 0 && (
            <button
              type="button"
              aria-label="Bericht öffnen"
              onClick={() => setReportOpen(true)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium hover:border-[var(--accent)]"
              style={{
                borderColor: "var(--accent-border)",
                background: "var(--accent-dim)",
                color: "var(--accent)",
              }}
            >
              <FileText className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Bericht</span> ({pinnedMessages.length})
            </button>
          )}

          {/* 1-Klick Komplett-Analyse */}
          {activeSession && (!apiKeyMissing || demo) && (
            <button
              type="button"
              disabled={streaming}
              onClick={() => handleAsk(AUTO_ANALYSIS_PROMPT)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs font-medium hover:border-[var(--accent)] disabled:opacity-45"
              style={{
                borderColor: "var(--border)",
                background: "var(--surface)",
                color: "var(--text-primary)",
              }}
              title="Alle Tabellen auswerten" aria-label="Alle Tabellen auswerten"
            >
              <Sparkles className="w-3.5 h-3.5" style={{ color: "var(--accent)" }} />
              <span className="hidden sm:inline">Alles auswerten</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            aria-label="Einstellungen öffnen"
            title="Einstellungen"
            className="p-2 rounded-lg border transition-colors hover:bg-[var(--bg-hover)]"
            style={{
              borderColor: "var(--border)",
              background: "var(--surface)",
              color: "var(--text-secondary)",
            }}
          >
            <Settings className="w-4 h-4" />
          </button>

          <button
            type="button"
            onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
            aria-label="Farbschema wechseln"
            className="p-2 rounded-lg border transition-colors hover:bg-[var(--bg-hover)]"
            style={{
              borderColor: "var(--border)",
              background: "var(--surface)",
              color: "var(--text-secondary)",
            }}
          >
            {theme === "dark" ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </button>
        </div>
      </header>

      {/* ── Main Content ── */}
      {!activeSession ? (
        <main className="flex-1">
          <section className="landing">
            <div className="landscape" aria-hidden="true">
              <svg viewBox="0 0 1440 260" preserveAspectRatio="none">
                <path d="M0 94 Q145 165 260 155 T550 188 T940 140 T1240 101 T1440 15 V270 H0Z" />
                <path d="M0 177 Q156 80 375 180 T770 184 T1100 168 T1440 90 V270 H0Z" />
                <path d="M0 135 C170 215 295 130 486 185 S760 250 970 173 S1190 205 1440 53 V270 H0Z" />
              </svg>
            </div>
            <UploadZone onSessionReady={handleSessionReady} maxUploadMb={health?.max_upload_mb ?? 100} />
            <button type="button" className="see-examples" onClick={() => {
              setShowExamples(true);
              examplesRef.current?.scrollIntoView();
            }}>Beispiele ansehen <ChevronDown size={16} /></button>
            {globalError && <p role="alert" className="text-[var(--red)]">{globalError}</p>}
          </section>

          {/* Vollflächiger Beispiele-Bereich darunter */}
          <div
            ref={examplesRef}
            className="w-full min-h-[92vh] scroll-mt-14 flex items-center py-14 sm:py-16 px-4 sm:px-8 border-t"
            style={{ borderColor: "var(--border)" }}
          >
            <Suspense fallback={<div className="w-full max-w-6xl mx-auto h-[540px] shimmer rounded-[28px]" />}>
              {showExamples && <ExamplesShowcase onTryExample={handleTryExample} />}
            </Suspense>
          </div>
        </main>
      ) : (
        /* ── Workspace View ── */
        <div className="flex-1 flex min-h-0">
          {sidebarOpen && (
            <>
            <button aria-label="Menü schließen" className="fixed inset-0 top-[60px] bg-black/25 z-40 lg:hidden" onClick={() => setSidebarOpen(false)} />
            <Sidebar key={activeSession.session_id}
              sessions={sessions}
              activeSession={activeSession}
              onSelectSession={id => { if (window.innerWidth < 1024) setSidebarOpen(false); handleSelectSession(id); }}
              onNewSession={handleGoHome}
              onDeleteSession={handleDeleteSession}
              onAddFiles={handleAddFiles}
              onPreviewTable={(tbl) => setPreviewTableName(tbl)}
              onSaveSemanticContext={handleSaveSemanticContext}
            />
            </>
          )}

          <div className="flex-1 flex flex-col min-w-0 relative">
            <main className="flex-1 max-w-5xl w-full mx-auto px-4 sm:px-8 pt-7 sm:pt-10 pb-44 space-y-5">
              <Overview
                key={activeSession.session_id}
                session={activeSession}
                onPreview={setPreviewTableName}
                onUpdate={updated => setActiveSession(prev => prev?.session_id === updated.session_id ? updated : prev)}
                onResult={message => {
                  setActiveSession(prev => prev?.session_id === activeSession.session_id
                    ? { ...prev, messages: [...prev.messages, message] } : prev);
                  refreshSessions();
                }}
                onAsk={apiKeyMissing && !demo ? undefined : handleAsk}
                busy={streaming}
                compact={!!(activeSession.messages.length || liveMessage)}
              />

              {/* Persistierter Chat-Verlauf, jede Frage mit Antwort als eigener Block */}
              <div className="chat-thread">
              {activeSession.messages.map((msg, index) => (
                <div key={msg.id} className="scroll-mt-20" ref={!liveMessage && index === activeSession.messages.length - 1 ? lastAnswer : null}>
                <AnswerCard
                  sessionId={activeSession.session_id}
                  message={msg}
                  onFollowupClick={!apiKeyMissing || demo ? handleAsk : undefined}
                  onRerunSql={handleRerunSqlOnMessage}
                  onTogglePin={handleTogglePin}
                  onDelete={handleDeleteMessage}
                  onRegenerate={!apiKeyMissing ? handleAsk : undefined}
                />
                </div>
              ))}

              {/* Laufende Streaming-Karte */}
              {liveMessage && (
                <div className="scroll-mt-20" ref={lastAnswer}>
                <AnswerCard
                  key={liveMessage.id}
                  sessionId={activeSession.session_id}
                  message={liveMessage}
                  streamingStatus={streamingStatus}
                />
                </div>
              )}
              </div>
            </main>

            {/* Sticky Chat-Input unten */}
            <div
              className={`composer ${sidebarOpen ? "with-sidebar" : ""}`}
            >
              <div className="max-w-[960px] mx-auto pointer-events-auto">
                {globalError && (
                  <div
                    className="mb-2.5 px-3.5 py-2.5 rounded-xl border text-xs flex items-center justify-between gap-2 anim-fade-in"
                    style={{
                      background: "var(--red-bg)",
                      borderColor: "rgba(220,38,38,0.25)",
                      color: "var(--red)",
                    }}
                  >
                    <span role="alert" className="flex-1">{globalError}</span>
                    {failedQuestion?.id === activeSession.session_id && <button className="retry-query" type="button"
                      onClick={() => handleAsk(failedQuestion.question)}>Erneut versuchen</button>}
                    <button type="button" aria-label="Meldung schließen" onClick={() => setGlobalError(null)}>
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                )}

                {apiKeyMissing ? (
                  <div className="connect-chat">
                    <Sparkles size={18} /><span>Eigene Fragen stellen</span>
                    <button className="dc-primary-btn" onClick={() => setSettingsOpen(true)}>KI verbinden</button>
                    <button title="SQL und Python" onClick={() => openConsole()}><Terminal size={15} />Konsole</button>
                  </div>
                ) : <ChatInput key={activeSession.session_id}
                  onSubmit={handleAsk}
                  onStop={handleStopStream}
                  onOpenSqlConsole={() => openConsole("sql")}
                  loading={streaming}
                  mode={mode}
                  onModeChange={setMode}
                  disabled={apiKeyMissing}
                />}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ── Tabellen-Vorschau Modal ── */}
      {activeSession && previewTableName && (
        <TablePreviewModal
          sessionId={activeSession.session_id}
          tableName={previewTableName}
          onClose={() => setPreviewTableName(null)}
          onOpenInSql={(sql) => openConsole("sql", sql)}
        />
      )}

      {/* ── Einstellungen Modal (Multi-Provider) ── */}
      {settingsOpen && (
        <SettingsModal onClose={() => setSettingsOpen(false)} onSaved={handleSettingsSaved} />
      )}

      {/* ── Berichts-Pinboard Modal ── */}
      {activeSession && reportOpen && (
        <Suspense fallback={null}>
          <ReportModal
            session={activeSession}
            pinnedMessages={pinnedMessages}
            onClose={() => setReportOpen(false)}
            onUnpin={handleTogglePin}
          />
        </Suspense>
      )}

      {/* ── 2-Tab Konsole Modal (DuckDB SQL & Python Sandbox) ── */}
      {activeSession && consoleOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 anim-fade-in"
          onClick={() => setConsoleOpen(false)}
        >
          <div
            className="w-full max-w-2xl max-h-[92dvh] rounded-2xl border overflow-y-auto"
            style={{
              background: "var(--surface)",
              borderColor: "var(--border-strong)",
              boxShadow: "var(--shadow-lg)",
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <div
              className="px-5 py-3 border-b flex items-center justify-between gap-2"
              style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
            >
              <div
                className="inline-flex items-center p-0.5 rounded-lg border"
                style={{ background: "var(--surface)", borderColor: "var(--border)" }}
              >
                <button
                  type="button"
                  onClick={() => {
                    setConsoleTab("sql");
                    setConsoleError(null);
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium"
                  style={{
                    background: consoleTab === "sql" ? "var(--bg-hover)" : "transparent",
                    color: consoleTab === "sql" ? "var(--text-primary)" : "var(--text-tertiary)",
                  }}
                >
                  <Terminal className="w-3.5 h-3.5" style={{ color: "var(--accent)" }} />
                  DuckDB SQL
                </button>
                <button
                  type="button"
                  onClick={() => {
                    openConsole("python");
                  }}
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-medium"
                  style={{
                    background: consoleTab === "python" ? "var(--bg-hover)" : "transparent",
                    color: consoleTab === "python" ? "var(--text-primary)" : "var(--text-tertiary)",
                  }}
                >
                  <FlaskConical className="w-3.5 h-3.5" style={{ color: "var(--accent)" }} />
                  Python Sandbox
                </button>
              </div>
              <button
                type="button"
                onClick={() => setConsoleOpen(false)}
                className="p-1 rounded-lg hover:bg-[var(--bg-hover)]"
                style={{ color: "var(--text-secondary)" }}
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="p-4 space-y-3">
              <div className="flex flex-wrap gap-1.5">
                {activeSession.table_names.map((t) => (
                  <button
                    key={t}
                    type="button"
                    onClick={() => {
                      if (consoleTab === "sql") {
                        setSqlDraft(`SELECT *\nFROM "${t}"\nLIMIT 25`);
                      } else {
                        setPythonDraft(
                          `df = query('SELECT * FROM "${t}"')\nresult_df = df.describe(include='number').round(2)`
                        );
                      }
                    }}
                    className="px-2 py-0.5 rounded-md border text-[11px] font-mono hover:border-[var(--accent)]"
                    style={{
                      background: "var(--bg-subtle)",
                      borderColor: "var(--border)",
                      color: "var(--text-secondary)",
                    }}
                  >
                    {t}
                  </button>
                ))}
              </div>

              <textarea
                value={consoleTab === "sql" ? sqlDraft : pythonDraft}
                onChange={(e) =>
                  consoleTab === "sql" ? setSqlDraft(e.target.value) : setPythonDraft(e.target.value)
                }
                onKeyDown={(e) => {
                  if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                    e.preventDefault();
                    handleRunConsole();
                  }
                }}
                rows={8}
                spellCheck={false}
                placeholder={
                  consoleTab === "sql"
                    ? 'SELECT ... FROM "..."'
                    : "df = query('SELECT ...')\nresult_df = ..."
                }
                className="w-full p-3.5 rounded-xl border font-mono text-xs leading-relaxed outline-none resize-y"
                style={{
                  background: "var(--bg-subtle)",
                  borderColor: "var(--border)",
                  color: "var(--text-primary)",
                }}
              />

              {consoleError && (
                <p
                  className="px-3 py-2 rounded-lg text-xs font-mono"
                  style={{ background: "var(--red-bg)", color: "var(--red)" }}
                >
                  {consoleError}
                </p>
              )}

              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-mono" style={{ color: "var(--text-tertiary)" }}>
                  {consoleTab === "sql"
                    ? "Strg+Enter · Read-Only DuckDB SELECT"
                    : "Strg+Enter · Verfügbar: query(sql), pd, np, stats · Ergebnis in result_df"}
                </span>
                <button
                  type="button"
                  disabled={consoleRunning || !(consoleTab === "sql" ? sqlDraft : pythonDraft).trim()}
                  onClick={handleRunConsole}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-medium text-white disabled:opacity-50"
                  style={{ background: "var(--accent)" }}
                >
                  {consoleRunning ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                  Ausführen & anzeigen
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
