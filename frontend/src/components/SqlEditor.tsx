import { useState } from "react";
import { Check, ChevronRight, Code2, Copy, Loader2, Play } from "lucide-react";

interface Props {
  sql: string;
  onExecuteSql?: (newSql: string) => Promise<void>;
  defaultOpen?: boolean;
}

export function SqlEditor({ sql, onExecuteSql, defaultOpen = false }: Props) {
  const [open, setOpen] = useState(defaultOpen);
  const [draft, setDraft] = useState(sql);
  const [copied, setCopied] = useState(false);
  const [running, setRunning] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (!sql) return null;

  const isModified = draft.trim() !== sql.trim();

  const handleCopy = () => {
    navigator.clipboard.writeText(draft);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  const handleRun = async () => {
    if (!onExecuteSql || !draft.trim()) return;
    setRunning(true);
    setErr(null);
    try {
      await onExecuteSql(draft);
    } catch (e: unknown) {
      setErr(e instanceof Error ? e.message : "SQL-Ausführung fehlgeschlagen.");
    } finally {
      setRunning(false);
    }
  };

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
        <span>SQL anzeigen & bearbeiten</span>
      </button>

      {open && (
        <div
          className="mt-2 rounded-xl border overflow-hidden anim-fade-in"
          style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
        >
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            rows={Math.min(12, Math.max(3, draft.split("\n").length + 1))}
            spellCheck={false}
            className="w-full p-3.5 font-mono text-xs leading-relaxed bg-transparent outline-none resize-y"
            style={{ color: "var(--text-primary)" }}
          />
          <div
            className="px-3 py-2 border-t flex flex-wrap items-center justify-between gap-2"
            style={{ borderColor: "var(--border)", background: "var(--surface)" }}
          >
            <span className="text-[11px] font-mono" style={{ color: "var(--text-tertiary)" }}>
              DuckDB SQL (nur SELECT)
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={handleCopy}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border text-[11px] font-mono"
                style={{
                  borderColor: "var(--border)",
                  color: copied ? "var(--green)" : "var(--text-secondary)",
                }}
              >
                {copied ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
                {copied ? "Kopiert" : "Kopieren"}
              </button>
              {onExecuteSql && (
                <button
                  type="button"
                  onClick={handleRun}
                  disabled={running || !draft.trim()}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-[11px] font-medium disabled:opacity-50"
                  style={{
                    background: isModified ? "var(--accent)" : "var(--text-primary)",
                    color: isModified ? "#ffffff" : "var(--bg)",
                  }}
                >
                  {running ? <Loader2 className="w-3 h-3 animate-spin" /> : <Play className="w-3 h-3" />}
                  {isModified ? "Geänderte SQL ausführen" : "Neu ausführen"}
                </button>
              )}
            </div>
          </div>
          {err && (
            <div
              className="px-3.5 py-2 border-t text-xs font-mono"
              style={{ borderColor: "var(--border)", background: "var(--red-bg)", color: "var(--red)" }}
            >
              {err}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
