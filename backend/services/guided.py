"""Reproducible, model-independent analyses for the built-in retail dataset."""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from statistics import mean, median

from services import chart, insights
from services.insights import month
from services.sql_guard import execute_safe_sql

SALES = """FROM bestellpositionen p JOIN bestellungen b ON b.id = p.bestellung_id"""
NET = "p.menge * p.einzelpreis * (1 - p.rabatt_anteil)"
MONTHLY = f"""SELECT strftime(b.bestelldatum, '%Y-%m') AS monat,
       round(sum({NET}), 2) AS netto_umsatz_eur
{SALES}
WHERE b.status = 'abgeschlossen'
GROUP BY 1 ORDER BY 1"""
MARGIN = f"""SELECT a.kategorie, round(sum({NET}), 2) AS umsatz_eur,
       round(100 * sum({NET} - p.menge * a.einkaufspreis) / nullif(sum({NET}), 0), 1) AS marge_pct
{SALES} JOIN produkte a ON a.id = p.produkt_id
WHERE b.status = 'abgeschlossen'
GROUP BY 1 ORDER BY 2 DESC"""
RETURNS = f"""SELECT a.produktname,
       count(DISTINCT b.id) FILTER (WHERE b.status = 'retourniert') AS retouren,
       count(DISTINCT b.id) AS bestellungen,
       round(100 * retouren / nullif(bestellungen, 0), 1) AS retourenquote_pct
{SALES} JOIN produkte a ON a.id = p.produkt_id
GROUP BY 1 ORDER BY 4 DESC, 3 DESC"""
REGIONS = f"""SELECT k.region, k.segment, round(sum({NET}), 2) AS umsatz_eur
{SALES} JOIN kunden k ON k.id = b.kunden_id
WHERE b.status = 'abgeschlossen'
GROUP BY 1, 2 ORDER BY sum(sum({NET})) OVER (PARTITION BY k.region) DESC, 3 DESC"""
BASE = "- **Basis:** abgeschlossene Bestellungen (nach Rabatt, ohne Versandkosten)"


def normalize(question):
    return re.sub(r"[\W_]+", "", question.casefold())


def demo_answer(sid: str, meta: dict, question: str) -> dict | None:
    if not any(f["filename"] == "nordlicht_handel_demo.duckdb" and f["size_bytes"] == 0 for f in meta["files"]):
        return None
    questions = meta.get("starter_questions", [])
    key = normalize(question)
    task = next((idx for idx, q in enumerate(questions[:4]) if normalize(q) == key), None)
    if key in {"wieentwickeltsichderumsatzindennächstendreimonaten", "umsatzprognose", "3monatsprognose"}:
        task = 0
    if key.startswith("welchekennzahlenundauffälligkeitensindamwichtigstenzeigemirinbiszudreidiagrammen"):
        task = 4
    if task is None or len(questions) != 4 or "monatliche Netto-Umsatz" not in questions[0]:
        return None
    if meta.get("semantic_context") != DEMO_RULE:
        return None  # free-form custom business definitions need the agent
    arts = []

    def result(title, sql, kind=None):
        data = execute_safe_sql(sid, sql)
        if data.error or data.truncated or not data.rows:
            raise ValueError(data.error or "Die Beispieldaten sind unvollständig.")
        art = dict(id=str(uuid.uuid4()), kind="sql", title=title, sql=data.sql, duration_ms=data.duration_ms,
                   total_rows=data.total_rows, truncated=False, warning=data.warning,
                   chart=chart.detect(data.columns, data.rows, preferred_type=kind),
                   table=dict(columns=data.columns, rows=data.rows))
        art["insights"] = insights.describe(art)
        arts.append(art)
        return data.rows

    def money(v):
        return f"{v:,.2f}".translate(str.maketrans(",.", ".,")) + " €"

    if task == 0:
        rows = result("Monatlicher Netto-Umsatz und Ausblick", MONTHLY)
        art = arts[0]
        insights.add_forecast(art, 3)
        prev, last = rows[-2], rows[-1]
        delta = last[1] - prev[1]
        top = max(rows, key=lambda x: x[1])
        future = art["table"]["rows"][-3:]
        # Einordnung: Ein Monatsvergleich allein macht aus einem Ausreißer im Vormonat schnell einen "Einbruch".
        base = median(r[1] for r in rows[-14:-2])
        lines = [f"**Netto-Umsatz {month(last[0])}: {money(last[1])}**",
                 f"- **Zum Vormonat:** {'−' if delta < 0 else '+'}{money(abs(delta))} ({month(prev[0])}: {money(prev[1])})",
                 f"- **Median der 12 Monate davor:** {money(base)} (vor {month(prev[0])})"]
        if prev[1] >= 1.5 * base or prev[1] <= base / 1.5:
            lines.append(f"- **Einordnung:** {month(prev[0])} war ungewöhnlich {'hoch' if prev[1] > base else 'niedrig'}"
                         + (f", {month(last[0])} liegt {insights.fmt(abs(100 * (last[1] - base) / base), 1)} % "
                            f"{'über' if last[1] >= base else 'unter'} dem Median" if base > 0 else ""))
        elif base > 0:
            lines.append(f"- **Einordnung:** {month(last[0])} liegt {insights.fmt(abs(100 * (last[1] - base) / base), 1)} % "
                         f"{'über' if last[1] >= base else 'unter'} dem Median")
        if top is not prev:
            lines.append(f"- **Höchster Monat:** {month(top[0])} ({money(top[1])})")
        lines.append(f"- **Ausblick:** {money(mean(r[2] for r in future))} pro Monat (grobe Orientierung, Werte schwanken stark)")
        answer = "\n".join(lines + [BASE])
    elif task == 1:
        rows = result("Umsatz und Marge je Kategorie", MARGIN)
        best = max(rows, key=lambda r: r[2])
        answer = "\n".join([f"**Umsatzstärkste Kategorie: {rows[0][0]}**",
                            f"- **Umsatz:** {money(rows[0][1])}",
                            f"- **Höchste Marge:** {best[0]} ({insights.fmt(best[2])} %)",
                            "- **Marge:** Anteil nach Wareneinkauf (weitere Kosten nicht erfasst)", BASE])
    elif task == 2:
        from scipy.stats import fisher_exact
        rows = result("Anteil retournierter Bestellungen je Produkt", RETURNS, "bar")
        counts = execute_safe_sql(sid, "SELECT count(*) FILTER (WHERE status='retourniert'), count(*) FROM bestellungen")
        if counts.error or not counts.rows:
            raise ValueError("Die Vergleichsgruppe fehlt.")
        total_returns, total = counts.rows[0]
        product, returned, n, pct = rows[0]
        rest = total - n
        other = total_returns - returned
        p = fisher_exact([[returned, n-returned], [other, rest-other]], alternative="two-sided").pvalue
        adjusted = min(1., p * len(rows))
        verdict = "statistisch auffällig" if adjusted < .05 else "statistisch nicht eindeutig"
        answer = "\n".join([
            f"**Höchste Retourenquote: {product}**",
            f"- **Quote:** {insights.fmt(pct)} % ({returned} von {n} Bestellungen)",
            f"- **Übrige Bestellungen:** {insights.fmt(100 * other / rest, 1)} % ({other} von {rest})",
            f"- **Unterschied:** {verdict}",
            "- **Einschränkung:** Retoure nur je Bestellung erfasst, auslösender Artikel unbekannt",
            f"- **Statistik:** {'p < 0,001' if adjusted < .001 else 'p = ' + insights.fmt(adjusted, 3)} (exakter "
            f"Fisher-Test, Bonferroni-Korrektur für {len(rows)} Produkte, Bestellungen als unabhängig angenommen)"])
        arts[0]["insights"]["notes"].append("Basis sind alle Bestellungen inklusive Stornos. Eine Bestellung kann mehrere Produkte enthalten.")
    elif task == 3:
        rows = result("Umsatz nach Region und Kundengruppe", REGIONS)
        totals = defaultdict(float)
        for region, _, v in rows:
            totals[region] += v
        region, segment, amount = rows[0]
        answer = "\n".join([f"**Umsatzstärkste Region: {region}**",
                            f"- **Netto-Umsatz:** {money(totals[region])}",
                            f"- **Stärkste Kundengruppe dort:** {segment} ({money(amount)}, "
                            f"{insights.fmt(100 * amount / totals[region], 1)} %)", BASE])
    else:
        totals = result("Auf einen Blick", f"""SELECT round(sum({NET}),2) AS netto_umsatz_eur,
            count(DISTINCT b.id) AS bestellungen, round(sum({NET})/count(DISTINCT b.id),2) AS bestellwert_eur
            {SALES} WHERE b.status='abgeschlossen'""")[0]
        months = result("Netto-Umsatz im Zeitverlauf", MONTHLY)
        cats = result("Umsatz und Marge je Kategorie", MARGIN)
        peak = max(months, key=lambda r: r[1])
        answer = "\n".join([f"**Netto-Umsatz gesamt: {money(totals[0])}**",
                            f"- **Bestellungen:** {totals[1]}",
                            f"- **Mittlerer Bestellwert:** {money(totals[2])}",
                            f"- **Stärkster Monat:** {month(peak[0])} ({money(peak[1])})",
                            f"- **Größte Kategorie:** {cats[0][0]} ({insights.fmt(100*cats[0][1]/totals[0], 1)} % des Umsatzes)",
                            f"- **Höchste Marge:** {max(cats, key=lambda r:r[2])[0]} (nach Einkaufskosten)", BASE])
    primary = arts[-1]
    return dict(id=str(uuid.uuid4()), created_at=datetime.now(timezone.utc).isoformat(),
                question="Überblick über Umsatz und Marge" if task == 4 else question, mode="sql",
                model="duckdb", success=True, error=None, warning=None, sql=primary["sql"],
                answer=answer, chart=primary["chart"], table=primary["table"], artifacts=arts,
                total_rows=primary["total_rows"], truncated=False, duration_ms=sum(a["duration_ms"] for a in arts),
                steps=[], followups=[q for i, q in enumerate(questions) if i != task][:3], pinned=False)


DEMO_RULE = (
    "Netto-Umsatz pro Position = menge * einzelpreis * (1 - rabatt_anteil). "
    "Für reguläre Umsatzanalysen nur Bestellungen mit status = 'abgeschlossen' berücksichtigen "
    "(außer bei expliziten Fragen nach Retouren oder Stornos)."
)
