import { useEffect, useState } from "react";
import { ArrowUpRight, ChartColumn, ChevronDown, Info, RefreshCw, Table2 } from "lucide-react";
import { api } from "../api/client";
import type { ChatMessage, ColumnProfile, Distribution, SessionDetail, TableProfile } from "../types";

interface Props {
  session: SessionDetail;
  onPreview: (name: string) => void;
  onResult: (message: ChatMessage) => void;
  onUpdate: (session: SessionDetail) => void;
  onAsk?: (question: string) => void;
  busy: boolean;
  compact: boolean;
}

const pretty = (key: string) => key === "rabatt_anteil" ? "Rabatt" : (key.charAt(0).toUpperCase() + key.slice(1))
  .replace(/_pct$/, " (%)").replace(/_eur$/, " (€)").replace(/\bId$|_id$/, " ID").replace(/_/g, " ").trim();
const format = (v: number) => v.toLocaleString("de-DE", { maximumFractionDigits: 6 });
const share = (n: number, total: number) =>
  (n / total).toLocaleString("de-DE", { style: "percent", maximumFractionDigits: 1 });

function category(c: ColumnProfile) {
  return !c.is_numeric && !c.is_temporal && c.unique_count >= 2 && c.unique_count <= 12;
}

function firstColumn(t: TableProfile) {
  return t.columns.find(category) ??
    t.columns.find(c => c.is_numeric && !/(^|_)(id|plz|code|nr)$/.test(c.name)) ??
    t.columns.find(c => c.is_temporal) ?? t.columns[0];
}

export function Overview({ session, onPreview, onResult, onAsk, onUpdate, busy, compact }: Props) {
  const tables = session.profile.tables;
  const [tableName, setTable] = useState(() => {
    const ordered = [...tables].sort((a,b) => b.row_count - a.row_count);
    return (ordered.find(t => t.columns.some(category)) ?? ordered[0])?.name;
  });
  const table = tables.find(t => t.name === tableName) ?? tables[0];
  const [selected, setSelected] = useState("");
  const column = table?.columns.find(c => c.name === selected) ?? (table && firstColumn(table));
  const [expanded, setExpanded] = useState(!compact);
  const [saving, setSaving] = useState(false);
  const [formatNotice, setNotice] = useState("");
  const [notesOpen, setNotesOpen] = useState(false);
  const [explore, setExplore] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  async function reanalyze() {
    setRefreshing(true);
    setNotice("");
    try {
      onUpdate(await api.reanalyze(session.session_id));
      setNotice("Datenqualität, Auffälligkeiten und Einstiegsfragen sind neu berechnet.");
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "Neu analysieren ist fehlgeschlagen.");
    } finally { setRefreshing(false); }
  }
  // Titel- und Summenzeilen sind reine Importhinweise. Nur echte Formatfragen brauchen eine Entscheidung.
  const importNotes = session.format_checks?.filter(c => c.kind === "header" || c.kind === "summary") ?? [];
  const check = session.format_checks?.find(c => !c.selected && c.kind !== "header" && c.kind !== "summary");
  const health = session.data_health;
  const healthNotes = health?.issues.filter(i => i.severity !== "info") ?? [];
  async function confirm(alternative: boolean) {
    if (!check) return;
    setSaving(true);
    try {
      const updated = await api.confirmFormat(session.session_id, check, alternative);
      const result = updated.format_checks?.find(c => c.table === check.table && c.column === check.column && c.kind === check.kind)?.result;
      onUpdate(updated);
      setTable(check.table);
      setSelected(result ?? check.column);
      setExplore(true);
      setNotice(result && result !== check.column ? "Die neue Spalte „" + pretty(result) + "“ ist ausgewählt. Die Originalwerte bleiben erhalten." : "Auswahl gespeichert.");
    } catch (e) {
      setNotice(e instanceof Error ? e.message : "Auswahl konnte nicht gespeichert werden.");
    } finally { setSaving(false); }
  }
  useEffect(() => setExpanded(!compact), [compact]);
  if (!table || !column) return null;
  const level = !health ? "" : health.score >= 85 ? "good" : health.score >= 60 ? "ok" : "bad";

  return (
    <section className="overview">
      {compact && <button className="overview-toggle" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
        <ChartColumn size={17} /> Datenübersicht <ChevronDown size={16} />
      </button>}
      {expanded && <>
        <div className="overview-head">
          <div className="min-w-0">
            <h1 className="truncate">{session.title}</h1>
            <div className="overview-meta">
              <span>{session.table_count} {session.table_count === 1 ? "Tabelle" : "Tabellen"}</span>
              <span>{format(session.row_count)} Zeilen</span>
              {health && <button className={`health-badge ${level}`} aria-expanded={notesOpen}
                onClick={() => setNotesOpen(!notesOpen)} title="Hinweise zu Datenqualität und Import">
                Datenqualität {health.score}/100
                <Info size={14} />
              </button>}
            </div>
          </div>
          <button onClick={() => onPreview(table.name)}><Table2 size={16} /> Tabelle ansehen</button>
        </div>
        {notesOpen && (healthNotes.length + importNotes.length) > 0 && <ul className="overview-notes">
          {healthNotes.map(i => <li key={i.message} className={i.severity}>{i.message}</li>)}
          {importNotes.map(n => <li key={n.table + n.kind + n.sample}>{pretty(n.table)}: {n.sample}.</li>)}
        </ul>}
        {notesOpen && <button className="reanalyze-btn" disabled={busy || refreshing} onClick={reanalyze}>
          <RefreshCw size={14} className={refreshing ? "animate-spin" : ""} />
          {refreshing ? "Prüfe die Daten neu…" : "Neu analysieren"}
          <span>Prüfungen mit dem aktuellen Stand von DataChat wiederholen, ohne neu hochzuladen</span>
        </button>}
        {check && <section className="format-check">
          <strong>{pretty(check.table)}{check.column ? ` · ${pretty(check.column)}` : ""}</strong>
          {check.kind === "mixed" ? <p>Unterschiedliche Einheiten ({check.sample}). Die Werte bleiben als Text erhalten.</p>
            : <p>Wie ist „{check.sample}“ gemeint? Deine Auswahl gilt für diese Spalte.</p>}
          <button disabled={busy || saving} onClick={() => confirm(false)}>{check.current || "Verstanden"}</button>
          {check.alternative && <button disabled={busy || saving} onClick={() => confirm(true)}>{check.alternative}</button>}
        </section>}
        {formatNotice && <p role="status" className="compare-note">{formatNotice}</p>}
        {(session.profile.findings?.length ?? 0) > 0 && <section className="scan-findings" aria-label="Auffälligkeiten">
          <h2>Auffälligkeiten</h2>
          <div className="scan-grid">
            {session.profile.findings!.map(f => <article key={f.question} className="scan-finding">
              <h3>{f.title}</h3>
              <p>{f.text}</p>
              {onAsk && <button disabled={busy} onClick={() => onAsk(f.question)}>Nachfragen<ArrowUpRight size={15} /></button>}
            </article>)}
          </div>
          <p className="compare-note">Schnellscan über alle Zeilen, ohne deine Fachregeln. „Nachfragen“ rechnet mit ihnen.</p>
        </section>}
        {onAsk && session.starter_questions.length > 0 && (
          <div className="suggestions">
            <h2>{session.files[0]?.filename === "nordlicht_handel_demo.duckdb" ? "Fertige Auswertungen" : "Fragen zum Einstieg"}</h2>
            {session.starter_questions.map(question =>
              <button key={question} disabled={busy} onClick={() => onAsk(question)}>
                {question}<ArrowUpRight size={16} />
              </button>)}
          </div>
        )}
        <section className="explore">
          <button className="explore-toggle" aria-expanded={explore} onClick={() => setExplore(!explore)}>
            <ChartColumn size={17} /> Daten erkunden <span>Verteilung je Spalte und Vergleiche</span> <ChevronDown size={16} />
          </button>
          {explore && <>
            <div className="overview-controls">
              <label>Tabelle
                <select value={table.name} onChange={e => { setTable(e.target.value); setSelected(""); }}>
                  {tables.map(t => <option key={t.name} value={t.name}>{pretty(t.name)}</option>)}
                </select>
              </label>
              <label>Spalte
                <select value={column.name} onChange={e => setSelected(e.target.value)}>
                  {table.columns.map(c => <option key={c.name} value={c.name}>{pretty(c.name)}</option>)}
                </select>
              </label>
            </div>
            <Breakdown key={"distribution/" + table.name + "/" + column.name} id={session.session_id} table={table} column={column}
              demo={session.files[0]?.filename === "nordlicht_handel_demo.duckdb"} />
            <Compare key={"compare/" + table.name + "/" + column.name} id={session.session_id} table={table} column={column}
              onResult={onResult} busy={busy} />
          </>}
        </section>
      </>}
    </section>
  );
}

function Compare({ id, table, column, onResult, busy }: Pick<Props, "onResult" | "busy"> & {
  id: string; table: TableProfile; column: ColumnProfile;
}) {
  const [metricName, setMetric] = useState("");
  const [groupName, setGroup] = useState("");
  const [method, setMethod] = useState("avg");
  const [basis, setBasis] = useState("");
  const [forecast, setForecast] = useState(false);
  const [filterColumn, setFilterColumn] = useState("");
  const [filterValue, setFilterValue] = useState("");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const metrics = table.columns.filter(c => c.is_numeric && !/(^|_)(id|code|plz|nr|nummer|zip|year|jahr)$/.test(c.name));
  const groups = table.columns.filter(c => !c.is_numeric && !/(^|_)id$/.test(c.name));
  if (!metrics.length || !groups.length) return null;
  const metric = metrics.find(c => c.name === (metricName || column.name)) ?? metrics[0];
  const group = groups.find(c => c.name === (groupName || column.name)) ?? groups.find(category) ?? groups[0];
  const percent = metric.name.endsWith("_pct");
  const bases = metrics.filter(m => m !== metric && !m.name.endsWith("_pct"));
  const denominator = bases.find(c => c.name === basis) ?? bases[0];
  const canForecast = !percent && method !== "ratio" && /^(DATE|TIMESTAMP)/.test(group.type);
  // Filter nur über Spalten mit überschaubaren Werten (z. B. Status), damit die Auswahl vollständig ist.
  const filterable = table.columns.filter(c => c.top_values.length > 1 && c.name !== group.name);
  const filterCol = filterable.find(c => c.name === filterColumn);
  const filter = filterCol && filterValue ? { column: filterCol.name, value: filterValue } : undefined;

  const compare = async () => {
    setError("");
    setRunning(true);
    try {
      onResult(await api.compare(id, table.name, group.name, metric.name, method,
        method === "ratio" ? denominator?.name : undefined, canForecast && forecast, filter));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Der Vergleich ist fehlgeschlagen.");
    } finally {
      setRunning(false);
    }
  };
  return <details className="compare">
    <summary><ChartColumn size={17} /> Werte vergleichen <ChevronDown size={16} /></summary>
    <div className="overview-controls">
      <select aria-label="Berechnung" value={method} onChange={e => setMethod(e.target.value)}>
        <option value="avg">Durchschnitt</option>
        <option value="median">Median</option>
        {!percent && <option value="sum">Summe</option>}
        {!percent && bases.length > 0 && <option value="ratio">Quote in %</option>}
      </select>
      <label>von
        <select value={metric.name} onChange={e => {
          setMetric(e.target.value);
          if (["sum", "ratio"].includes(method) && e.target.value.endsWith("_pct")) setMethod("avg");
        }}>
          {metrics.map(c => <option key={c.name} value={c.name}>{pretty(c.name)}</option>)}
        </select>
      </label>
      {method === "ratio" && <label>geteilt durch
        <select value={denominator?.name} onChange={e => setBasis(e.target.value)}>
          {bases.map(c => <option key={c.name} value={c.name}>{pretty(c.name)}</option>)}
        </select>
      </label>}
      <label>nach
        <select value={group.name} onChange={e => setGroup(e.target.value)}>
          {groups.map(c => <option key={c.name} value={c.name}>{pretty(c.name)}{c.name !== "monat" && c.is_temporal && /^(DATE|TIMESTAMP)/.test(c.type) && " (Monat)"}</option>)}
        </select>
      </label>
      {filterable.length > 0 && <label>nur wo
        <select aria-label="Filterspalte" value={filterCol?.name ?? ""} onChange={e => { setFilterColumn(e.target.value); setFilterValue(""); }}>
          <option value="">alle Zeilen</option>
          {filterable.map(c => <option key={c.name} value={c.name}>{pretty(c.name)}</option>)}
        </select>
        {filterCol && <select aria-label="Filterwert" value={filterValue} onChange={e => setFilterValue(e.target.value)}>
          <option value="">Wert wählen</option>
          {filterCol.top_values.map(v => <option key={v} value={v}>{v}</option>)}
        </select>}
      </label>}
      <button className="dc-primary-btn" disabled={busy || running || Boolean(filterCol && !filterValue)} onClick={compare}>{running ? "Berechne…" : "Vergleichen"}</button>
    </div>
    {method === "ratio" && <p className="compare-note">Die Quote teilt beide Summen. Nur Zeilen mit beiden Werten und positiver Bezugsgröße zählen.</p>}
    {canForecast && <label className="compare-note"><input type="checkbox" checked={forecast} onChange={e => setForecast(e.target.checked)} />
      Ausblick für drei Monate ergänzen (ab zwölf vollständigen Monaten)</label>}
    {error && <p role="alert" className="mt-3 text-[var(--red)]">{error}</p>}
  </details>;
}

function Breakdown({ id, table, column, demo }: { id: string; table: TableProfile; column: ColumnProfile; demo: boolean }) {
  const [data, setData] = useState<Distribution>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api.distribution(id, table.name, column.name, controller.signal)
      .then(setData).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [id, table.name, column.name]);

  if (error) return <p role="alert">{error}</p>;
  if (!data) return <div role="status" aria-label="Werte werden gezählt" className="shimmer rounded-3xl h-64" />;
  const { groups, count, kind, summary, other } = data;
  if (!count) return <p>Diese Spalte enthält keine auswertbaren Werte.</p>;

  const numeric = kind === "number";
  const temporal = kind === "year" || kind === "month";
  const discount = demo && column.name === "rabatt_anteil";
  const currency = column.name.match(/_(usd|chf|gbp|inr)$/)?.[1];
  const unit = discount || column.name.endsWith("_pct") ? " %" :
    column.name.endsWith("_eur") || (demo && /preis|kosten/.test(column.name)) ? " €" :
    currency ? " " + currency.toUpperCase() : "";
  const number = (v: number) => format(v * (discount ? 100 : 1)) + unit;
  const leader = groups.reduce((a,b) => a.count >= b.count ? a : b);
  const tie = groups.filter(g => g.count === leader.count).length > 1;
  const missing = table.row_count - count;
  const field = pretty(column.name);
  const subject = pretty(table.name);
  const isId = /(^|_)(id|nr|plz|code|zip|nummer)$/.test(column.name);
  if (isId || (!numeric && !temporal && data.distinct === count && count > 6)) {
    return <article className="id-summary">
      <Table2 size={22} />
      <div><h2>{field} · {subject}</h2>
        <p>{format(count)} Einträge mit {format(data.distinct ?? count)} unterschiedlichen Werten.
          {data.distinct === count ? " Jeder Wert kommt genau einmal vor." : ""}
          {missing > 0 ? " " + format(missing) + " Werte fehlen." : ""}</p>
        <p>Wähle eine andere Spalte, um die Verteilung zu sehen.</p>
      </div>
    </article>;
  }
  const label = (v: string | number) => typeof v === "number" ? number(v) :
    kind === "month" ? v.slice(5) + "/" + v.slice(0,4) : v || "(leer)";

  return (
    <div className="breakdown" aria-live="polite">
      <article className="highlight dc-hero-card">
        <h2>{numeric ? field + " · Median" : tie || temporal ? "Einträge mit Wert" : label(leader.label)}</h2>
        <strong>{numeric ? number(summary.median!) : tie || temporal ? format(count) : share(leader.count, count)}</strong>
        <p>{numeric ? "Mindestens die Hälfte der Werte liegt bei diesem Wert oder darunter." :
          temporal ? `Von ${column.min?.slice(0,10).split("-").reverse().join(".")} bis ${column.max?.slice(0,10).split("-").reverse().join(".")}` :
          tie ? "Mehrere Werte kommen gleich häufig vor." :
          <>{format(leader.count)} von {format(count)} Einträgen haben diesen Wert.</>}</p>
        <div>{numeric ? <>Durchschnitt <b>{((summary.average ?? 0) * (discount ? 100 : 1)).toLocaleString("de-DE", {maximumFractionDigits: 2})}{unit}</b></> :
          <>Zeilen in der Tabelle <b>{format(table.row_count)}</b></>}</div>
      </article>
      <article className="bars">
        <h2>{subject} nach {kind === "year" ? field + " (Jahr)" : kind === "month" ? field + " (Monat)" : field}</h2>
        <p className="bars-key">{numeric ? "Anzahl je Wertebereich" : "Anzahl und Anteil der Einträge"}</p>
        <div className="bar-list">
          {groups.map((g, i) => {
            const name = label(g.label) + (g.end !== null && g.end !== g.label ? " bis " + number(g.end) : "");
            return <div className="bar-row" key={i}>
              <span title={name}>{name}</span>
              <span className="track"><i style={{width: `${100 * g.count / leader.count}%`}} /></span>
              <b>{format(g.count)}</b>
              <span>{share(g.count, count)}</span>
            </div>;
          })}
          {!!other && <p>{format(other)} weitere Einträge {temporal ? "aus früheren Jahren" : "mit anderen Werten"} ({share(other,count)})</p>}
        </div>
        <p>{format(count)} ausgewertet · {missing ? format(missing) + " fehlend oder ungültig" : "Keine fehlenden Werte"}</p>
      </article>
    </div>
  );
}
