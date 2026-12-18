"""Reproducible result facts shared by chat, comparisons and exported reports."""
from __future__ import annotations

import math
import re
from statistics import median, mean
from typing import Any

from services import chart


def fmt(value: float, digits: int = 6) -> str:
    if isinstance(value, int):
        return f"{value:,}".replace(",", ".")
    if 0 < abs(value) < 10 ** -digits:
        return f"{value:.3g}".replace(".", ",")
    return f"{value:,.{digits}f}".rstrip("0").rstrip(".").translate(str.maketrans(",.", ".,"))


def finite(value: Any) -> bool:
    return type(value) in (float, int) and math.isfinite(value)


def describe(art: dict) -> dict:
    """Summarise only the result set. Do not treat groups as source observations."""
    table, cfg = art["table"], art["chart"]
    rows, cols = table["rows"], table["columns"]
    notes, cards, facts = [], [], {}
    result = {"notes": notes, "cards": cards, "facts": facts}
    if art.get("truncated"):
        notes.append("Das Ergebnis ist gekürzt. Für Aussagen über alle Zeilen ist eine zusammenfassende Abfrage nötig.")
        return result
    if not rows:
        if not art.get("metrics"):
            notes.append("Keine passenden Zeilen. Daraus lässt sich kein Wert von null ableiten.")
        return result
    if cfg.get("missing_months"):
        gaps = cfg["missing_months"]
        notes.append("Im Zeitraum fehlt ein Monat." if gaps == 1 else f"Im Zeitraum fehlen {gaps} Monate.")
    x = cfg.get("x_key")
    xi = cols.index(x) if x in cols else None
    if cfg.get("total_label") and xi is not None:
        rows = [r for r in rows if str(r[xi]) != cfg["total_label"]]
        notes.append("Der Gesamtwert steht separat in der Tabelle. Das Diagramm vergleicht die einzelnen Gruppen.")
    for i, key in enumerate(cols):
        if i == xi or chart.is_identifier(key):
            continue
        pairs = [(r[i], r[xi] if xi is not None else None) for r in rows if finite(r[i])]
        if not pairs or len(pairs) + sum(r[i] is None for r in rows) != len(rows):
            continue
        low = min(pairs, key=lambda p: p[0])
        high = max(pairs, key=lambda p: p[0])
        unit = chart.explicit_unit(key)
        facts[key] = {"n": len(pairs), "missing": len(rows) - len(pairs),
                      "min": low, "max": high, "unit": unit, "median": median(v for v, _ in pairs)}
        if len(facts) == 6:
            break

    if len(rows) == 1 and not facts and not art.get("metrics"):
        if all(v is None for v in rows[0]):
            notes.append("Kein Messwert verfügbar. Ein leerer Wert ist keine Null.")
    if len(rows) < 2 or cfg.get("type") not in {"bar", "line", "area", "combo"}:
        return result
    keys = cfg.get("y_keys", [])
    if not keys or keys[0] not in facts or xi is None or len(keys) > 1:
        return result
    key = keys[0]
    f = facts[key]
    if f["missing"]:
        notes.append(f'{f["missing"]} von {len(rows)} Ergebniszeilen ohne Wert für {key.removesuffix("_pct").replace("_", " ")}.')
    if f["n"] < 2 or len(set(str(row[xi]) for row in rows)) != len(rows):
        return result
    suffix = " " + f["unit"] if f["unit"] else ""
    def card(title, v, label):
        cards.append({"label": title, "value": fmt(v, 2) + suffix, "context": str(label)})

    points = cfg["data"]
    if cfg.get("chronological"):
        a, b = points[0], points[-1]
        if not finite(a.get(key)) or not finite(b.get(key)):
            return result
        first, last = a[key], b[key]
        diff = last - first
        card("Beginn", first, a[x])
        card("Zuletzt", last, b[x])
        f.update(start=[first, a[x]], end=[last, b[x]], delta=diff)
        delta_unit = " Prozentpunkte" if f["unit"] == "%" else suffix
        context = "Ende gegenüber Beginn"
        if first > 0 and f["unit"] != "%":
            pct = diff / first * 100
            if math.isfinite(pct):
                f["delta_pct"] = pct
                context = f"{pct:+.1f} %".replace(".", ",") if pct else "Unverändert"
        cards.append({"label": "Veränderung", "value": ("+" if diff > 0 else "") + fmt(diff, 2) + delta_unit,
                      "context": context})
    elif f["max"][0] != f["min"][0]:
        for label, item in (("Höchster Wert", "max"), ("Niedrigster Wert", "min")):
            v, group = f[item]
            ties = sum(r[cols.index(key)] == v for r in rows)
            card(label, v, str(group) if ties == 1 else f"{group} und {ties - 1} weitere")
        gap = f["max"][0] - f["min"][0]
        if math.isfinite(gap):
            f["gap"] = gap
            cards.append({"label": "Abstand", "value": fmt(gap, 2) + (" Prozentpunkte" if suffix == " %" else suffix),
                          "context": "Höchster minus niedrigster Wert"})
    return result


def forecast(rows: list, months: int) -> tuple[list, dict]:
    """Expanding-window test on the last three months, always predicting only unseen values."""
    if months not in (1, 2, 3) or len(rows) < 12:
        raise ValueError("Für einen Ausblick über ein bis drei Monate sind mindestens zwölf vollständige Monatswerte nötig.")
    history = []
    for row in rows:
        if len(row) != 2 or chart.month_index(str(row[0])) is None or not finite(row[1]):
            raise ValueError("Für den Ausblick brauche ich je Monat einen gültigen Wert und ein Datum im Format JJJJ-MM.")
        history.append((chart.month_index(str(row[0])), float(row[1])))
    history.sort()
    if any(b[0] - a[0] != 1 for a, b in zip(history, history[1:])):
        raise ValueError("Die Zeitreihe enthält Lücken oder doppelte Monate. Vor einer Prognose bitte die Monatswerte prüfen.")
    ys = [v for _, v in history]

    def trend(series, step):
        center = (len(series) - 1) / 2
        slope = sum((i - center) * v for i, v in enumerate(series)) / sum((i - center)**2 for i in range(len(series)))
        return mean(series) + slope * (center + step)

    reference = mean(abs(ys[i] - ys[i-1]) for i in range(len(ys) - 3, len(ys)))
    error = mean(abs(ys[i] - trend(ys[:i], 1)) for i in range(len(ys) - 3, len(ys)))
    use_trend = error < reference
    future = [trend(ys, i) if use_trend else ys[-1] for i in range(1, months + 1)]
    if not all(map(math.isfinite, [reference, error, *future])) or (min(ys) >= 0 and min(future) < 0):
        raise ValueError("Der Verlauf erlaubt keine plausible Fortschreibung. Bitte prüfe Ausreißer und den Zeitraum.")
    def month(n):
        return f"{n // 12:04d}-{n % 12 + 1:02d}"
    out = [[month(n), v, None] for n, v in history]
    out.extend([month(history[-1][0] + i), None, v] for i, v in enumerate(future, 1))
    return out, {"method": "Linearer Trend" if use_trend else "Letzter Monatswert",
                 "trend_mae": error, "baseline_mae": reference, "history": len(ys), "months": months}


MONTHS = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()


def month(value: str) -> str:
    return f"{MONTHS[int(value[5:7]) - 1]} {value[:4]}"


def forecast_summary(metrics: dict, unit: str, future: list) -> dict:
    suffix = " " + unit if unit else ""
    def err(name):
        return fmt(metrics[name], 2) + suffix
    return {"facts": metrics, "cards": [
        {"label": month(date), "value": fmt(value, 2) + suffix, "context": "Prognose"} for date, _, value in future],
        "notes": [f"{metrics['method']} auf Basis von {metrics['history']} Monaten. Im Rücktest der letzten drei Monate "
                  f"betrug der mittlere absolute Fehler für den Trend {err('trend_mae')}, für den Vormonatswert "
                  f"{err('baseline_mae')}. Jeweils ein Monat Vorlauf, ohne Saison- und Sondereffekte."]}


def add_forecast(art: dict, months: int) -> None:
    if art.get("truncated"):
        raise ValueError("Für die Prognose ist die vollständige Zeitreihe nötig.")
    table = art["table"]
    rows, metrics = forecast(table["rows"], months)
    metric = table["columns"][1]
    future = "prognose_" + metric
    cols = ["monat", metric, future]
    art.update(kind="forecast", table={"columns": cols, "rows": rows}, total_rows=len(rows),
               metrics=metrics, chart=chart.detect(cols, rows, preferred_type="line"),
               insights=forecast_summary(metrics, chart.explicit_unit(metric), rows[-months:]))
    cfg = art["chart"]
    cfg["available_types"] = ["line", "bar"]


# Compare printed quantities against the returned numbers at the precision actually shown.
_QUANTITY = re.compile(
    r"(?<![\w,])([+−-]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?)(?:\s*(Tsd\.|Mio\.|Mrd\.))?\s*"
    r"(%|€|USD\b|CHF\b|GBP\b|EUR\b|Euro\b|Prozentpunkte?\b|Prozent\b"
    r"|Stück\b|Tagen?\b|Kunden\b|Bestellungen\b|Aufträgen?\b|Retouren\b)", re.I
)
_COUNT_UNIT = re.compile(r"^(stück|tage?n?|kunden|bestellungen|aufträgen?|retouren)$", re.I)


def _numbers(node: Any) -> list[float]:
    """Alle Zahlen eines Testergebnisses (Gruppenwerte, Bereiche, Effektstärke) als Beleg."""
    if isinstance(node, dict):
        found = [n for v in node.values() for n in _numbers(v)]
        if finite(node.get("value")) and node.get("name", "").startswith("η²"):
            found.append(100 * node["value"])
        return found
    if isinstance(node, list):
        return [n for v in node for n in _numbers(v)]
    return [node] if finite(node) and not isinstance(node, bool) else []


# Grenzwerte im SQL (u < 5000, BETWEEN 5000 AND 10000) darf der Text in jeder Einheit nennen.
_THRESHOLD = re.compile(r"(?:[<>]=?|<>|!=|=|\bBETWEEN|\bAND)\s*(-?\d+(?:\.\d+)?)(?![\w.])", re.I)


_ROUND_THRESHOLD_WORD = re.compile(r"(?:über|mehr als|ab|unter|weniger als|oberhalb von|unterhalb von|mindestens|"
                                  r"höchstens|bis zu|größer als|kleiner als)\s*$", re.I)


def _is_round(amount: float) -> bool:
    """Runde Schwelle wie 100.000, 5.000 oder 20: höchstens zwei geltende Ziffern."""
    if amount <= 0 or amount != int(amount):
        return False
    return len(str(int(amount)).rstrip("0")) <= 2


def _quantity(match: re.Match) -> tuple[str, float, float, str]:
    """Zahl, Betrag, Faktor (Tsd./Mio./Mrd.) und vereinheitlichte Einheit eines _QUANTITY-Treffers."""
    text, scale, unit = match.groups()
    amount = float(text.replace("−", "-").replace(".", "").replace(",", "."))
    factor = {"tsd.": 1000, "mio.": 1e6, "mrd.": 1e9}.get((scale or "").lower(), 1)
    unit = ("#" if _COUNT_UNIT.match(unit) else "%" if unit.lower().startswith("prozent")
            else "€" if unit.upper() in ("EUR", "EURO") else unit.upper())
    return text, amount, factor, unit


def unsupported(answer: str, artifacts: list[dict], known_counts: list[float] | None = None) -> list[str]:
    """Screen explicit percentages and currency amounts. This is not a semantic proof."""
    values = []
    for art in artifacts:
        cols = art["table"]["columns"]
        own = []
        for row in art["table"]["rows"]:
            for name, value in zip(cols, row):
                if finite(value) and not chart.is_identifier(name):
                    own.append((value, chart.explicit_unit(name)))
                elif isinstance(value, str) and len(value) <= 200:
                    # Mengen in Textzellen ("14 Tage 2% Skonto") darf die Antwort zitieren.
                    for m in _QUANTITY.finditer(value):
                        _, amount, factor, unit = _quantity(m)
                        values.append((amount * factor, unit))
        values.extend(own)
        # Spaltensummen ("insgesamt 819.346 €") sind belegt, wenn die Spalte vollständig im Ergebnis steht.
        if not art.get("truncated"):
            for ci, name in enumerate(cols):
                nums = [r[ci] for r in art["table"]["rows"] if ci < len(r) and finite(r[ci])]
                if len(nums) >= 2 and not chart.is_identifier(name) and not name.endswith("_pct"):
                    total = sum(nums)
                    values.append((total, chart.explicit_unit(name)))
                    # Anteil einer Zeile an der Spaltensumme ("23,6 % des Umsatzes").
                    if total:
                        values += [(n / total * 100, "%~") for n in nums]
                        if len(nums) <= 30:  # "zusammen 32,9 %" für zwei Zeilen
                            values += [((a + b) / total * 100, "%~") for i, a in enumerate(nums) for b in nums[i + 1:]]
                    # "Die drei größten tragen 359.897,90 €": Summen der k größten Werte.
                    largest = sorted(nums, reverse=True)
                    values += [(sum(largest[:k]), chart.explicit_unit(name)) for k in range(3, min(len(largest), 60))]
                    if len(nums) <= 60:  # "Abstand zum Zweiten" in einer Rangliste
                        unit = chart.explicit_unit(name)
                        values += [(a - b, unit) for i, a in enumerate(nums) for b in nums[i + 1:]]
        if len(own) <= 30:
            # Kopfrechnen mit zwei Werten desselben Ergebnisses nachprüfen: Abstand, Summe, Verhältnis.
            for i, (a, ua) in enumerate(own):
                for b, ub in own[i + 1:]:
                    if ua == ub:
                        values += [(a - b, ua), (a + b, ua)]
                    for x, y in ((a, b), (b, a)):
                        if y:
                            values += [(x / y * 100, "%~"), (x / y * 100 - 100, "%~")]
        for key, f in art.get("insights", {}).get("facts", {}).items():
            if isinstance(f, dict):
                for name in ("median", "gap", "delta", "delta_pct"):
                    if finite(f.get(name)):
                        values.append((f[name], "%" if name == "delta_pct" else f.get("unit")))
        for value in (art.get("metrics") or {}).values():
            if finite(value):
                values.append((value, ""))
        values.extend((v, "") for v in _numbers(art.get("stat_test")))
        # Zahlen aus dem SQL (z. B. INTERVAL 30 DAY, liefertage > 5) belegen nur Zeiträume und Anzahlen.
        values.extend((float(n), "#sql") for n in re.findall(r"(?<![\w.])\d+(?![\w.])", art.get("sql") or ""))
        values.extend((float(n), "") for n in _THRESHOLD.findall(art.get("sql") or ""))
    # Zeilenzahlen der Tabellen ("79 von 80 Kunden") stehen im Profil, nicht in jedem Ergebnis.
    values.extend((float(n), "#sql") for n in known_counts or [])
    issues = []
    plain = answer.replace("**", "")
    for match in _QUANTITY.finditer(plain):
        text, amount, factor, unit = _quantity(match)
        if _ROUND_THRESHOLD_WORD.search(plain[max(0, match.start() - 25):match.start()]) and _is_round(amount):
            continue  # "Aufträge über 100.000 €" beschreibt eine Schwelle, kein Rechenergebnis
        eps = 0.500001 * 10 ** -len(text.partition(",")[2])
        if "," not in text and not match.group(2) and amount >= 10000:
            # "203.000 €" ist meist auf Tausender gerundet: die Nullen am Ende geben die Genauigkeit an.
            zeros = len(text.replace(".", "")) - len(text.replace(".", "").rstrip("0"))
            if zeros >= 3:
                eps = 0.500001 * 10 ** min(zeros, 3)
        # Rückgänge werden im Text als Betrag genannt ("sank um 500 €"), im Ergebnis stehen sie negativ.
        decimals = len(text.partition(",")[2])
        if not any((not u or u == unit or (u == "#sql" and unit == "#") or (u == "%~" and unit == "%" and decimals))
                   and abs(abs(n) / factor - abs(amount)) <= eps for n, u in values):
            issues.append(match[0].strip())
    return list(dict.fromkeys(issues))[:5]
