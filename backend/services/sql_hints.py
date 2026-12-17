"""Hinweise zu einem SQL-Ergebnis, bevor das Modell antwortet.

Spart Rückfragen (Filter ohne Treffer) und fängt typische Rechenfehler ab: vervielfachte Werte durch JOINs,
Durchschnitt über Prozentwerte, unvollständiger letzter Monat in Monatsauswertungen. Bei Tabellen ohne
Schlüssel zu anderen Tabellen schlägt es eine Zuordnung über Kategorien vor, statt die Frage aufzugeben.
"""
from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Any

import sqlglot
from sqlglot import exp

from services.storage import open_readonly

_GROUPING_RE = re.compile(r"kategorie|gruppe|branche|sparte|segment|typ$", re.I)
_YEAR_RE = re.compile(r"strftime\s*\([^)]*'%Y'\s*\)|\byear\s*\(|date_trunc\s*\(\s*'year'|date_part\s*\(\s*'year'"
                      r"|extract\s*\(\s*year", re.I)
_MONTH_NAMES = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
                "November", "Dezember"]
_MONTH_RE = re.compile(r"date_trunc\s*\(\s*'month'|strftime\s*\([^)]*%m|\bmonth\s*\(|date_part\s*\(\s*'month'|'%Y-%m'", re.I)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def query_hints(session_id: str, meta: dict[str, Any], sql: str, columns: list[str], rows: list[list[Any]]) -> list[str]:
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except sqlglot.errors.SqlglotError:
        return []
    tables = {t["name"]: {c["name"]: c for c in t["columns"]} for t in meta.get("profile", {}).get("tables", [])}
    hints: list[str] = []
    empty = not rows or (len(rows) == 1 and all(v in (None, 0) for v in rows[0]) and len(columns) <= 2)
    if empty:
        hints += _similar_values(session_id, tree, tables)
    hints += _fan_out(tree, tables, meta.get("profile", {}).get("relationships", []))
    hints += _average_of_percentages(tree)
    hints += _incomplete_month(sql, tree, tables)
    hints += _incomplete_year(sql, tree, tables, columns, rows)
    hints += _unlinked_table(tree, tables, meta.get("profile", {}).get("relationships", []))
    return hints


def _resolve(column: exp.Column, aliases: dict[str, str], tables: dict[str, dict]) -> str | None:
    """Tabelle einer Spalte: über den Alias oder, ohne Alias, über den eindeutigen Spaltennamen."""
    if column.table:
        return aliases.get(column.table)
    owners = [t for t in set(aliases.values()) if column.name in tables.get(t, {})]
    return owners[0] if len(owners) == 1 else None


def _scopes(tree: exp.Expression):
    for select in tree.find_all(exp.Select):
        own = [t for t in select.find_all(exp.Table) if t.find_ancestor(exp.Select) is select]
        aliases = {t.alias_or_name: t.name for t in own}
        yield select, aliases


def _similar_values(session_id: str, tree: exp.Expression, tables: dict[str, dict]) -> list[str]:
    hints = []
    for select, aliases in _scopes(tree):
        for cond in select.find_all(exp.EQ, exp.Like, exp.ILike):
            col, lit = cond.this, cond.expression
            if not (isinstance(col, exp.Column) and isinstance(lit, exp.Literal) and lit.is_string):
                continue
            table = _resolve(col, aliases, tables)
            if not table or col.name not in tables.get(table, {}):
                continue
            wanted = lit.this.strip("%")
            try:
                with open_readonly(session_id) as conn:
                    found = conn.execute(
                        f"SELECT v FROM (SELECT DISTINCT CAST({_quote(col.name)} AS VARCHAR) AS v FROM {_quote(table)} "
                        f"WHERE {_quote(col.name)} IS NOT NULL) ORDER BY jaro_winkler_similarity(lower(v), lower(?)) DESC, v LIMIT 5",
                        [wanted]).fetchall()
            except Exception:  # noqa: BLE001 - Hinweis ist optional
                continue
            if found:
                values = ", ".join("'" + str(v[0]) + "'" for v in found)
                hints.append(f"Kein Treffer für {col.name} = '{wanted}'. Ähnliche vorhandene Werte: {values}. "
                             "Prüfe Schreibweise und Groß-/Kleinschreibung.")
    return hints[:3]


def _fan_out(tree: exp.Expression, tables: dict[str, dict], relationships: list[dict]) -> list[str]:
    hints = []
    for select, aliases in _scopes(tree):
        present = set(aliases.values())
        parents = {r["to_table"]: r["from_table"] for r in relationships
                   if r.get("to_table") in present and r.get("from_table") in present}
        if not parents:
            continue
        for agg in select.find_all(exp.Sum, exp.Avg, exp.Count):
            if agg.find_ancestor(exp.Select) is not select:
                continue
            arg = agg.this
            if isinstance(arg, exp.Distinct) or not isinstance(arg, exp.Column):
                continue
            table = _resolve(arg, aliases, tables)
            if table in parents:
                hints.append(
                    f"{type(agg).__name__.upper()}({table}.{arg.name}) wird vervielfacht: {table} ist mit {parents[table]} "
                    f"verknüpft, das mehrere Zeilen je {table}-Zeile hat. Aggregiere {table} getrennt (Unterabfrage) "
                    "oder zähle mit DISTINCT.")
    return list(dict.fromkeys(hints))


def _average_of_percentages(tree: exp.Expression) -> list[str]:
    for agg in tree.find_all(exp.Avg):
        if isinstance(agg.this, exp.Column) and agg.this.name.endswith("_pct"):
            return [f"AVG({agg.this.name}) ist ein Durchschnitt über Prozentwerte, jede Zeile zählt gleich. Für eine "
                    "Gesamtquote Zähler und Nenner getrennt summieren und dann teilen."]
    return []


def _incomplete_month(sql: str, tree: exp.Expression, tables: dict[str, dict]) -> list[str]:
    if not _MONTH_RE.search(sql):
        return []
    used = {t.name for t in tree.find_all(exp.Table)}
    names = {c.name for c in tree.find_all(exp.Column)}
    for table in used:
        for name, col in tables.get(table, {}).items():
            if name not in names or not col.get("is_temporal") or not col.get("max"):
                continue
            try:
                last = date.fromisoformat(str(col["max"])[:10])
            except ValueError:
                continue
            month_end = calendar.monthrange(last.year, last.month)[1]
            if last.day < month_end - 2:
                return [f"Der letzte Monat {last:%m/%Y} ist unvollständig (Daten in {table}.{name} bis {last:%Y-%m-%d}). "
                        "Vergleiche ihn nicht direkt mit vollen Monaten oder sag das in der Antwort."]
    return []


def _years_in(sql: str, columns: list[str], rows: list[list[Any]]) -> set[int]:
    """Jahre, die eine Abfrage auswertet: Jahreszahlen als Literale im SQL und Jahresspalten im Ergebnis."""
    years = {int(y) for y in re.findall(r"(?<![\d-])((?:19|20)\d\d)(?![\d-])", sql)}
    for idx in range(len(columns)):
        values = [r[idx] for r in rows if idx < len(r) and r[idx] is not None]
        found = {int(str(v)[:4]) for v in values if re.fullmatch(r"(?:19|20)\d\d(?:-\d\d(?:-\d\d.*)?)?", str(v))}
        if values and len(found) and all(re.fullmatch(r"(?:19|20)\d\d(?:-\d\d(?:-\d\d.*)?)?", str(v)) for v in values):
            years |= found
    return years


def _incomplete_year(sql: str, tree: exp.Expression, tables: dict[str, dict], columns: list[str],
                     rows: list[list[Any]]) -> list[str]:
    """Jahresauswertung, obwohl die Daten im ausgewerteten letzten Jahr vor Jahresende enden. Das Datenende kommt
    aus allen Tabellen, weil Monatstabellen ihre Monate oft als Monatsersten speichern und das Ende dort nicht zu
    sehen ist. Spalten, die über das ausgewertete Jahr hinausreichen (z. B. Lieferdatum), zählen nicht."""
    if not _YEAR_RE.search(sql):
        return []
    used = {t.name for t in tree.find_all(exp.Table)}
    if not any(c.get("is_temporal") for t in used for c in tables.get(t, {}).values()):
        return []
    years = _years_in(sql, columns, rows)
    if not years:
        return []
    year = max(years)
    ends = []
    for table, cols in tables.items():
        for name, col in cols.items():
            if not col.get("is_temporal") or not col.get("max"):
                continue
            try:
                last = date.fromisoformat(str(col["max"])[:10])
            except ValueError:
                continue
            if last.year == year and last.day != 1:  # Monatserster sagt nichts darüber, wie weit der Monat reicht
                ends.append((last, table, name))
    if not ends:
        return []
    last, table, name = max(ends)
    if last.month == 12 and last.day >= 29:
        return []
    same = {1: f"1. bis {last.day}. Januar", 2: "Januar"}.get(last.month, f"Januar bis {_MONTH_NAMES[last.month - 2]}")
    return [f"Das Jahr {last.year} ist unvollständig: Die Daten enden am {last:%Y-%m-%d} ({table}.{name}). Vergleiche "
            f"{last.year} mit dem Vorjahr nur über dieselben Monate ({same}) und stelle diesen Vergleich an den Anfang "
            "der Antwort. Den Jahreswert nur mit diesem Hinweis nennen."]


def _unlinked_table(tree: exp.Expression, tables: dict[str, dict], relationships: list[dict]) -> list[str]:
    """Nur eine Tabelle ohne Schlüssel abgefragt: Gewicht über Kategoriespalten anderer Tabellen vorschlagen."""
    used = {t.name for t in tree.find_all(exp.Table)} & set(tables)
    linked = {r.get(k) for r in relationships for k in ("from_table", "to_table")}
    if len(used) != 1 or not relationships or used & linked:
        return []
    table = used.pop()
    candidates = [f"{t}.{c}" for t in tables if t != table and t in linked for c in tables[t] if _GROUPING_RE.search(c)]
    if not candidates:
        return []
    return [f"Tabelle {table} ist mit keiner anderen Tabelle über einen Schlüssel verknüpft. Fragt die Frage nach "
            f"Bedeutung, Gewicht oder Risiko, prüfe eine Zuordnung über Kategoriespalten ({', '.join(candidates[:4])}), "
            "rechne damit das Gewicht (z. B. Umsatzanteil) und kennzeichne es in der Antwort als Annahme."]
