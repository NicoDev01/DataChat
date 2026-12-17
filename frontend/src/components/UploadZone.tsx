import { useRef, useState } from "react";
import {
  AlertCircle,
  ClipboardPaste,
  Database,
  Files,
  ChartColumnIncreasing,
  Sheet,
  FileText,
  CirclePlay,
  Globe,
  Loader2,
  ChevronDown,
  Upload,
} from "lucide-react";
import { api } from "../api/client";
import type { SessionDetail } from "../types";

interface Props {
  onSessionReady: (session: SessionDetail) => void;
  maxUploadMb?: number;
}

type SourceTab = "files" | "paste" | "url" | "db";

export const ACCEPTED =
  ".csv,.tsv,.txt,.xlsx,.xlsm,.xls,.ods,.parquet,.json,.jsonl,.ndjson,.xml,.db,.sqlite,.sqlite3,.duckdb,.sql,.zip";

export function UploadZone({ onSessionReady, maxUploadMb = 100 }: Props) {
  const [tab, setTab] = useState<SourceTab>("files");
  const [loading, setLoading] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  // Paste state
  const [pasteName, setPasteName] = useState("meine_tabelle");
  const [pasteText, setPasteText] = useState("");

  // URL state
  const [urlInput, setUrlInput] = useState("");

  // DB state
  const [dbType, setDbType] = useState<"postgres" | "mysql" | "sqlite">("postgres");
  const [dbConn, setDbConn] = useState("");
  const [dbTables, setDbTables] = useState("");

  const busy = loading !== null;

  const handleFiles = async (fileList: FileList | File[]) => {
    const files = Array.from(fileList);
    if (!files.length) return;
    setLoading("upload");
    setError(null);
    try {
      const session = await api.uploadFiles(files);
      onSessionReady(session);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Upload fehlgeschlagen.");
    } finally {
      setLoading(null);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const handlePasteSubmit = async () => {
    if (!pasteText.trim() || busy) return;
    setLoading("paste");
    setError(null);
    try {
      const session = await api.importPaste(pasteText, pasteName);
      onSessionReady(session);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Import fehlgeschlagen.");
    } finally {
      setLoading(null);
    }
  };

  const handleUrlSubmit = async () => {
    if (!urlInput.trim() || busy) return;
    setLoading("url");
    setError(null);
    try {
      const session = await api.importUrl(urlInput.trim());
      onSessionReady(session);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "URL-Import fehlgeschlagen.");
    } finally {
      setLoading(null);
    }
  };

  const handleDbSubmit = async () => {
    if (!dbConn.trim() || busy) return;
    setLoading("db");
    setError(null);
    try {
      const tables = dbTables
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const session = await api.importDatabase({
        db_type: dbType,
        connection_string: dbConn.trim(),
        tables: tables.length ? tables : undefined,
      });
      onSessionReady(session);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Datenbank-Import fehlgeschlagen.");
    } finally {
      setLoading(null);
    }
  };

  const handleDemo = async () => {
    setLoading("demo");
    setError(null);
    try {
      const session = await api.createDemo();
      onSessionReady(session);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Demo konnte nicht geladen werden.");
    } finally {
      setLoading(null);
    }
  };

  const tabs: { id: SourceTab; label: string; Icon: typeof Upload }[] = [
    { id: "files", label: "Datei", Icon: Upload },
    { id: "paste", label: "Einfügen", Icon: ClipboardPaste },
    { id: "url", label: "Link", Icon: Globe },
    { id: "db", label: "Datenbank", Icon: Database },
  ];

  return (
    <div className="intro">
      <div className="intro-text">
        <h1>Tabellen auswerten <span>ohne Formeln</span></h1>
        <p>
          <strong>„Wie hoch war der Umsatz pro Monat?“</strong>
          Lade deine Tabelle hoch und frag die KI. Sie zeigt dir die Antwort als Diagramm.
        </p>
        <button type="button" className="demo-btn" onClick={handleDemo} disabled={busy}>
          {loading === "demo" ? <Loader2 className="animate-spin" /> : <CirclePlay />}
          Mit Beispieldaten starten
        </button>
      </div>
      <section className="import-card" aria-label="Daten hinzufügen">
      <div className="source-list">
        {tabs.map(({ id, label, Icon }) => {
          const active = tab === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => {
                setTab(id);
                setError(null);
              }}
              disabled={busy}
              aria-pressed={active}
            >
              <Icon className="w-3.5 h-3.5" />
              {label}
            </button>
          );
        })}
      </div>

      {/* Tab 1: Multi-File Upload */}
      {tab === "files" && (
        <div
          role="button"
          tabIndex={0}
          aria-label="Dateien hochladen"
          onClick={() => !busy && inputRef.current?.click()}
          onKeyDown={(e) => {
            if ((e.key === "Enter" || e.key === " ") && !busy) {
              e.preventDefault();
              inputRef.current?.click();
            }
          }}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            if (!busy && e.dataTransfer.files.length) handleFiles(e.dataTransfer.files);
          }}
          onDragOver={(e) => {
            e.preventDefault();
            if (!busy) setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          className="drop-area"
          data-drag={dragOver}
        >
          {loading === "upload" ? (
            <div className="flex flex-col items-center gap-3 py-2">
              <Loader2 className="w-8 h-8 animate-spin" style={{ color: "var(--accent)" }} />
              <div>
                <p className="font-semibold text-sm" style={{ color: "var(--text-primary)" }}>
                  Dateien werden eingelesen und geprüft…
                </p>
                <p className="text-xs mt-1" style={{ color: "var(--text-tertiary)" }}>
                  Tabellen, Spalten und Zusammenhänge werden automatisch erkannt
                </p>
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center">
              <div className="file-stack" aria-hidden="true">
                <span><FileText /></span><span><ChartColumnIncreasing /></span><span><Sheet /></span>
              </div>
              <span className="choose-btn dc-primary-btn">
                {dragOver ? <Files /> : <Upload />}
                {dragOver ? "Dateien loslassen" : "Dateien auswählen"}
              </span>
              <p className="mt-3 text-[13px] text-[var(--text-secondary)]">oder hierher ziehen</p>
            </div>
          )}

          <input
            ref={inputRef}
            type="file"
            multiple
            accept={ACCEPTED}
            className="hidden"
            onChange={(e) => {
              if (e.target.files?.length) handleFiles(e.target.files);
            }}
          />
        </div>
      )}

      {tab === "files" && (
        <details className="formats">
          <summary>Excel, CSV und mehr <ChevronDown size={14} /><span>Bis {maxUploadMb} MB</span></summary>
          <p>{ACCEPTED.split(",").join(", ")}</p>
        </details>
      )}

      {/* Tab 2: Clipboard / Paste */}
      {tab === "paste" && (
        <div
          className="rounded-2xl border p-4 text-left space-y-3"
          style={{ background: "var(--surface)", borderColor: "var(--border)", boxShadow: "var(--shadow-sm)" }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>
              Kopierte Zeilen aus Excel, Google Sheets oder CSV einfügen
            </label>
            <input
              type="text"
              value={pasteName}
              onChange={(e) => setPasteName(e.target.value)}
              aria-label="Name der Tabelle" placeholder="Name der Tabelle"
              className="px-2.5 py-1 rounded-lg border text-xs w-40 outline-none"
              style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
            />
          </div>
          <textarea
            aria-label="Tabelle einfügen" value={pasteText}
            onChange={(e) => setPasteText(e.target.value)}
            rows={5}
            placeholder={"Monat\tUmsatz\tRegion\n2025-01\t12.500 €\tNord\n2025-02\t14.200 €\tSüd"}
            className="w-full p-3 rounded-xl border font-mono text-xs outline-none resize-y"
            style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
          />
          <button
            type="button"
            disabled={!pasteText.trim() || busy}
            onClick={handlePasteSubmit}
            className="dc-primary-btn w-full py-2.5 rounded-full text-xs font-semibold inline-flex items-center justify-center gap-2 disabled:opacity-45"
          >
            {loading === "paste" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Tabelle auswerten
          </button>
        </div>
      )}

      {/* Tab 3: URL / Google Sheets */}
      {tab === "url" && (
        <div
          className="rounded-2xl border p-4 text-left space-y-3"
          style={{ background: "var(--surface)", borderColor: "var(--border)", boxShadow: "var(--shadow-sm)" }}
        >
          <p className="text-xs leading-relaxed" style={{ color: "var(--text-secondary)" }}>
            Link zu einer freigegebenen <strong>Google-Tabelle</strong> oder einer öffentlichen Datei
            (z. B. Excel, CSV, JSON oder XML).
          </p>
          <input
            type="url"
            aria-label="Dateilink oder Google Sheets" value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleUrlSubmit()}
            placeholder="https://docs.google.com/spreadsheets/d/... oder Dateilink"
            className="w-full px-3 py-2.5 rounded-xl border text-xs outline-none"
            style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
          />
          <button
            type="button"
            disabled={!urlInput.trim() || busy}
            onClick={handleUrlSubmit}
            className="dc-primary-btn w-full py-2.5 rounded-full text-xs font-semibold inline-flex items-center justify-center gap-2 disabled:opacity-45"
          >
            {loading === "url" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Daten über Link laden
          </button>
        </div>
      )}

      {/* Tab 4: Read-Only Datenbank-Snapshot */}
      {tab === "db" && (
        <div
          className="rounded-2xl border p-4 text-left space-y-3"
          style={{ background: "var(--surface)", borderColor: "var(--border)", boxShadow: "var(--shadow-sm)" }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-medium" style={{ color: "var(--text-secondary)" }}>
              Kopie der Daten laden
            </span>
            <div className="inline-flex rounded-lg border p-0.5" style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}>
              {(
                [
                  { id: "postgres", label: "PostgreSQL" },
                  { id: "mysql", label: "MySQL" },
                  { id: "sqlite", label: "SQLite" },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setDbType(t.id)}
                  className="px-2.5 py-0.5 rounded-md text-[11px] font-medium"
                  style={{
                    background: dbType === t.id ? "var(--surface)" : "transparent",
                    color: dbType === t.id ? "var(--text-primary)" : "var(--text-tertiary)",
                  }}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </div>

          <input
            type={dbType === "sqlite" ? "text" : "password"}
            aria-label="Datenbankverbindung" value={dbConn}
            onChange={(e) => setDbConn(e.target.value)}
            placeholder={
              dbType === "postgres"
                ? "postgresql://benutzer:passwort@server:5432/datenbank"
                : dbType === "mysql"
                  ? "host=server user=benutzer password=... port=3306 database=shop"
                  : "Pfad zur lokalen SQLite-Datei (z. B. C:/Daten/shop.sqlite)"
            }
            className="w-full px-3 py-2 rounded-xl border font-mono text-xs outline-none"
            style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
          />

          {dbType !== "sqlite" && <p className="text-xs">Bis zu 500.000 Zeilen pro Tabelle. Ohne Auswahl werden alle Tabellen geladen.</p>}
          {dbType !== "sqlite" && (
            <input
              type="text"
              aria-label="Tabellennamen" value={dbTables}
              onChange={(e) => setDbTables(e.target.value)}
              placeholder="Bis zu 30 Tabellen, mit Komma getrennt"
              className="w-full px-3 py-2 rounded-xl border text-xs outline-none"
              style={{ background: "var(--bg-subtle)", borderColor: "var(--border)", color: "var(--text-primary)" }}
            />
          )}

          <button
            type="button"
            disabled={!dbConn.trim() || busy}
            onClick={handleDbSubmit}
            className="dc-primary-btn w-full py-2.5 rounded-full text-xs font-semibold inline-flex items-center justify-center gap-2 disabled:opacity-45"
          >
            {loading === "db" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Verbinden und laden
          </button>
        </div>
      )}

      {error && (
        <div
          className="mt-3 px-3.5 py-2.5 rounded-xl border text-xs flex items-center gap-2 anim-fade-in text-left"
          style={{
            background: "var(--red-bg)",
            borderColor: "rgba(220,38,38,0.22)",
            color: "var(--red)",
          }}
        >
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}
      </section>
    </div>
  );
}
