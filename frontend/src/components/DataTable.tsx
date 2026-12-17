import { useMemo, useState } from "react";
import { ArrowUpDown, ChevronDown, Download, Search, Table2 } from "lucide-react";
import { api } from "../api/client";
import type { TableData } from "../types";
import { columnLabel } from "../labels";

interface Props {
  sessionId: string;
  sql: string;
  table: TableData;
  totalRows: number;
  truncated?: boolean;
  defaultOpen?: boolean;
}

const PAGE_SIZE = 25;

export function DataTable({
  sessionId,
  sql,
  table,
  totalRows,
  truncated = false,
  defaultOpen = false,
}: Props) {
  const [open, setOpen] = useState(defaultOpen);
  const [search, setSearch] = useState("");
  const [sortCol, setSortCol] = useState<number | null>(null);
  const [sortDir, setSortDir] = useState<"asc" | "desc">("asc");
  const [page, setPage] = useState(0);
  const [exporting, setExporting] = useState<"csv" | "json" | null>(null);
  const [exportError, setExportError] = useState("");

  const isNumericCol = useMemo(
    () =>
      table.columns.map((_, ci) => {
        const sample = table.rows.slice(0, 15).map((r) => r[ci]).filter((v) => v !== null && v !== undefined && v !== "");
        return sample.length > 0 && sample.every((v) => typeof v === "number");
      }),
    [table]
  );

  const filteredAndSorted = useMemo(() => {
    const q = search.trim().toLowerCase();
    let list = q
      ? table.rows.filter((row) =>
          row.some((cell) => cell !== null && String(cell).toLowerCase().includes(q))
        )
      : table.rows;

    if (sortCol !== null) {
      const idx = sortCol;
      const dir = sortDir === "asc" ? 1 : -1;
      list = [...list].sort((a, b) => {
        const av = a[idx];
        const bv = b[idx];
        if (av === bv) return 0;
        if (av === null || av === undefined) return 1;
        if (bv === null || bv === undefined) return -1;
        if (typeof av === "number" && typeof bv === "number") return (av - bv) * dir;
        return String(av).localeCompare(String(bv), "de") * dir;
      });
    }
    return list;
  }, [table.rows, search, sortCol, sortDir]);

  const pageCount = Math.max(1, Math.ceil(filteredAndSorted.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const visibleRows = filteredAndSorted.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE);

  const toggleSort = (ci: number) => {
    if (sortCol === ci) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortCol(ci);
      setSortDir(isNumericCol[ci] ? "desc" : "asc");
    }
    setPage(0);
  };

  const handleExport = async (fmt: "csv" | "json") => {
    setExportError("");
    setExporting(fmt);
    try {
      await api.exportQuery(sessionId, {
        sql: sql || undefined,
        columns: sql ? undefined : table.columns,
        rows: sql ? undefined : table.rows,
        format: fmt,
        filename: "datachat_ergebnis",
      });
    } catch (e) {
      setExportError(e instanceof Error ? e.message : "Export fehlgeschlagen.");
    } finally {
      setExporting(null);
    }
  };

  return (
    <div className="mt-3">
      {exportError && <p role="alert" className="text-xs text-[var(--red)]">{exportError}</p>}
      {truncated && !sql && <p className="text-xs text-[var(--amber)]">Der Export enthält nur die sichtbare Vorschau.</p>}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className="inline-flex items-center gap-1.5 text-xs font-medium transition-colors"
          style={{ color: "var(--text-secondary)" }}
        >
          <ChevronDown
            className="w-3.5 h-3.5 transition-transform"
            style={{ transform: open ? "none" : "rotate(-90deg)" }}
          />
          <Table2 className="w-3.5 h-3.5" />
          <span>
            {open ? "Tabelle ausblenden" : "Tabelle anzeigen"} ·{" "}
            <span className="font-mono">
              {totalRows.toLocaleString("de-DE")} {totalRows === 1 ? "Zeile" : "Zeilen"}
            </span>
            {truncated && ` (Vorschau: ${table.rows.length})`}
          </span>
        </button>

        {(sql || table.rows.length > 0) && (
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => handleExport("csv")}
              disabled={exporting !== null}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-mono border transition-colors"
              style={{
                background: "var(--bg-subtle)",
                borderColor: "var(--border)",
                color: "var(--text-secondary)",
              }}
              title="Vollständiges Ergebnis als CSV für Excel herunterladen"
            >
              <Download className="w-3 h-3" />
              {exporting === "csv" ? "…" : "CSV"}
            </button>
            <button
              type="button"
              onClick={() => handleExport("json")}
              disabled={exporting !== null}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-[11px] font-mono border transition-colors"
              style={{
                background: "var(--bg-subtle)",
                borderColor: "var(--border)",
                color: "var(--text-secondary)",
              }}
              title="Vollständiges Ergebnis als JSON herunterladen"
            >
              <Download className="w-3 h-3" />
              {exporting === "json" ? "…" : "JSON"}
            </button>
          </div>
        )}
      </div>

      {open && (
        <div
          className="mt-2.5 rounded-xl border overflow-hidden anim-fade-in"
          style={{ borderColor: "var(--border)", background: "var(--surface)" }}
        >
          {table.rows.length > 8 && (
            <div
              className="px-3 py-2 border-b flex items-center justify-between gap-2"
              style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
            >
              <div className="relative flex-1 max-w-xs">
                <Search
                  className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2"
                  style={{ color: "var(--text-tertiary)" }}
                />
                <input
                  type="text"
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(0);
                  }}
                  placeholder="In Ergebnissen filtern…"
                  className="w-full pl-8 pr-2.5 py-1 text-xs rounded-lg border outline-none"
                  style={{
                    background: "var(--surface)",
                    borderColor: "var(--border)",
                    color: "var(--text-primary)",
                  }}
                />
              </div>
              <span className="text-[11px] font-mono" style={{ color: "var(--text-tertiary)" }}>
                {filteredAndSorted.length} Treffer
              </span>
            </div>
          )}

          <div className="overflow-x-auto max-h-80 overflow-y-auto">
            <table className="w-full border-collapse text-xs">
              <thead>
                <tr
                  className="sticky top-0 z-10 border-b"
                  style={{ background: "var(--bg-subtle)", borderColor: "var(--border)" }}
                >
                  {table.columns.map((col, ci) => (
                    <th
                      key={`${col}-${ci}`}
                      onClick={() => toggleSort(ci)}
                      className="px-3.5 py-2.5 font-mono text-[11px] uppercase tracking-wider cursor-pointer select-none whitespace-nowrap"
                      style={{
                        textAlign: isNumericCol[ci] ? "right" : "left",
                        color: sortCol === ci ? "var(--text-primary)" : "var(--text-tertiary)",
                      }}
                    >
                      <span className="inline-flex items-center gap-1" title={col}>
                        {columnLabel(col)}
                        <ArrowUpDown className="w-3 h-3 opacity-50" />
                      </span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {visibleRows.map((row, ri) => (
                  <tr
                    key={ri}
                    className="border-t transition-colors hover:bg-[var(--bg-hover)]"
                    style={{ borderColor: "var(--border)" }}
                  >
                    {row.map((val, ci) => (
                      <td
                        key={ci}
                        className="px-3.5 py-2 whitespace-nowrap"
                        style={{
                          textAlign: isNumericCol[ci] ? "right" : "left",
                          fontFamily: isNumericCol[ci] ? "var(--font-mono)" : "var(--font-sans)",
                          fontWeight: isNumericCol[ci] ? 500 : 400,
                          color: "var(--text-primary)",
                        }}
                      >
                        {val === null || val === undefined || val === "" ? (
                          <span className="font-mono" style={{ color: "var(--text-tertiary)" }}>
                            —
                          </span>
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
          </div>

          {pageCount > 1 && (
            <div
              className="px-3.5 py-2 border-t flex items-center justify-between text-xs"
              style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
            >
              <span className="font-mono text-[11px]" style={{ color: "var(--text-tertiary)" }}>
                Seite {safePage + 1} von {pageCount}
              </span>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={safePage === 0}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  className="px-2.5 py-1 rounded-md border text-[11px] disabled:opacity-40"
                  style={{ borderColor: "var(--border)", background: "var(--surface)" }}
                >
                  Zurück
                </button>
                <button
                  type="button"
                  disabled={safePage >= pageCount - 1}
                  onClick={() => setPage((p) => Math.min(pageCount - 1, p + 1))}
                  className="px-2.5 py-1 rounded-md border text-[11px] disabled:opacity-40"
                  style={{ borderColor: "var(--border)", background: "var(--surface)" }}
                >
                  Weiter
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
