"""Gruppenvergleiche mit vollständiger Statistik und einem Urteil in Alltagssprache.

Läuft im Sandbox-Worker. Liefert (Tabelle, Testergebnis). Das Testergebnis zeigt das Frontend als
Entscheidungskarte: Urteil, Größe des Unterschieds, Zufall als Erklärung, Bereich je Gruppe, Details.
"""
from __future__ import annotations

import math
from itertools import combinations

import numpy as np
import pandas as pd
from scipy import stats

ALPHA = 0.05


def _num(value: float, digits: int) -> str:
    text = f"{value:,.{digits}f}".translate(str.maketrans(",.", ".,"))
    return "0" if text.strip("-0,.") == "" else text


def _digits(values: list[float]) -> int:
    top = max((abs(v) for v in values if math.isfinite(v)), default=0)
    return 0 if top >= 1000 else 1 if top >= 1 else 3


def _label(column: str) -> str:
    for suffix in ("_eur", "_pct", "_usd", "_chf"):
        column = column.removesuffix(suffix)
    text = column.replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _chance(p: float) -> str:
    if p < 0.001:
        return "praktisch ausgeschlossen"
    if p < 0.01:
        return "sehr unwahrscheinlich"
    if p < ALPHA:
        return "unwahrscheinlich"
    if p < 0.2:
        return "möglich"
    return "gut möglich"


def _size(value: float, limits: tuple[float, float, float]) -> str:
    small, medium, large = limits
    return "sehr klein" if value < small else "klein" if value < medium else "mittel" if value < large else "groß"


def _headline(verdict: str, size: str) -> str:
    if verdict == "no":
        return "Kein belastbarer Unterschied"
    if verdict == "unclear":
        return "Unterschied nicht eindeutig belegt"
    return {"sehr klein": "Belegter, aber sehr kleiner Unterschied", "klein": "Belegter, kleiner Unterschied",
            "mittel": "Belegter, mittelgroßer Unterschied"}.get(size, "Belegter, großer Unterschied")


def _holm(pvalues: list[float]) -> list[float]:
    order = sorted(range(len(pvalues)), key=lambda i: pvalues[i])
    adjusted, running = [1.0] * len(pvalues), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(pvalues) - rank) * pvalues[i]))
        adjusted[i] = running
    return adjusted


def _pair_sentences(pairs: list[dict], fmt, unit: str) -> str:
    found = [p for p in pairs if p["p"] < ALPHA][:3]
    return " ".join(f"{p['a']} liegt {fmt(p['diff'])}{unit} über {p['b']} (95 %: {fmt(p['low'])} bis {fmt(p['high'])})."
                    for p in found)


def _oriented(a: str, b: str, diff: float, low: float, high: float, p: float) -> dict:
    """Paar so drehen, dass der Unterschied positiv ist (A liegt über B)."""
    if diff < 0:
        a, b, diff, low, high = b, a, -diff, -high, -low
    return {"a": a, "b": b, "diff": diff, "low": low, "high": high, "p": p}


def _groups(df: pd.DataFrame, value: str, group: str, max_groups: int):
    missing = [c for c in (value, group) if c not in df.columns]
    if missing:
        raise ValueError(f"Spalte nicht gefunden: {', '.join(missing)}. Vorhanden: {', '.join(map(str, df.columns))}")
    data = df[[group, value]].dropna(subset=[group])
    if data[group].nunique() > max_groups:
        raise ValueError(f"{data[group].nunique()} Gruppen sind zu viele für einen verständlichen Vergleich. "
                         f"Fasse sie zuerst auf höchstens {max_groups} Gruppen zusammen.")
    return data


def compare_groups(df: pd.DataFrame, value: str, group: str, unit: str = "", value_label: str | None = None,
                   group_label: str | None = None, max_groups: int = 12):
    """Vergleicht eine Kennzahl zwischen Gruppen (Welch-Test, robuster Rangtest, Effektstärke, Paarvergleiche).

    Gibt (result_df, result_test) zurück.
    """
    data = _groups(df, value, group, max_groups)
    numbers = pd.to_numeric(data[value], errors="coerce")
    data = data.assign(**{value: numbers})[np.isfinite(numbers)]
    dropped = len(df) - len(data)
    arrays = {str(name): part[value].to_numpy(float) for name, part in data.groupby(group, sort=False)}
    tiny = sorted(name for name, arr in arrays.items() if len(arr) < 2)
    arrays = {name: arr for name, arr in arrays.items() if len(arr) >= 2}
    if len(arrays) < 2:
        raise ValueError("Für einen Vergleich braucht es mindestens zwei Gruppen mit je zwei gültigen Werten.")

    rows = []
    for name, arr in arrays.items():
        mean, sd = float(arr.mean()), float(arr.std(ddof=1))
        half = float(stats.t.ppf(0.975, len(arr) - 1) * sd / math.sqrt(len(arr))) if sd > 0 else 0.0
        rows.append({"name": name, "n": len(arr), "value": mean, "low": mean - half, "high": mean + half,
                     "median": float(np.median(arr))})
    rows.sort(key=lambda r: r["value"], reverse=True)
    names = [r["name"] for r in rows]
    samples = [arrays[n] for n in names]
    pooled = np.concatenate(samples)
    total_ss = float(((pooled - pooled.mean()) ** 2).sum())
    between_ss = float(sum(len(s) * (s.mean() - pooled.mean()) ** 2 for s in samples))
    eta = between_ss / total_ss if total_ss > 0 else 0.0
    notes: list[str] = []

    if total_ss == 0:
        tests = [{"name": "Kein Test nötig", "statistic": None, "p": 1.0}]
        p_main = p_robust = 1.0
        pairs = []
        notes.append("Alle Werte sind gleich.")
    elif len(samples) == 2:
        welch = stats.ttest_ind(samples[0], samples[1], equal_var=False)
        ci = welch.confidence_interval(1 - ALPHA)
        p_main = float(welch.pvalue) if math.isfinite(welch.pvalue) else 0.0
        p_robust = float(stats.mannwhitneyu(samples[0], samples[1]).pvalue)
        tests = [{"name": "Welch-t-Test", "statistic": float(welch.statistic), "p": p_main},
                 {"name": "Mann-Whitney-U-Test (robust)", "statistic": None, "p": p_robust}]
        pairs = [_oriented(names[0], names[1], rows[0]["value"] - rows[1]["value"], float(ci.low), float(ci.high), p_main)]
    else:
        welch = stats.f_oneway(*samples, equal_var=False)
        p_main = float(welch.pvalue) if math.isfinite(welch.pvalue) else 0.0
        p_robust = float(stats.kruskal(*samples).pvalue)
        tests = [{"name": "Welch-ANOVA", "statistic": float(welch.statistic), "p": p_main},
                 {"name": "Kruskal-Wallis-Test (robust)", "statistic": None, "p": p_robust}]
        games_howell = stats.tukey_hsd(*samples, equal_var=False)
        ci = games_howell.confidence_interval(1 - ALPHA)
        pairs = [_oriented(names[i], names[j], float(games_howell.statistic[i, j]), float(ci.low[i, j]),
                           float(ci.high[i, j]), float(games_howell.pvalue[i, j]))
                 for i, j in combinations(range(len(samples)), 2)
                 if math.isfinite(ci.low[i, j]) and math.isfinite(ci.high[i, j])]
        notes.append("Paarvergleiche nach Games-Howell: berücksichtigen, dass viele Paare gleichzeitig verglichen werden.")

    pairs.sort(key=lambda p: p["diff"], reverse=True)
    verdict = ("yes" if p_main < ALPHA and p_robust < ALPHA else
               "no" if p_main >= ALPHA and p_robust >= ALPHA else "unclear")
    size = _size(eta, (0.01, 0.06, 0.14))
    digits = _digits([r["value"] for r in rows] + [p["high"] for p in pairs])
    fmt = lambda v: _num(v, digits)  # noqa: E731
    suffix = f" {unit}" if unit else ""
    vlabel, glabel = value_label or _label(value), group_label or _label(group)
    top, bottom = rows[0], rows[-1]
    plausible = max((max(abs(p["low"]), abs(p["high"])) for p in pairs), default=None)
    summary = (f"{vlabel} im Durchschnitt je {glabel}: {fmt(bottom['value'])}{suffix} ({bottom['name']}) "
               f"bis {fmt(top['value'])}{suffix} ({top['name']}). Die Einteilung nach {glabel} erklärt "
               f"{_num(100 * eta, 1)} % der Schwankung.")
    if verdict == "no":
        summary += " Die Abweichungen können gut Zufall sein."
        if plausible is not None:
            summary += (" Mit diesen Daten lässt sich aber nicht ausschließen, dass sich zwei Gruppen um bis zu "
                        f"{fmt(plausible)}{suffix} unterscheiden.")
    elif verdict == "unclear":
        summary += " Die beiden Testverfahren kommen zu unterschiedlichen Ergebnissen. Für eine Entscheidung reicht das nicht."
    else:
        summary += " " + _pair_sentences(pairs, fmt, suffix)

    if tiny:
        notes.append("Nicht verglichen, weil weniger als zwei Werte: " + ", ".join(tiny) + ".")
    few = [r["name"] for r in rows if r["n"] < 10]
    if few:
        notes.append("Weniger als zehn Werte, Ergebnis dort unsicher: " + ", ".join(few) + ".")
    if dropped:
        notes.append(f"{dropped} Zeilen ohne gültigen Wert wurden nicht berücksichtigt.")

    table = pd.DataFrame([{group: r["name"], "durchschnitt": round(r["value"], 4), "von_95": round(r["low"], 4),
                           "bis_95": round(r["high"], 4), "median": round(r["median"], 4), "anzahl": r["n"]}
                          for r in rows])
    test = {"kind": "groups", "value_label": vlabel, "group_label": glabel, "unit": unit, "diff_unit": unit,
            "verdict": verdict, "headline": _headline(verdict, size), "summary": summary.strip(),
            "chance": _chance(p_main),
            "effect": {"name": "η² (erklärter Anteil der Schwankung)", "value": eta, "label": size,
                       "share_pct": round(100 * eta, 1)},
            "tests": tests, "groups": rows, "pairs": pairs[:10], "max_plausible_diff": plausible,
            "n": int(sum(r["n"] for r in rows)), "digits": digits, "notes": notes}
    return table, test


def _wilson(hits: int, n: int, z: float) -> tuple[float, float]:
    share = hits / n
    centre = (share + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(share * (1 - share) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def compare_shares(df: pd.DataFrame, outcome: str, group: str, label: str | None = None,
                   group_label: str | None = None, max_groups: int = 12):
    """Vergleicht einen Anteil (Ja/Nein-Spalte) zwischen Gruppen (Chi-Quadrat oder Fisher, Cramérs V, Paarvergleiche).

    Gibt (result_df, result_test) zurück. Beispiel: df['spaet'] = df['liefertage'] > 5
    """
    data = _groups(df, outcome, group, max_groups).dropna(subset=[outcome])
    flags = data[outcome]
    if flags.dtype != bool:
        if not set(pd.unique(flags)) <= {0, 1, 0.0, 1.0, True, False}:
            raise ValueError(f"'{outcome}' muss eine Ja/Nein-Spalte sein, z. B. df['spaet'] = df['liefertage'] > 5.")
        flags = flags.astype(int).astype(bool)
    data = data.assign(**{outcome: flags})
    counts = data.groupby(group, sort=False)[outcome].agg(["sum", "count"])
    if len(counts) < 2:
        raise ValueError("Für einen Vergleich braucht es mindestens zwei Gruppen.")
    rows = []
    for name, (hits, n) in counts.iterrows():
        low, high = _wilson(int(hits), int(n), float(stats.norm.ppf(1 - ALPHA / 2)))
        rows.append({"name": str(name), "n": int(n), "hits": int(hits), "value": 100 * hits / n,
                     "low": 100 * low, "high": 100 * high})
    rows.sort(key=lambda r: r["value"], reverse=True)
    table = np.array([[r["hits"], r["n"] - r["hits"]] for r in rows])
    total, notes = int(table.sum()), []
    if table[:, 0].sum() in (0, total):
        chi2, p, expected = 0.0, 1.0, None
        tests = [{"name": "Kein Test nötig", "statistic": None, "p": 1.0}]
        notes.append("Alle Einträge haben denselben Wert.")
    else:
        chi2, p, _, expected = stats.chi2_contingency(table, correction=False)
        chi2, p = float(chi2), float(p)
        tests = [{"name": "Chi-Quadrat-Test", "statistic": chi2, "p": p}]
        if expected.min() < 5:
            if len(rows) == 2:
                p = float(stats.fisher_exact(table).pvalue)
                tests = [{"name": "Exakter Fisher-Test", "statistic": None, "p": p}]
            else:
                notes.append("Einige Gruppen sind klein. Der Chi-Quadrat-Test ist dort nur eine Näherung.")
    cramer = math.sqrt(chi2 / total) if total else 0.0

    pairs_raw = list(combinations(rows, 2))
    z = float(stats.norm.ppf(1 - ALPHA / (2 * max(1, len(pairs_raw)))))
    raw_p = [float(stats.fisher_exact([[a["hits"], a["n"] - a["hits"]], [b["hits"], b["n"] - b["hits"]]]).pvalue)
             for a, b in pairs_raw]
    pairs = []
    for (a, b), adj in zip(pairs_raw, _holm(raw_p)):
        (la, ha), (lb, hb) = _wilson(a["hits"], a["n"], z), _wilson(b["hits"], b["n"], z)
        pa, pb = a["hits"] / a["n"], b["hits"] / b["n"]
        low = pa - pb - math.sqrt((pa - la) ** 2 + (hb - pb) ** 2)
        high = pa - pb + math.sqrt((ha - pa) ** 2 + (pb - lb) ** 2)
        pairs.append(_oriented(a["name"], b["name"], 100 * (pa - pb), 100 * low, 100 * high, adj))
    pairs.sort(key=lambda p: p["diff"], reverse=True)
    if len(rows) > 2:
        notes.append("Paarvergleiche: exakter Fisher-Test mit Holm-Korrektur, Bereiche mit Bonferroni-Korrektur.")

    verdict = "yes" if p < ALPHA else "no"
    size = _size(cramer, (0.1, 0.3, 0.5))
    fmt = lambda v: _num(v, 1)  # noqa: E731
    vlabel, glabel = label or _label(outcome), group_label or _label(group)
    top, bottom = rows[0], rows[-1]
    plausible = max((max(abs(q["low"]), abs(q["high"])) for q in pairs), default=None)
    summary = (f"Der Anteil „{vlabel}“ liegt je {glabel} zwischen {fmt(bottom['value'])} % ({bottom['name']}, "
               f"{bottom['hits']} von {bottom['n']}) und {fmt(top['value'])} % ({top['name']}, {top['hits']} von {top['n']}).")
    if verdict == "no":
        summary += " Die Abweichungen können gut Zufall sein."
        if plausible is not None:
            summary += (" Mit diesen Daten lässt sich aber nicht ausschließen, dass sich zwei Gruppen um bis zu "
                        f"{fmt(plausible)} Prozentpunkte unterscheiden.")
    else:
        summary += " " + (_pair_sentences(pairs, fmt, " Prozentpunkte")
                          or "Welche Gruppen sich unterscheiden, lässt sich nach Korrektur für viele Paare nicht festmachen.")
    few = [r["name"] for r in rows if r["n"] < 20]
    if few:
        notes.append("Weniger als 20 Einträge, Anteil dort unsicher: " + ", ".join(few) + ".")

    result = pd.DataFrame([{group: r["name"], "anteil_pct": round(r["value"], 2), "von_95_pct": round(r["low"], 2),
                            "bis_95_pct": round(r["high"], 2), "treffer": r["hits"], "anzahl": r["n"]} for r in rows])
    test = {"kind": "shares", "value_label": vlabel, "group_label": glabel, "unit": "%", "diff_unit": "Prozentpunkte",
            "verdict": verdict, "headline": _headline(verdict, size), "summary": summary.strip(),
            "chance": _chance(p),
            "effect": {"name": "Cramérs V (Stärke des Zusammenhangs)", "value": cramer, "label": size},
            "tests": tests, "groups": rows, "pairs": pairs[:10], "max_plausible_diff": plausible,
            "n": total, "digits": 1, "notes": notes}
    return result, test


_UNIT_SUFFIX = {"€": "_eur", "eur": "_eur", "euro": "_eur", "usd": "_usd", "$": "_usd", "chf": "_chf"}


def decompose_change(df: pd.DataFrame, period: str, segment: str, value: str, unit: str = "",
                     before=None, after=None, top: int = 8) -> tuple[pd.DataFrame, dict]:
    """Zerlegt die Veränderung einer Summe zwischen zwei Zeiträumen in Beiträge je Segment.

    Die Beiträge ergeben zusammen exakt die Gesamtveränderung. Nur für addierbare Kennzahlen
    (Umsatz, Menge, Anzahl), nicht für Durchschnitte oder Quoten.
    """
    for col in (period, segment, value):
        if col not in df.columns:
            raise ValueError(f"Spalte '{col}' fehlt im Ergebnis. Vorhanden: {', '.join(map(str, df.columns))}")
    data = df[[period, segment, value]].copy()
    data[value] = pd.to_numeric(data[value], errors="coerce")
    data = data.dropna(subset=[period, value])
    data[segment] = data[segment].fillna("(leer)").astype(str)
    raw = data[period]
    monthly = False
    if pd.api.types.is_datetime64_any_dtype(raw) or raw.map(lambda v: hasattr(v, "year") and hasattr(v, "month")).all():
        stamps = pd.to_datetime(raw)
        monthly = bool((stamps.dt.day == 1).all())
        data["_p"] = stamps.dt.strftime("%Y-%m" if monthly else "%Y-%m-%d")
    else:
        data["_p"] = raw.astype(str)
    periods = sorted(data["_p"].unique().tolist())
    if before is not None or after is not None:
        def norm(v):
            return str(v)[:7] if monthly else str(v)[:10] if hasattr(v, "year") else str(v)
        periods = [norm(before) if before is not None else periods[0], norm(after) if after is not None else periods[-1]]
        data = data[data["_p"].isin(periods)]
    if len(periods) != 2 or periods[0] == periods[1]:
        raise ValueError("Für die Zerlegung braucht es genau zwei Zeiträume. Gefunden: "
                         + ", ".join(periods[:6]) + ". Filtere im SQL oder setze before/after.")
    sums = data.pivot_table(index=segment, columns="_p", values=value, aggfunc="sum", fill_value=0.0)
    sums = sums.reindex(columns=periods, fill_value=0.0)
    old, new = sums[periods[0]].astype(float), sums[periods[1]].astype(float)
    change = new - old
    order = sorted(change.index, key=lambda k: (-abs(change[k]), -change[k], k))
    rows = [(k, old[k], new[k], change[k]) for k in order[:top]]
    rest = order[top:]
    if rest:
        rows.append((f"Übrige ({len(rest)})", old[rest].sum(), new[rest].sum(), change[rest].sum()))
    total_old, total_new = float(old.sum()), float(new.sum())
    total = total_new - total_old
    sfx = _UNIT_SUFFIX.get(unit.strip().lower(), "")
    result = pd.DataFrame(rows, columns=[segment, "vorher" + sfx, "nachher" + sfx, "veraenderung" + sfx])
    for col in result.columns[1:]:
        result[col] = result[col].astype(float).round(2)
    result["anteil_an_veraenderung_pct"] = (
        (result["veraenderung" + sfx] / total * 100).round(1) if abs(total) > 1e-12 else None)
    metrics = {"von": periods[0], "bis": periods[1], "vorher" + sfx: round(total_old, 2),
               "nachher" + sfx: round(total_new, 2), "veraenderung" + sfx: round(total, 2)}
    if abs(total_old) > 1e-12:
        metrics["veraenderung_pct"] = round(total / total_old * 100, 2)
    return result, metrics


_MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
           "November", "Dezember"]


def compare_periods(df: pd.DataFrame, date: str, values: list[str] | str, unit: str = "",
                    end=None) -> tuple[pd.DataFrame, dict]:
    """Vergleicht das letzte Jahr mit dem Vorjahr über dieselben Monate.

    Endet das letzte Jahr vor dem 29. Dezember, zählen in beiden Jahren nur die vollständigen Monate davor
    (Daten bis 3. Dezember: Januar bis November). `end` ist das Datenende aus den Tabellen der Sitzung, auch
    als Liste; Monatstabellen speichern Monate als Monatsersten und zeigen ihr Ende selbst nicht.
    """
    values = [values] if isinstance(values, str) else list(values)
    for col in [date, *values]:
        if col not in df.columns:
            raise ValueError(f"Spalte '{col}' fehlt im Ergebnis. Vorhanden: {', '.join(map(str, df.columns))}")
    stamps = pd.to_datetime(df[date], errors="coerce")
    data = df.assign(_d=stamps).dropna(subset=["_d"])
    year = int(data["_d"].dt.year.max())
    if not (data["_d"].dt.year == year - 1).any():
        raise ValueError(f"Für den Vergleich fehlen Daten aus {year - 1}.")
    monthly = bool((data["_d"].dt.day == 1).all())
    ends = [pd.Timestamp(e) for e in ([] if end is None else [end] if isinstance(end, str) else end)]
    own = data.loc[data["_d"].dt.year == year, "_d"].max()
    candidates = [e for e in ends + ([] if monthly else [own]) if e.year == year and e.day != 1]
    if candidates:
        last = max(candidates)
        months = 12 if last.month == 12 and last.day >= 29 else last.month - 1
    else:  # Monatswerte ohne bekanntes Ende: vorhandene Monate gelten als vollständig
        last, months = own, own.month
    if months == 0:
        if monthly:
            raise ValueError(f"Die Daten aus {year} reichen nur bis {last:%Y-%m-%d}: kein vollständiger Monat.")
        keep = (data["_d"].dt.month == 1) & (data["_d"].dt.day <= last.day)
        period = f"1. bis {last.day}. Januar"
    else:
        keep = data["_d"].dt.month <= months
        period = "ganzes Jahr" if months == 12 else "Januar" if months == 1 else f"Januar bis {_MONTHS[months - 1]}"
    data = data[keep & data["_d"].dt.year.isin([year - 1, year])]
    sfx = _UNIT_SUFFIX.get(unit.strip().lower(), "")
    rows = []
    for col in values:
        sums = pd.to_numeric(data[col], errors="coerce").groupby(data["_d"].dt.year).sum()
        old, new = float(sums.get(year - 1, 0.0)), float(sums.get(year, 0.0))
        rows.append({"kennzahl": _label(col), "zeitraum": period, f"jahr_{year - 1}{sfx}": round(old, 2),
                     f"jahr_{year}{sfx}": round(new, 2), "veraenderung" + sfx: round(new - old, 2),
                     "veraenderung_pct": round((new - old) / old * 100, 2) if abs(old) > 1e-12 else None})
    note = (f"Verglichen werden {period} {year - 1} und {year}"
            + ("" if months == 12 else f", weil die Daten aus {year} am {last:%Y-%m-%d} enden") + ". "
            "Im Vorjahresvergleich nur diese Werte nennen, keine Jahreswerte aus anderen Abfragen.")
    return pd.DataFrame(rows), {"zeitraum": period, "vorjahr": year - 1, "jahr": year,
                                "daten_ende": f"{last:%Y-%m-%d}", "hinweis": note}
