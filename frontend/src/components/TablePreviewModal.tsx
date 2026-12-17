import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Loader2, Table2, Terminal, X } from "lucide-react";
import { api } from "../api/client";
import type { TablePreview } from "../types";

interface Props {
  sessionId: string;
  tableName: string;
  onClose: () => void;
  onOpenInSql: (sql: string) => void;
}

const PAGE_SIZE = 50;

export function TablePreviewModal({ sessionId, tableName, onClose, onOpenInSql }: Props) {
  const [data, setData] = useState<TablePreview | null>(null);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    api
      .previewTable(sessionId, tableName, PAGE_SIZE, offset)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((e: unknown) => {
        if (active) setError(e instanceof Error ? e.message : "Vorschau fehlgeschlagen.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [sessionId, tableName, offset]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 backdrop-blur-xs anim-fade-in"
      onClick={onClose}
    >
      <div
        className="w-full max-w-5xl max-h-[85vh] rounded-2xl border flex flex-col overflow-hidden"
        style={{
          background: "var(--surface)",
          borderColor: "var(--border-strong)",
          boxShadow: "var(--shadow-lg)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="px-5 py-3.5 border-b flex flex-wrap items-center justify-between gap-3"
          style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
        >
          <div className="flex items-center gap-2.5 min-w-0">
            <Table2 className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <h2 className="font-mono font-semibold text-sm truncate" style={{ color: "var(--text-primary)" }}>
              {tableName}
            </h2>
            {data && (
              <span className="text-xs font-mono" style={{ color: "var(--text-tertiary)" }}>
                {data.total_rows.toLocaleString("de-DE")} Zeilen · {data.columns.length} Spalten
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                onOpenInSql(`SELECT *\nFROM "${tableName}"\nLIMIT 50`);
                onClose();
              }}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-medium"
              style={{
                borderColor: "var(--border)",
                background: "var(--surface)",
                color: "var(--text-primary)",
              }}
            >
              <Terminal className="w-3.5 h-3.5" style={{ color: "var(--accent)" }} />
              In SQL-Konsole öffnen
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Schließen"
              className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)]"
              style={{ color: "var(--text-secondary)" }}
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-auto">
          {loading ? (
            <div className="py-16 flex items-center justify-center gap-2 text-xs font-mono" style={{ color: "var(--text-tertiary)" }}>
              <Loader2 className="w-4 h-4 animate-spin" style={{ color: "var(--accent)" }} />
              Lade Vorschau…
            </div>
          ) : error ? (
            <div className="p-6 text-xs font-mono" style={{ color: "var(--red)" }}>
              {error}
            </div>
          ) : data ? (
            <table className="w-full border-collapse text-xs">
              <thead>
                <tr
                  className="sticky top-0 border-b"
                  style={{ background: "var(--bg-subtle)", borderColor: "var(--border)" }}
                >
                  {data.columns.map((col, idx) => (
                    <th
                      key={`${col}-${idx}`}
                      className="px-3.5 py-2.5 text-left font-mono text-[11px] uppercase tracking-wider whitespace-nowrap"
                      style={{ color: "var(--text-tertiary)" }}
                    >
                      {col}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.rows.map((row, ri) => (
                  <tr
                    key={ri}
                    className="border-t hover:bg-[var(--bg-hover)]"
                    style={{ borderColor: "var(--border)" }}
                  >
                    {row.map((val, ci) => (
                      <td
                        key={ci}
                        className="px-3.5 py-2 whitespace-nowrap font-mono text-[12px]"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {val === null || val === undefined || val === "" ? (
                          <span style={{ color: "var(--text-tertiary)" }}>—</span>
                        ) : typeof val === "number" ? (
                          val.toLocaleString("de-DE", { maximumFractionDigits: 2 })
                        ) : (
                          String(val)
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </div>

        {data && data.total_rows > PAGE_SIZE && (
          <div
            className="px-5 py-2.5 border-t flex items-center justify-between text-xs"
            style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
          >
            <span className="font-mono text-[11px]" style={{ color: "var(--text-tertiary)" }}>
              Zeilen {offset + 1}–{Math.min(offset + PAGE_SIZE, data.total_rows)} von{" "}
              {data.total_rows.toLocaleString("de-DE")}
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={offset === 0 || loading}
                onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border text-xs disabled:opacity-40"
                style={{ borderColor: "var(--border)", background: "var(--surface)" }}
              >
                <ChevronLeft className="w-3.5 h-3.5" />
                Zurück
              </button>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= data.total_rows || loading}
                onClick={() => setOffset((o) => o + PAGE_SIZE)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border text-xs disabled:opacity-40"
                style={{ borderColor: "var(--border)", background: "var(--surface)" }}
              >
                Weiter
                <ChevronRight className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
