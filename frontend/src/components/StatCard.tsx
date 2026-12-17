import { CircleCheck, CircleHelp, CircleMinus } from "lucide-react";
import type { StatTest } from "../types";

const num = (v: number, digits: number) =>
  v.toLocaleString("de-DE", { minimumFractionDigits: digits, maximumFractionDigits: digits });

const pText = (p: number) => (p < 0.001 ? "p < 0,001" : "p = " + num(p, p < 0.01 ? 3 : 2));

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

function parts(test: StatTest) {
  const unit = test.unit === "%" ? " %" : test.unit ? " " + test.unit : "";
  const diffUnit = test.diff_unit ? " " + test.diff_unit : "";
  const fmt = (v: number) => num(v, test.digits);
  const effectText = test.kind === "groups"
    ? `${num(test.effect.share_pct ?? 100 * test.effect.value, 1)} % der Schwankung erklärt`
    : `Cramérs V = ${num(test.effect.value, 2)}`;
  const main = test.tests[0];
  const lows = test.groups.map(g => g.low), highs = test.groups.map(g => g.high);
  let lo = Math.min(...lows), hi = Math.max(...highs);
  if (!(hi > lo)) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.06;
  const pos = (v: number) => (100 * (v - (lo - pad))) / (hi - lo + 2 * pad);
  const rangeKey = test.kind === "groups"
    ? "Durchschnitt je Gruppe. Der Balken zeigt den Bereich, in dem der tatsächliche Wert vermutlich liegt (95 %)."
    : "Anteil je Gruppe. Der Balken zeigt den Bereich, in dem der tatsächliche Anteil vermutlich liegt (95 %).";
  return { unit, diffUnit, fmt, effectText, main, pos, rangeKey };
}

const ICONS = { yes: CircleCheck, no: CircleMinus, unclear: CircleHelp };

/** Entscheidungskarte: Urteil in Alltagssprache, Bereich je Gruppe, Statistik-Details eingeklappt. */
export function StatCard({ test }: { test: StatTest }) {
  const { unit, diffUnit, fmt, effectText, main, pos, rangeKey } = parts(test);
  const Icon = ICONS[test.verdict] ?? CircleHelp;
  return (
    <section className="stat-card" data-verdict={test.verdict} aria-label={test.headline}>
      <header>
        <Icon size={22} aria-hidden />
        <div>
          <p className="stat-kicker">{test.value_label} nach {test.group_label}</p>
          <h4>{test.headline}</h4>
        </div>
      </header>
      <p className="stat-summary">{test.summary}</p>
      <dl className="stat-facts">
        <div><dt>Größe des Unterschieds</dt><dd>{cap(test.effect.label)}</dd><dd>{effectText}</dd></div>
        <div><dt>Zufall als Erklärung</dt><dd>{cap(test.chance)}</dd><dd>{pText(main.p)}</dd></div>
        <div><dt>Datenbasis</dt><dd>{test.n.toLocaleString("de-DE")} Werte</dd><dd>{test.groups.length} Gruppen</dd></div>
      </dl>
      <div className="stat-ranges">
        <p className="bars-key">{rangeKey}</p>
        {test.groups.map(g => (
          <div className="stat-range-row" key={g.name}>
            <span title={g.name}>{g.name}</span>
            <span className="stat-track" aria-hidden>
              <i style={{ left: `${pos(g.low)}%`, width: `${Math.max(0.8, pos(g.high) - pos(g.low))}%` }} />
              <b style={{ left: `${pos(g.value)}%` }} />
            </span>
            <span className="stat-value">
              {fmt(g.value)}{unit}
              <small>{g.hits !== undefined ? `${g.hits} von ${g.n}` : `n = ${g.n}`}</small>
            </span>
          </div>
        ))}
      </div>
      <details className="stat-details">
        <summary>Statistik-Details</summary>
        <ul>
          {test.tests.map(t => (
            <li key={t.name}>{t.name}: {t.statistic !== null ? `Prüfgröße ${num(t.statistic, 2)}, ` : ""}{pText(t.p)}</li>
          ))}
          <li>{test.effect.name}: {num(test.effect.value, 3)} ({test.effect.label})</li>
          {test.max_plausible_diff !== null && test.verdict !== "yes" && (
            <li>Größter mit den Daten vereinbarer Unterschied zwischen zwei Gruppen: {fmt(test.max_plausible_diff)}{diffUnit}</li>
          )}
        </ul>
        {test.pairs.length > 0 && (
          <table>
            <thead><tr><th>Vergleich</th><th>Unterschied</th><th>95-%-Bereich</th><th>p (korrigiert)</th></tr></thead>
            <tbody>
              {test.pairs.slice(0, 6).map(p => (
                <tr key={p.a + p.b}>
                  <td>{p.a} über {p.b}</td>
                  <td>{fmt(p.diff)}{diffUnit}</td>
                  <td>{fmt(p.low)} bis {fmt(p.high)}</td>
                  <td>{pText(p.p).replace("p ", "")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {test.notes.map(n => <p key={n}>{n}</p>)}
      </details>
    </section>
  );
}

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

/** Dieselbe Karte als eigenständiges HTML für den Berichtsexport. */
export function statCardHtml(test: StatTest): string {
  const { unit, fmt, effectText, main, pos, rangeKey } = parts(test);
  const rows = test.groups.map(g => `<div class="sr"><span>${esc(g.name)}</span><span class="st">` +
    `<i style="left:${pos(g.low)}%;width:${Math.max(0.8, pos(g.high) - pos(g.low))}%"></i>` +
    `<b style="left:${pos(g.value)}%"></b></span><span>${esc(fmt(g.value) + unit)} ` +
    `<small>${g.hits !== undefined ? `${g.hits} von ${g.n}` : `n = ${g.n}`}</small></span></div>`).join("");
  return `<div class="stat"><strong>${esc(test.headline)}</strong><p>${esc(test.summary)}</p>` +
    `<dl><div><dt>Größe des Unterschieds</dt><dd>${esc(cap(test.effect.label))}</dd><small>${esc(effectText)}</small></div>` +
    `<div><dt>Zufall als Erklärung</dt><dd>${esc(cap(test.chance))}</dd><small>${esc(pText(main.p))}</small></div>` +
    `<div><dt>Datenbasis</dt><dd>${test.n.toLocaleString("de-DE")} Werte</dd><small>${test.groups.length} Gruppen</small></div></dl>` +
    `<p class="note">${esc(rangeKey)}</p>${rows}</div>`;
}
