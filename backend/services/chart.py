"""
Intelligente, frage-bewusste Visualisierungs-Engine für Apache ECharts.
Beherrscht 12 Visualisierungstypen:
- kpi: Einzelzeilen-Kennzahlen mit Einheiten
- gauge: Halbkreis-Fortschritt / Quoten (0–100 %) oder Status-Anteile
- pie: Kreis-/Donut-Diagramm (Anteile bei 2–7 positiven Kategorien)
- bar: Balken (vertikal & horizontal für Rankings und lange Namen)
- stacked_bar: Gestapelte Balken (inkl. Auto-Pivot für 2D-Long-Format)
- line / area: Zeitreihen, Trends, Prognosen
- combo: Dual-Axis (z. B. Umsatz in € als Balken + Marge/Quote in % als Linie)
- scatter: Zusammenhang zwischen 2 numerischen Größen
- heatmap: Korrelations- & Kohortenmatrizen
- treemap: Anteilige Strukturen bei vielen Kategorien (>6)
- histogram: Automatische Verteilungs-Bins bei einzelnen numerischen Spalten
"""
from __future__ import annotations

import math
import re
from typing import Any

_DATE_NAME_RE = re.compile(
    r"(datum|date|monat|month|jahr|year|quartal|quarter|periode|period|zeit|time|woche|week|tag|day)",
    re.IGNORECASE,
)
_ISO_DATE_VAL_RE = re.compile(r"^\d{4}(?:[-/]\d{2}(?:[-/]\d{2})?|[- ]?Q[1-4]|[- ]?W\d{2})?$")
_ID_COL_RE = re.compile(
    r"(^id$|_id$|^nr$|^nummer$|^number$|^code$|^plz$|^zip$|^key$)",
    re.IGNORECASE,
)
_PERCENT_NAME_RE = re.compile(
    r"(quote|pct|prozent|percent|anteil|rate|rabatt|wachstum|veraenderung|kum_pct|share|ratio|retention|fortschritt|progress)",
    re.IGNORECASE,
)
_CURRENCY_NAME_RE = re.compile(
    r"(umsatz|preis|kosten|betrag|euro|eur\b|revenue|sales|profit|gewinn|bestellwert|spend|price|cost|income|budget|db_|deckungsbeitrag)",
    re.IGNORECASE,
)
_MARGIN_NAME_RE = re.compile(r"(marge|margin)", re.IGNORECASE)
# Anzahlen bleiben Zahlen, auch wenn der Name ein Geldwort enthält (anzahl_kunden_mit_umsatz).
_COUNT_NAME_RE = re.compile(r"(^|_)(anzahl|count|cnt|num|n|stueckzahl|fallzahl)(_|$)", re.IGNORECASE)

# Frage-Intentions-Muster für noch präzisere automatische Chart-Auswahl
_AVERAGE_RE = re.compile(r"(^|_)(mean|avg|average|durchschnitt\w*|mittel\w*|median|schnitt)(_|$)", re.I)
_SIZE_OR_SPREAD_RE = re.compile(
    r"^(n|count|anzahl|fallzahl|std|sd|sem|var|varianz|standardabweichung|stichprobe)$"
    r"|^(anzahl|count|n|fallzahl|std|sd|sem)_|_(count|n|std|sd|sem|anzahl)$"
    r"|^(von|bis|untergrenze|obergrenze|ci_low|ci_high|q1|q3|p25|p75)(_|$)", re.I)
_Q_SHARE_RE = re.compile(
    r"\b(anteil|anteile|verteilung|verteilen|verteilt|zusammensetzung|prozentual|marktanteil|aufteilung|split|share|pie|kreis|donut)\b",
    re.IGNORECASE,
)
_Q_RANK_RE = re.compile(
    r"\b(top|rang|ranking|meisten|höchste|niedrigste|beste|schlechteste|vergleich|vergleiche|sortiert)\b",
    re.IGNORECASE,
)
_Q_GAUGE_RE = re.compile(
    r"\b(quote|abschlussquote|zielerreichung|fortschritt|wie viel prozent|wie hoch ist der anteil|bestellstatus|erfolgreich abgeschlossen)\b",
    re.IGNORECASE,
)


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        number = float(str(val).strip().replace(",", "."))
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


def is_identifier(name: str) -> bool:
    return bool(_ID_COL_RE.search(name) or re.search(r"_(?:plz|zip|nr|nummer|code)$", name, re.I))


def month_index(value: str) -> int | None:
    m = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])(?:-01)?", value)
    return int(m[1]) * 12 + int(m[2]) - 1 if m else None


def _calendar(points: list[dict], key: str, metrics: list[str]) -> dict:
    labels = [str(p[key]) for p in points]
    if len(set(labels)) != len(labels) or not all(_ISO_DATE_VAL_RE.fullmatch(v) for v in labels):
        return {}
    points.sort(key=lambda p: p[key])
    attrs = {"chronological": True}
    months = [month_index(str(p[key])) for p in points]
    if None in months or len(set(months)) < len(points) or months[-1] - months[0] > 600:
        return attrs
    by_month = dict(zip(months, points))
    missing = months[-1] - months[0] + 1 - len(points)
    if missing:
        attrs["missing_months"] = missing
        points[:] = [by_month.get(n, {key: f"{n//12:04d}-{n%12+1:02d}", **dict.fromkeys(metrics)})
                     for n in range(months[0], months[-1] + 1)]
    return attrs


def _looks_temporal(col_name: str, values: list[Any]) -> bool:
    if _DATE_NAME_RE.search(col_name):
        return True
    non_empty = [str(v).strip() for v in values[:12] if v is not None and str(v).strip()]
    if not non_empty:
        return False
    matches = sum(1 for v in non_empty if _ISO_DATE_VAL_RE.match(v))
    return matches >= max(1, int(len(non_empty) * 0.7))


def explicit_unit(col_name: str) -> str:
    suffix = col_name.lower().rsplit("_", 1)[-1]
    return {"usd": "USD", "gbp": "GBP", "chf": "CHF", "inr": "INR",
            "dollar": "$", "yen_yuan": "¥", "eur": "€", "pct": "%"}.get(
                "yen_yuan" if col_name.lower().endswith("_yen_yuan") else suffix, "")


def _infer_unit(col_name: str, sample_vals: list[float]) -> str:
    unit = explicit_unit(col_name)
    if unit:
        return {"€": "currency", "%": "percent"}.get(unit, unit)
    if _COUNT_NAME_RE.search(col_name):
        return "number"
    if _PERCENT_NAME_RE.search(col_name):
        return "percent"
    if _MARGIN_NAME_RE.search(col_name):
        if sample_vals and max(abs(v) for v in sample_vals) <= 100.5:
            return "percent"
        return "currency"
    if _CURRENCY_NAME_RE.search(col_name):
        return "currency"
    return "number"


def _empty_chart() -> dict[str, Any]:
    return {
        "type": "none",
        "data": [],
        "x_key": "",
        "y_keys": [],
        "secondary_y_key": None,
        "units": {},
        "horizontal": False,
        "available_types": [],
        "kpis": [],
        "heatmap": None,
        "gauge": None,
    }


def _build_histogram(col_name: str, values: list[float]) -> dict[str, Any] | None:
    """Erstellt ein automatisches Verteilungs-Histogramm für eine einzelne numerische Rohspalte."""
    if len(values) < 10:
        return None
    vmin, vmax = min(values), max(values)
    if vmax <= vmin:
        return None

    n_bins = max(6, min(12, int(round(math.sqrt(len(values))))))
    step = (vmax - vmin) / n_bins
    if not math.isfinite(step) or step <= 0:
        return None
    decimals = min(12, max(0, 1 - math.floor(math.log10(step))))
    counts = [0] * n_bins
    for v in values:
        idx = int((v - vmin) / step)
        if idx >= n_bins:
            idx = n_bins - 1
        counts[idx] += 1

    unit = _infer_unit(col_name, values)
    data = []
    for i, c in enumerate(counts):
        lo = vmin + i * step
        hi = vmin + (i + 1) * step
        label = f"{lo:,.{decimals}f}–{hi:,.{decimals}f}".translate(str.maketrans(",.", ".,"))
        data.append({"bereich": label, "haeufigkeit": c})

    return {
        "type": "histogram",
        "data": data,
        "x_key": "bereich",
        "y_keys": ["haeufigkeit"],
        "secondary_y_key": None,
        "units": {"haeufigkeit": "number", "_bin_unit": unit},
        "horizontal": False,
        "available_types": ["histogram", "bar", "area"],
        "kpis": [],
        "heatmap": None,
        "gauge": None,
    }


def _try_build_matrix_heatmap(
    columns: list[str],
    rows: list[list[Any]],
    text_idx: list[int],
    metric_idx: list[int],
) -> dict[str, Any] | None:
    if len(text_idx) != 1 or len(metric_idx) < 3 or len(rows) < 3 or len(rows) > 25:
        return None

    label_i = text_idx[0]
    y_labels = [str(r[label_i]) for r in rows]
    x_labels = [columns[i] for i in metric_idx]

    all_vals: list[float] = []
    points: list[list[Any]] = []
    for yi, row in enumerate(rows):
        for xi, ci in enumerate(metric_idx):
            v = _to_float(row[ci]) if ci < len(row) else None
            if v is not None:
                all_vals.append(v)
                points.append([xi, yi, round(v, 3)])

    if not all_vals:
        return None

    is_square_corr = set(x_labels) == set(y_labels)
    is_corr_range = min(all_vals) >= -1.01 and max(all_vals) <= 1.01 and any(abs(v) < 1.0 for v in all_vals)
    is_cohort = any(k in columns[label_i].lower() for k in ("kohort", "cohort", "monat", "segment")) and len(metric_idx) >= 4

    if not (is_square_corr or is_corr_range or is_cohort):
        return None

    vmin = -1.0 if (is_square_corr and min(all_vals) < 0) else min(all_vals)
    vmax = 1.0 if (is_square_corr and max(all_vals) <= 1.01) else max(all_vals)

    return {
        "type": "heatmap",
        "data": [],
        "x_key": columns[label_i],
        "y_keys": x_labels,
        "secondary_y_key": None,
        "units": {c: _infer_unit(c, all_vals) for c in x_labels},
        "horizontal": False,
        "available_types": ["heatmap"],
        "kpis": [],
        "heatmap": {
            "x_labels": x_labels,
            "y_labels": y_labels,
            "points": points,
            "min": round(vmin, 3),
            "max": round(vmax, 3),
            "diverging": vmin < 0 < vmax,
        },
        "gauge": None,
    }


def _try_auto_pivot(
    columns: list[str],
    rows: list[list[Any]],
    text_idx: list[int],
    metric_idx: list[int],
    preferred_type: str | None = None,
) -> dict[str, Any] | None:
    if len(text_idx) < 2 or len(metric_idx) != 1 or len(rows) < 4:
        return None

    t0, t1 = text_idx[0], text_idx[1]
    t0_vals = [str(r[t0]) if r[t0] is not None else "—" for r in rows]
    t1_vals = [str(r[t1]) if r[t1] is not None else "—" for r in rows]

    t0_temp = _looks_temporal(columns[t0], t0_vals)
    t1_temp = _looks_temporal(columns[t1], t1_vals)

    if t1_temp and not t0_temp:
        x_i, s_i = t1, t0
    elif t0_temp and not t1_temp:
        x_i, s_i = t0, t1
    elif len(set(t0_vals)) >= len(set(t1_vals)):
        x_i, s_i = t0, t1
    else:
        x_i, s_i = t1, t0

    x_key = columns[x_i]
    m_i = metric_idx[0]
    m_col = columns[m_i]

    ordered_x: list[str] = []
    seen_x: set[str] = set()
    ordered_s: list[str] = []
    seen_s: set[str] = set()
    grid: dict[tuple[str, str], float] = {}
    all_vals: list[float] = []

    for row in rows:
        xv = "—" if row[x_i] is None else str(row[x_i])
        sv = "—" if row[s_i] is None else str(row[s_i])
        mv = _to_float(row[m_i])
        if mv is None:
            continue
        if xv not in seen_x:
            seen_x.add(xv)
            ordered_x.append(xv)
        if sv not in seen_s:
            seen_s.add(sv)
            ordered_s.append(sv)
        if (xv, sv) in grid or sv == x_key:
            return None  # Keine implizite Summierung von Einzelwerten oder Quoten.
        grid[(xv, sv)] = mv
        all_vals.append(mv)

    if len(ordered_x) < 2 or len(ordered_x) == len(rows) or not (2 <= len(ordered_s) <= 10):
        return None

    unit = _infer_unit(m_col, all_vals)
    pivoted: list[dict[str, Any]] = []
    for xv in ordered_x:
        pt: dict[str, Any] = {x_key: xv}
        for sv in ordered_s:
            pt[sv] = grid.get((xv, sv))
        pivoted.append(pt)

    is_temp = _looks_temporal(x_key, ordered_x)
    available = ["bar", "line", "area"]
    if unit != "percent" and not re.search(r"median|durchschnitt|avg|mittelwert|preis|price", m_col, re.I):
        available.insert(0, "stacked_bar")
    heatmap_payload = None
    if not is_temp and len(ordered_x) <= 20:
        pts = [
            [xi, yi, grid[(xv, sv)]]
            for yi, sv in enumerate(ordered_s)
            for xi, xv in enumerate(ordered_x)
            if (xv, sv) in grid
        ]
        heatmap_payload = {
            "x_labels": ordered_x,
            "y_labels": ordered_s,
            "points": pts,
            "min": round(min(all_vals), 2) if all_vals else 0.0,
            "max": round(max(all_vals), 2) if all_vals else 1.0,
            "diverging": (min(all_vals) < 0 < max(all_vals)) if all_vals else False,
        }
        available.append("heatmap")

    if preferred_type in available:
        chart_type = preferred_type
    elif is_temp:
        chart_type = "line"
    else:
        chart_type = available[0]

    return {
        "type": chart_type,
        **(_calendar(pivoted, x_key, ordered_s) if is_temp else {}),
        "data": pivoted,
        "x_key": x_key,
        "y_keys": ordered_s,
        "secondary_y_key": None,
        "units": {sv: unit for sv in ordered_s},
        "horizontal": False,
        "available_types": available,
        "kpis": [],
        "heatmap": heatmap_payload,
        "gauge": None,
    }


def detect(
    columns: list[str],
    rows: list[list[Any]],
    preferred_type: str | None = None,
    question: str = "",
) -> dict[str, Any]:
    """
    Analysiert Spalten, Zeilen und Frage-Intention und erzeugt die optimale ECharts-Konfiguration.
    """
    if not columns or not rows:
        return _empty_chart()

    text_idx: list[int] = []
    num_idx: list[int] = []
    col_samples: dict[int, list[float]] = {}

    for ci, col in enumerate(columns):
        sample = [r[ci] for r in rows if ci < len(r)]
        non_null = [v for v in sample if v is not None and str(v).strip() != ""]
        if not non_null:
            text_idx.append(ci)
            continue
        if is_identifier(col) or (_DATE_NAME_RE.search(col) and all(
            (fv := _to_float(v)) is not None and 1900 <= fv <= 2100 for v in non_null
        )):
            text_idx.append(ci)
            continue
        floats = [fv for v in non_null if (fv := _to_float(v)) is not None]
        if len(floats) == len(non_null) and not any(isinstance(v, str) and re.fullmatch(r"0\d+", v) for v in non_null):
            num_idx.append(ci)
            col_samples[ci] = floats
        else:
            text_idx.append(ci)

    # 1. Einzelzeilen-Ergebnis: Halbkreis-Gauge (bei Prozentwert 0–100) oder KPI-Karten
    if len(rows) == 1:
        kpis: list[dict[str, Any]] = []
        row0 = rows[0]
        for ci, col in enumerate(columns):
            if ci >= len(row0):
                continue
            val = row0[ci]
            if val is None or str(val).strip() == "":
                continue
            is_num = ci in num_idx
            unit = _infer_unit(col, col_samples.get(ci, [])) if is_num else "text"
            kpis.append({"label": col, "value": val, "is_numeric": is_num, "unit": unit})

        if not kpis or not any(k["is_numeric"] for k in kpis):
            return _empty_chart()

        # Halbkreis-Gauge wenn genau 1 Prozent-/Quotenwert (0–100) vorliegt
        pct_kpis = [k for k in kpis if k["unit"] == "percent" and isinstance(k["value"], (int, float)) and 0 <= float(k["value"]) <= 100]
        if len(pct_kpis) == 1 and len(kpis) == 1 and not re.search(
            r"wachstum|veraenderung|delta|änderung|marge|differenz", pct_kpis[0]["label"], re.I
        ):
            pk = pct_kpis[0]
            pct_val = round(float(pk["value"]), 1)
            return {
                "type": "gauge",
                "data": [],
                "x_key": "",
                "y_keys": [pk["label"]],
                "secondary_y_key": None,
                "units": {pk["label"]: "percent"},
                "horizontal": False,
                "available_types": ["gauge", "kpi"],
                "kpis": kpis,
                "heatmap": None,
                "gauge": {
                    "value": pct_val,
                    "label": pk["label"],
                    "segments": [
                        {"name": pk["label"], "value": pct_val},
                        {"name": "Übrige", "value": round(max(0.0, 100.0 - pct_val), 1)},
                    ],
                },
            }

        if len(kpis) <= 8:
            return {
                "type": "kpi",
                "data": [],
                "x_key": "",
                "y_keys": [],
                "secondary_y_key": None,
                "units": {},
                "horizontal": False,
                "available_types": ["kpi"],
                "kpis": kpis,
                "heatmap": None,
                "gauge": None,
            }
        return _empty_chart()

    if not num_idx:
        return _empty_chart()

    metric_idx = [i for i in num_idx if not is_identifier(columns[i])]
    if not metric_idx:
        return _empty_chart()

    # 2. Keine Textspalte: 1 numerische Spalte -> Histogramm; >=2 -> Scatterplot
    if not text_idx:
        if len(metric_idx) == 1:
            ci = metric_idx[0]
            all_nums = [fv for r in rows if ci < len(r) and (fv := _to_float(r[ci])) is not None]
            hist = _build_histogram(columns[ci], all_nums)
            if hist is not None:
                return hist
            return _empty_chart()

        x_i, y_i = metric_idx[0], metric_idx[1]
        x_key, y_key = columns[x_i], columns[y_i]
        pts = []
        for row in rows:
            xv = _to_float(row[x_i]) if x_i < len(row) else None
            yv = _to_float(row[y_i]) if y_i < len(row) else None
            if xv is not None and yv is not None:
                pts.append({x_key: xv, y_key: yv})
        if len(pts) >= 2:
            return {
                "type": "scatter",
                "data": pts,
                "x_key": x_key,
                "y_keys": [y_key],
                "secondary_y_key": None,
                "units": {
                    x_key: _infer_unit(x_key, col_samples.get(x_i, [])),
                    y_key: _infer_unit(y_key, col_samples.get(y_i, [])),
                },
                "horizontal": False,
                "available_types": ["scatter"],
                "kpis": [],
                "heatmap": None,
                "gauge": None,
            }
        return _empty_chart()

    # 3. Matrix-Heatmap (Korrelation / Kohorten)
    matrix_hm = _try_build_matrix_heatmap(columns, rows, text_idx, metric_idx)
    if matrix_hm is not None:
        return matrix_hm

    # 4. Auto-Pivot für 2D-Long-Format
    pivoted = _try_auto_pivot(columns, rows, text_idx, metric_idx, preferred_type=preferred_type)
    if pivoted is not None:
        return pivoted

    # 5. Standard-Struktur: 1 X-Achse + 1..4 Metriken (inkl. Dual-Axis Combo, Pie, Gauge-Segments, Treemap)
    x_idx = next((i for i in text_idx if not is_identifier(columns[i]) and any(
        r[i] is not None for r in rows)), text_idx[0])
    for ti in text_idx:
        vals_t = [rows[r][ti] for r in range(min(12, len(rows))) if ti < len(rows[r])]
        if _looks_temporal(columns[ti], vals_t):
            x_idx = ti
            break
    x_key = columns[x_idx]

    # Keep a verified total in the table, out of the comparison and its denominator.
    total_label = None
    totals = [r for r in rows if str(r[x_idx]).strip().casefold() in
              ("gesamt", "insgesamt", "gesamtsumme", "total", "grand total")]
    if len(totals) == 1 and len(rows) >= 3:
        detail = [r for r in rows if r is not totals[0]]
        additive = [i for i in metric_idx if _infer_unit(columns[i], col_samples[i]) != "percent"]
        if additive and all(
            _to_float(totals[0][i]) is not None and
            math.isclose(_to_float(totals[0][i]), sum(_to_float(r[i]) or 0 for r in detail), abs_tol=.01)
            for i in additive
        ):
            total_label = str(totals[0][x_idx])
            rows = detail

    units_all = {columns[ci]: _infer_unit(columns[ci], col_samples.get(ci, [])) for ci in metric_idx}
    # Show the rate, not its numerator and denominator as parallel measures.
    rates = [i for i in metric_idx if units_all[columns[i]] == "percent"]
    if len(rates) == 1 and len(metric_idx) >= 3 and all(
        i in rates or units_all[columns[i]] == "number" for i in metric_idx
    ):
        metric_idx = rates
    # Fallzahlen und Streuungsmaße gehören neben einem Durchschnitt in die Tabelle, nicht als zweite Achse.
    if any(_AVERAGE_RE.search(columns[i]) for i in metric_idx):
        kept = [i for i in metric_idx if not _SIZE_OR_SPREAD_RE.search(columns[i])]
        metric_idx = kept or metric_idx
    avgs: dict[int, float] = {}
    for ci in metric_idx:
        vals = [abs(v) for r in rows[:30] if ci < len(r) and (v := _to_float(r[ci])) is not None]
        avgs[ci] = sum(vals) / len(vals) if vals else 0.0

    secondary_y_key: str | None = None
    selected_idx = metric_idx[:4]

    if len(metric_idx) >= 2:
        first_ci = metric_idx[0]
        first_unit = units_all[columns[first_ci]]
        first_avg = avgs[first_ci]

        diff_scale_ci = None
        for ci in metric_idx[1:]:
            u = units_all[columns[ci]]
            ratio = (
                (max(first_avg, avgs[ci]) / max(min(first_avg, avgs[ci]), 1e-6))
                if (first_avg > 0 and avgs[ci] > 0)
                else 1.0
            )
            if u != first_unit or (ratio >= 10.0 and not any("prognose" in k for k in columns)):
                diff_scale_ci = ci
                break

        if diff_scale_ci is not None:
            selected_idx = [first_ci, diff_scale_ci]
            secondary_y_key = columns[diff_scale_ci]

    y_keys = [columns[ci] for ci in selected_idx]
    units = {k: units_all[k] for k in y_keys}

    data: list[dict[str, Any]] = []
    all_positive = True
    for row in rows:
        label_val = row[x_idx] if x_idx < len(row) else ""
        point: dict[str, Any] = {x_key: "" if label_val is None else str(label_val)}
        for ci in selected_idx:
            fv = _to_float(row[ci]) if ci < len(row) else None
            if fv is None or fv < 0:
                all_positive = False
            point[columns[ci]] = fv
        data.append(point)

    if len(data) < 2:
        return _empty_chart()

    x_vals = [d[x_key] for d in data]
    is_temporal = _looks_temporal(x_key, x_vals)
    max_label_len = max((len(str(v)) for v in x_vals), default=0)
    use_horizontal = (not is_temporal) and (secondary_y_key is None) and (max_label_len > 14 or len(data) > 6 or bool(_Q_RANK_RE.search(question)))

    q_wants_share = bool(_Q_SHARE_RE.search(question))
    q_wants_gauge = bool(_Q_GAUGE_RE.search(question))

    # Optional: Halbkreis-Gauge bei Status-Anteilen (2–4 positive Kategorien)
    gauge_payload = None
    # Einzelne Gruppenquoten haben unterschiedliche Nenner und bilden kein Ganzes.
    parts = (len(y_keys) == 1 and all_positive and not is_temporal
             and not re.search(r"durchschnitt|median|avg|mittelwert|preis|price|quote|index|score|gewichtung", y_keys[0], re.I)
             and units[y_keys[0]] != "percent" and len(set(x_vals)) == len(data)
             and sum(d[y_keys[0]] for d in data) > 0)
    if parts and 2 <= len(data) <= 4:
        yk = y_keys[0]
        total_sum = sum(float(d[yk] or 0) for d in data)
        if total_sum > 0:
            lead = next((d for d in data if str(d[x_key]).casefold() in ("abgeschlossen", "completed")
                         and "abschluss" in question.casefold()), data[0])
            lead_val = round(float(lead[yk]) * 100.0 / total_sum, 1)
            gauge_payload = {
                "value": lead_val,
                "label": str(lead[x_key]),
                "segments": [{"name": str(d[x_key]), "value": float(d[yk])} for d in [lead, *(p for p in data if p is not lead)]],
            }

    if secondary_y_key:
        available = ["combo", "bar", "line"]
    else:
        available = ["bar", "line", "area"]
        if len(y_keys) > 1 and "percent" not in units.values():
            available.insert(1, "stacked_bar")
        if parts and 2 <= len(data) <= 7:
            available.append("pie")
        if gauge_payload is not None:
            available.append("gauge")
        if parts and 4 <= len(data) <= 30:
            available.append("treemap")

    # Intelligente Default-Typ-Wahl (Datenstruktur + Frage-Intention)
    if preferred_type in available:
        chart_type = preferred_type
    elif secondary_y_key:
        chart_type = "combo"
    elif is_temporal:
        chart_type = "line"
    elif q_wants_gauge and "gauge" in available:
        chart_type = "gauge"
    elif q_wants_share and "pie" in available:
        chart_type = "pie"
    elif q_wants_share and "treemap" in available and len(data) > 7:
        chart_type = "treemap"
    else:
        chart_type = "bar"

    return {
        "type": chart_type,
        **(_calendar(data, x_key, y_keys) if is_temporal else {}),
        "total_label": total_label,
        "data": data,
        "x_key": x_key,
        "y_keys": y_keys,
        "secondary_y_key": secondary_y_key,
        "units": units,
        "horizontal": use_horizontal,
        "available_types": available,
        "kpis": [],
        "heatmap": None,
        "gauge": gauge_payload,
    }


def waterfall(columns: list[str], rows: list[list[Any]], metrics: dict[str, Any]) -> dict[str, Any]:
    """Wasserfall aus decompose_change: Ausgangswert, Beitrag je Segment, Endwert."""
    change_col = next((c for c in columns if c.startswith("veraenderung")), None)
    start_key = next((k for k in metrics if k.startswith("vorher")), None)
    if not change_col or not start_key or not rows:
        return detect(columns, rows)
    ci = columns.index(change_col)
    start = float(metrics[start_key])
    data = [{"label": str(metrics.get("von", "vorher")), "value": start, "base": 0.0, "kind": "total"}]
    level = start
    for row in rows:
        delta = float(row[ci] or 0)
        data.append({"label": str(row[0]), "value": delta, "base": round(min(level, level + delta), 2),
                     "kind": "up" if delta >= 0 else "down"})
        level += delta
    data.append({"label": str(metrics.get("bis", "nachher")), "value": round(level, 2), "base": 0.0, "kind": "total"})
    unit = _infer_unit(change_col, [])
    return {**_empty_chart(), "type": "waterfall", "data": data, "x_key": "label", "y_keys": ["value"],
            "units": {"value": unit}, "available_types": ["waterfall"]}


# Geldspalten ohne Währungsangabe zeigen kein Währungszeichen. Deutsche Spaltennamen sprechen für Euro.
_GERMAN_MONEY_RE = re.compile(r"(umsatz|preis|kosten|betrag|erlös|erloes|gehalt|brutto|netto|bestellwert|"
                              r"deckungsbeitrag|gewinn|euro)", re.I)
_RULE_CURRENCY = [(re.compile(r"\b(usd|us-dollar|dollar)\b|\$", re.I), "USD"), (re.compile(r"\b(gbp|pfund)\b|£", re.I), "GBP"),
                  (re.compile(r"\b(chf|franken)\b", re.I), "CHF"), (re.compile(r"\b(eur|euro)\b|€", re.I), "€")]


def session_currency(meta: dict[str, Any]) -> str:
    """Währung der Sitzung: aus den Fachregeln, aus Spaltenendungen (_eur, _usd) oder deutschen Geldspalten.
    Leer, wenn die Daten keine Währung erkennen lassen."""
    rules = meta.get("semantic_context") or ""
    named = [code for pattern, code in _RULE_CURRENCY if pattern.search(rules)]
    if len(named) == 1:
        return named[0]
    names = [c["name"] for t in (meta.get("profile") or {}).get("tables", []) for c in t.get("columns", [])]
    explicit = {explicit_unit(n) for n in names} - {"", "%"}
    if len(explicit) == 1:
        return explicit.pop()
    if not explicit and any(_GERMAN_MONEY_RE.search(n) for n in names):
        return "€"
    return ""


def with_currency(cfg: dict[str, Any], currency: str) -> dict[str, Any]:
    """Ersetzt die angenommene Euro-Einheit ("currency") durch die Währung der Sitzung oder durch "money" ohne Zeichen."""
    if currency == "€" or not cfg:
        return cfg
    target = currency or "money"
    swap = lambda u: target if u == "currency" else u  # noqa: E731
    out = dict(cfg)
    if isinstance(cfg.get("units"), dict):
        out["units"] = {k: swap(v) for k, v in cfg["units"].items()}
    if isinstance(cfg.get("kpis"), list):
        out["kpis"] = [{**k, "unit": swap(k.get("unit"))} if isinstance(k, dict) else k for k in cfg["kpis"]]
    return out


def localize_message(msg: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    """Währung der Sitzung auf Hauptdiagramm und alle Ergebnisse einer Antwort anwenden."""
    currency = session_currency(meta)
    if currency == "€":
        return msg
    if isinstance(msg.get("chart"), dict):
        msg["chart"] = with_currency(msg["chart"], currency)
    for art in msg.get("artifacts") or []:
        if isinstance(art.get("chart"), dict):
            art["chart"] = with_currency(art["chart"], currency)
    return msg
