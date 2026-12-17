import { useEffect, useRef, useState } from "react";
import { Brain, Send, Square, Terminal, Zap } from "lucide-react";

interface Props {
  onSubmit: (question: string) => void;
  onStop?: () => void;
  onOpenSqlConsole: () => void;
  loading: boolean;
  mode: "fast" | "deep";
  onModeChange: (mode: "fast" | "deep") => void;
  disabled?: boolean;
}

export function ChatInput({
  onSubmit,
  onStop,
  onOpenSqlConsole,
  loading,
  mode,
  onModeChange,
  disabled = false,
}: Props) {
  const [value, setValue] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 150) + "px";
  }, [value]);

  const submit = () => {
    const q = value.trim();
    if (!q || loading || disabled) return;
    onSubmit(q);
    setValue("");
    if (textareaRef.current) textareaRef.current.style.height = "auto";
  };

  return (
    <div
      className="chat-composer border p-3 transition-all"
      style={{
        background: "var(--surface)",
        borderColor: loading ? "var(--accent-border)" : "var(--border-strong)",
        boxShadow: "var(--shadow-md)",
      }}
    >
      <textarea
        ref={textareaRef}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            submit();
          }
        }}
        placeholder={
          disabled
            ? "KI-Zugang in den Einstellungen hinterlegen, um Fragen in Alltagssprache zu stellen…"
            : loading
              ? "Analyse läuft…"
              : "Stelle eine Frage oder Folgefrage zu deinen Daten…"
        }
        rows={1}
        disabled={loading || disabled}
        aria-label="Deine Frage"
        className="block w-full resize-none bg-transparent text-sm leading-relaxed px-3 py-1"
        style={{
          color: "var(--text-primary)",
          minHeight: 28,
          maxHeight: 150,
        }}
      />

      <div className="mt-2 pt-2 border-t flex items-center justify-between gap-2" style={{ borderColor: "var(--border)" }}>
        {/* Modus-Umschalter + SQL-Konsole */}
        <div className="flex items-center gap-1.5">
          <div
            className="inline-flex items-center p-0.5 rounded-lg border"
            style={{ background: "var(--bg-subtle)", borderColor: "var(--border)" }}
          >
            <button
              type="button"
              onClick={() => onModeChange("fast")}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11.5px] font-medium transition-colors"
              style={{
                background: mode === "fast" ? "var(--surface)" : "transparent",
                color: mode === "fast" ? "var(--text-primary)" : "var(--text-tertiary)",
                boxShadow: mode === "fast" ? "var(--shadow-sm)" : "none",
              }}
              title="Schnelle Antworten für tägliche Fragen"
            >
              <Zap className="w-3 h-3" style={{ color: mode === "fast" ? "var(--accent)" : undefined }} />
              Schnell
            </button>
            <button
              type="button"
              onClick={() => onModeChange("deep")}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11.5px] font-medium transition-colors"
              style={{
                background: mode === "deep" ? "var(--surface)" : "transparent",
                color: mode === "deep" ? "var(--text-primary)" : "var(--text-tertiary)",
                boxShadow: mode === "deep" ? "var(--shadow-sm)" : "none",
              }}
              title="Gründliche Analyse für komplexe Fragen"
            >
              <Brain className="w-3 h-3" style={{ color: mode === "deep" ? "var(--accent)" : undefined }} />
              Gründlich
            </button>
          </div>

          <button
            type="button"
            onClick={onOpenSqlConsole}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border text-[11.5px] font-mono transition-colors hover:bg-[var(--bg-hover)]"
            style={{
              background: "var(--bg-subtle)",
              borderColor: "var(--border)",
              color: "var(--text-secondary)",
            }}
            title="SQL und Python ohne KI ausführen"
          >
            <Terminal className="w-3 h-3" />
            Konsole
          </button>
        </div>

        {/* Senden / Stoppen */}
        <div className="flex items-center gap-2">
          <span className="hidden sm:inline text-[11px] font-mono" style={{ color: "var(--text-tertiary)" }}>
            Enter senden · Shift+Enter Umbruch
          </span>
          {loading ? (
            <button
              type="button"
              onClick={onStop}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium text-white"
              style={{ background: "var(--red)" }}
            >
              <Square className="w-3 h-3 fill-current" />
              Stopp
            </button>
          ) : (
            <button
              type="button"
              onClick={submit}
              disabled={!value.trim() || disabled}
              aria-label="Frage senden"
              className="w-8 h-8 rounded-xl flex items-center justify-center transition-all disabled:opacity-35"
              style={{
                background: value.trim() && !disabled ? "var(--text-primary)" : "var(--bg-hover)",
                color: value.trim() && !disabled ? "var(--bg)" : "var(--text-tertiary)",
              }}
            >
              <Send className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
