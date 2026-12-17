import { useEffect, useRef } from "react";
import { getInstanceByDom } from "echarts/core";
import { Findings } from "./Findings";
import { StatCard, statCardHtml } from "./StatCard";
import { Download, FileText, PinOff, Printer, X } from "lucide-react";
import type { ChatMessage, SessionDetail } from "../types";
import { ChartView } from "./ChartView";

function renderSimpleBold(text: string) {
  return text.replace(/^\s*[-*•]\s+/gm, "• ").split(/(\*\*[^*]+\*\*)/g).map((part, idx) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
      <strong key={idx} className="font-semibold" style={{ color: "var(--text-primary)" }}>
        {part.slice(2, -2)}
      </strong>
    ) : (
      <span key={idx}>{part}</span>
    )
  );
}

interface Props {
  session: SessionDetail;
  pinnedMessages: ChatMessage[];
  onClose: () => void;
  onUnpin: (messageId: string) => void;
}

function escapeHtml(str: string): string {
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function buildStandaloneReportHtml(session: SessionDetail, messages: ChatMessage[], images: Map<string, string>): string {
  const dateStr = new Date().toLocaleDateString("de-DE", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });

  const sections = messages
    .map((m, idx) => {
      const results = m.artifacts?.length ? m.artifacts : [m];
      const details = results.map(result => {
        const { columns, rows } = result.table;
        const tableHtml = columns.length && rows.length
          ? `<table><thead><tr>${columns.map(c => `<th>${escapeHtml(c)}</th>`).join("")}</tr></thead>
              <tbody>${rows.slice(0, 40).map(row =>
                `<tr>${row.map(cell => `<td>${escapeHtml(typeof cell === "number" ? cell.toLocaleString("de-DE", {maximumFractionDigits: 8}) : String(cell ?? "—"))}</td>`).join("")}</tr>`
              ).join("")}</tbody></table>`
          : "";
        const title = "title" in result && result.title !== m.question && results.length > 1 ? `<h3>${escapeHtml(result.title)}</h3>` : "";
        const note = result.truncated || rows.length > 40
          ? `<p>Vorschau der ersten ${Math.min(40, rows.length)} von ${result.total_rows.toLocaleString("de-DE")} Zeilen.</p>`
          : "";
        const code = result.python_code || result.sql;
        const codeHtml = code
          ? `<details><summary>${result.python_code ? "Python-Analyse" : "SQL-Abfrage"}</summary><pre>${escapeHtml(code)}</pre></details>`
          : "";
        const info = "insights" in result ? result.insights : undefined;
        const stats = info?.cards.length ? '<dl>' + info.cards.map(c =>
          `<div><dt>${escapeHtml(c.label)}</dt><dd>${escapeHtml(c.value)}</dd><small>${escapeHtml(c.context)}</small></div>`
        ).join("") + '</dl>' : "";
        const notes = info?.notes.map(n => `<p class="note">${escapeHtml(n)}</p>`).join("") ?? "";
        const src = images.get(result.id);
        const figure = src ? `<img alt="${escapeHtml("title" in result ? result.title : m.question)}" src="${src}" />` : "";
        const table = figure && tableHtml ? `<details><summary>Werte ansehen</summary>${tableHtml}${note}</details>` : tableHtml + note;
        const card = "stat_test" in result && result.stat_test ? statCardHtml(result.stat_test) : "";
        return title + stats + notes + card + figure + table + codeHtml;
      }).join("");
      return `
        <section class="card">
          <div class="idx">Erkenntnis #${idx + 1}</div>
          <h2>${escapeHtml(m.question)}</h2>
          <p class="answer">${escapeHtml(m.answer).replace(/^\s*[-*•]\s+/gm, "• ").replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/\n/g, "<br/>")}</p>
          ${m.warning ? `<p>${escapeHtml(m.warning)}</p>` : ""}
          ${details}
        </section>`;
    })
    .join("\n");

  return `<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>DataChat Bericht: ${escapeHtml(session.title)}</title>
<style>
  body { font-family: system-ui, -apple-system, sans-serif; color: #171717; background: #fafafa; margin: 0; padding: 32px; line-height: 1.6; }
  .wrap { max-width: 900px; margin: 0 auto; }
  header { border-bottom: 2px solid #171717; padding-bottom: 16px; margin-bottom: 28px; }
  h1 { margin: 0 0 6px; font-size: 26px; }
  .meta { color: #666; font-size: 13px; font-family: ui-monospace, monospace; }
  .card { background: #fff; border: 1px solid #e5e5e5; border-radius: 14px; padding: 22px; margin-bottom: 20px; page-break-inside: avoid; }
  .idx { font-size: 11px; text-transform: uppercase; letter-spacing: 0.08em; color: #1d7347; font-family: ui-monospace, monospace; }
  h2 { margin: 6px 0 12px; font-size: 17px; }
  .answer { margin: 0 0 14px; font-size: 14.5px; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; margin-top: 12px; }
  th, td { border-bottom: 1px solid #eee; padding: 7px 10px; text-align: left; }
  th { background: #f6f6f6; font-family: ui-monospace, monospace; font-size: 11px; text-transform: uppercase; }
  details { margin-top: 14px; }
  summary { cursor: pointer; font-size: 12px; color: #666; font-family: ui-monospace, monospace; }
  pre { background: #f5f5f5; padding: 12px; border-radius: 8px; overflow-x: auto; font-size: 11.5px; }
  body { background:#f4f7f4; color:#183328; overflow-wrap:anywhere; }
  header { background:#153f30; color:white; padding:28px; border-radius:20px; border:none; }
  .meta { color:#d5eadc; font-family:inherit; }
  .card { border-radius:20px; padding:28px; border-color:#dbe7de; }
  .idx,summary,th { font-family:inherit; }
  img { display:block; max-width:100%; margin:18px auto; border-radius:14px; }
  dl { display:flex; flex-wrap:wrap; gap:16px; padding:16px; background:#edf6ef; border-radius:14px; }
  .stat { border:1px solid #dbe7de; border-radius:16px; padding:18px; margin:16px 0; }
  .stat > strong { font-size:16px; }
  .sr { display:grid; grid-template-columns:minmax(90px,1fr) 3fr minmax(110px,auto); gap:12px; align-items:center; font-size:13px; margin:6px 0; }
  .st { position:relative; height:14px; background:#eef3ef; border-radius:7px; }
  .st i { position:absolute; top:4px; height:6px; background:#9cc8ae; border-radius:3px; }
  .st b { position:absolute; top:1px; width:12px; height:12px; margin-left:-6px; border-radius:50%; background:#1d7347; }
  dl div { flex:1 1 125px; } dt,small,.note { color:#4a665a; font-size:12px; }
  dd { margin:2px 0; font-size:21px; font-weight:650; color:#165e3c; }
  details,.card { overflow:auto; } .note { border-left:3px solid #b88430; padding-left:10px; }
  @media(max-width:600px){ body { padding:6px; } .card,header { padding:16px; } }
  @media print { body { padding:0; background:white; } img, dl { break-inside:avoid; } header,.meta { color:#183328; } }
</style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>${escapeHtml(session.title)}</h1>
      <div class="meta">DataChat Analysebericht · ${dateStr} · ${session.table_count} Tabellen · ${session.row_count.toLocaleString("de-DE")} Zeilen</div>
    </header>
    ${sections}
  </div>
</body>
</html>`;
}

export function ReportModal({ session, pinnedMessages, onClose, onUnpin }: Props) {
  const bodyRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const handleExportHtml = () => {
    const images = new Map<string, string>();
    bodyRef.current?.querySelectorAll<HTMLElement>("[data-chart-view]").forEach(node => {
      const id = node.closest<HTMLElement>("[data-result]")?.dataset.result;
      const plot = getInstanceByDom(node);
      if (id && plot) images.set(id, plot.getDataURL({ type: "png", pixelRatio: 2,
        backgroundColor: getComputedStyle(node.parentElement!).backgroundColor, excludeComponents: ["dataZoom"] }));
    });
    const html = buildStandaloneReportHtml(session, pinnedMessages, images);
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${session.title.replace(/[^a-z0-9_-]/gi, "_").slice(0, 48)}_bericht.html`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  return (
    <div
      className="report-dialog fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50 anim-fade-in"
      onClick={onClose}
    >
      <div
        className="w-full max-w-4xl max-h-[88vh] rounded-2xl border flex flex-col overflow-hidden"
        style={{
          background: "var(--surface)",
          borderColor: "var(--border-strong)",
          boxShadow: "var(--shadow-lg)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className="px-5 py-3.5 border-b flex flex-wrap items-center justify-between gap-2"
          style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
        >
          <div className="flex items-center gap-2">
            <FileText className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <h2 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
              Bericht · {session.title} ({pinnedMessages.length})
            </h2>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!pinnedMessages.length}
              onClick={handleExportHtml}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-40"
              style={{ background: "var(--text-primary)", color: "var(--bg)" }}
            >
              <Download className="w-3.5 h-3.5" />
              HTML-Bericht
            </button>
            <button
              type="button"
              disabled={!pinnedMessages.length}
              onClick={() => window.print()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-medium disabled:opacity-40"
              style={{ borderColor: "var(--border)", background: "var(--surface)", color: "var(--text-primary)" }}
            >
              <Printer className="w-3.5 h-3.5" />
              Drucken / PDF
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Bericht schließen"
              className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)]"
              style={{ color: "var(--text-secondary)" }}
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div ref={bodyRef} className="report-body flex-1 overflow-y-auto p-5 space-y-5">
          {!!pinnedMessages.length && <header className="report-cover">
            <p>Analysebericht · {new Date().toLocaleDateString("de-DE")}</p>
            <h2>{session.title}</h2>
            <p>{session.row_count.toLocaleString("de-DE")} Zeilen · {pinnedMessages.length} {pinnedMessages.length === 1 ? "Auswertung" : "Auswertungen"}</p>
          </header>}
          {pinnedMessages.length === 0 ? (
            <p className="text-sm text-center py-12" style={{ color: "var(--text-tertiary)" }}>
              Pinne beliebige Antworten im Chat über das Pin-Symbol an, um deinen teilbaren Analysebericht zusammenzustellen.
            </p>
          ) : (
            pinnedMessages.map((msg, idx) => (
              <div
                key={msg.id}
                className="rounded-xl border p-4"
                style={{ borderColor: "var(--border)", background: "var(--bg-subtle)" }}
              >
                <div className="flex items-start justify-between gap-2 mb-2">
                  <div>
                    <span className="text-[11px] font-mono uppercase" style={{ color: "var(--accent)" }}>
                      Erkenntnis #{idx + 1}
                    </span>
                    <h3 className="text-sm font-semibold" style={{ color: "var(--text-primary)" }}>
                      {msg.question}
                    </h3>
                  </div>
                  <button
                    type="button"
                    onClick={() => onUnpin(msg.id)}
                    title="Vom Bericht entfernen"
                    className="p-1.5 rounded-lg hover:bg-[var(--bg-hover)]"
                    style={{ color: "var(--text-tertiary)" }}
                  >
                    <PinOff className="w-3.5 h-3.5" />
                  </button>
                </div>
                <p className="text-xs leading-relaxed whitespace-pre-line" style={{ color: "var(--text-secondary)" }}>
                  {renderSimpleBold(msg.answer)}
                </p>
                {msg.warning && <p className="text-xs text-[var(--amber)]">{msg.warning}</p>}
                {(msg.artifacts?.length ? msg.artifacts : [msg]).map(result => (
                  <div key={result.id} data-result={result.id}>
                    {"title" in result && result.title !== msg.question && (msg.artifacts?.length ?? 0) > 1 && <h4 className="result-title">{result.title}</h4>}
                    <Findings data={"insights" in result ? result.insights : undefined} />
                    {"stat_test" in result && result.stat_test && <StatCard test={result.stat_test} />}
                    {result.truncated && <p className="text-xs">Vorschau der ersten {result.table.rows.length} von {result.total_rows} Zeilen.</p>}
                    {result.chart && result.chart.type !== "none" && <ChartView chart={result.chart} height={260} />}
                    {!!result.table.rows.length && <details className="result-values">
                      <summary>Werte ansehen{result.table.rows.length > 40 ? " (erste 40 Zeilen)" : ""}</summary>
                      <table><thead><tr>{result.table.columns.map((c,i) => <th key={i}>{c}</th>)}</tr></thead>
                        <tbody>{result.table.rows.slice(0,40).map((row,r) => <tr key={r}>{row.map((v,i) =>
                          <td key={i}>{typeof v === "number" ? v.toLocaleString("de-DE", {maximumFractionDigits:8}) : String(v ?? "—")}</td>)}</tr>)}</tbody>
                      </table>
                    </details>}
                  </div>
                ))}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
