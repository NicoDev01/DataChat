"""
Verlustfreier Daten-Import (CSV, TSV, Excel, Parquet, JSON, SQLite, SQL-Dump) in DuckDB,
automatische Typbereinigung, DuckDB-Profiling, JOIN-Erkennung & Demo-Datensatz.
"""
from __future__ import annotations

import csv
import io
import ipaddress
import json
import os
import random
import re
import socket
import sqlite3
import tempfile
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import duckdb
import httpx
import pandas as pd

import config
from services.guided import DEMO_RULE
from services.storage import (
    create_session,
    delete_session,
    load_meta,
    open_readonly,
    open_readwrite,
    save_meta,
    session_lock,
)

ALLOWED_EXTENSIONS = {
    ".csv",
    ".tsv",
    ".txt",
    ".xlsx",
    ".xlsm",
    ".xls",
    ".ods",
    ".parquet",
    ".json",
    ".jsonl",
    ".ndjson",
    ".xml",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".duckdb",
    ".sql",
    ".zip",
}

_CURRENCY_RE = re.compile(r"(?:EUR|USD|CHF|GBP|INR|[€$£¥₹])", re.IGNORECASE)
_CURRENCY_CODES = {"€": "EUR", "$": "DOLLAR", "£": "GBP", "¥": "YEN_YUAN", "₹": "INR"}
_DE_NUMBER_RE = re.compile(r"^[+-]?\d{1,3}(?:\.\d{3})+(?:,\d+)?$|^[+-]?\d+,\d+$")
_EN_NUMBER_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$|^[+-]?\d+(?:\.\d+)?$")
_DATE_FORMATS = [
    (re.compile(r"^\d{4}-\d{2}$"), "%Y-%m", False),
    (re.compile(r"^\d{4}-\d{2}-\d{2}$"), "%Y-%m-%d", False),
    (re.compile(r"^\d{2}\.\d{2}\.\d{4}$"), "%d.%m.%Y", False),
    (re.compile(r"^\d{4}/\d{2}/\d{2}$"), "%Y/%m/%d", False),
    (re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?"), None, True),
    (re.compile(r"^\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2}(?::\d{2})?$"), "%d.%m.%Y %H:%M:%S", True),
]
_DATE_COL_HINT_RE = re.compile(
    r"(datum|date|zeit|time|created|updated|ordered|shipped|liefer|bestell|jahr|monat|start|end|geb)",
    re.IGNORECASE,
)


def sanitize_identifier(name: str, fallback: str = "col") -> str:
    """Normalisiert Tabellen- und Spaltennamen auf sauberes snake_case."""
    s = str(name or "").strip()
    # Deutsche Umlaute lesbar erhalten
    s = (
        s.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("Ä", "ae")
        .replace("Ö", "oe")
        .replace("Ü", "ue")
        .replace("ß", "ss")
    )
    clean = re.sub(r"[^\w]+", "_", s.lower())
    clean = re.sub(r"_+", "_", clean).strip("_")
    if not clean:
        clean = fallback
    if clean[0].isdigit():
        clean = f"t_{clean}"
    return clean[:64]


def _unique_name(base: str, existing: set[str], suffix: str = "") -> str:
    candidate = base + suffix
    idx = 2
    while candidate in existing:
        candidate = f"{base}_{idx}{suffix}"
        idx += 1
    existing.add(candidate)
    return candidate


def _parse_formatted_number(raw: str) -> float | None:
    s = _CURRENCY_RE.sub("", raw).replace("\u00a0", "").replace(" ", "").strip()
    if not s or s in ("-", "--", "–", "n/a", "N/A", "null", "NULL", "None"):
        return None
    if re.search(r"USD|GBP|[$£]", raw, re.I) and _EN_NUMBER_RE.fullmatch(s):
        return float(s.replace(",", ""))
    if _DE_NUMBER_RE.match(s):
        # Deutsches Format: 1.234,56 -> 1234.56
        s_norm = s.replace(".", "").replace(",", ".")
        try:
            return float(s_norm)
        except ValueError:
            return None
    if _EN_NUMBER_RE.match(s):
        # Englisches Format: 1,234.56 -> 1234.56
        s_norm = s.replace(",", "")
        try:
            return float(s_norm)
        except ValueError:
            return None
    return None


def _try_convert_series_numeric(series: pd.Series) -> pd.Series | None:
    """Typisiere nur vollständig lesbare Spalten. Insbesondere Codes nicht runden."""
    non_empty = series.dropna().astype(str).str.strip()
    non_empty = non_empty[non_empty != ""]
    if len(non_empty) == 0:
        return None

    # Nicht konvertieren wenn Werte wie führende Nullen / PLZ / Telefonnummern aussehen
    if non_empty.str.match(r"^0\d+$").any():
        return None
    if non_empty.str.fullmatch(r"[+-]?\d+").all():
        try:
            return non_empty.astype("Int64").reindex(series.index)
        except (OverflowError, ValueError, TypeError):
            return None
    if non_empty.str.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?").all():
        converted = pd.to_numeric(non_empty, errors="coerce")
    else:
        converted = non_empty.map(_parse_formatted_number)
    if converted.isna().any() or converted.isin([float("inf"), -float("inf")]).any():
        return None
    return converted.reindex(series.index)


def _try_convert_series_date(col_name: str, series: pd.Series) -> pd.Series | None:
    """Konvertiert eindeutige Datumsstrings sauber in echte DATE/TIMESTAMP-Spalten."""
    non_empty = series.dropna().astype(str).str.strip()
    non_empty = non_empty[non_empty != ""]
    if len(non_empty) == 0:
        return None

    sample = non_empty.head(30)
    for pat, fmt, has_time in _DATE_FORMATS:
        ratio = sum(1 for v in sample if pat.match(v)) / len(sample)
        if ratio >= 0.85:
            try:
                if fmt:
                    dt = pd.to_datetime(series, format=fmt, errors="coerce")
                else:
                    dt = pd.to_datetime(series, format="ISO8601", errors="coerce")
                if dt.notna().sum() == len(non_empty):
                    return dt if has_time else dt.dt.date
                return None
            except Exception:
                continue

    # Zusätzlicher Check bei explizitem Datums-Spaltennamen
    if _DATE_COL_HINT_RE.search(col_name) and sample.str.contains(r"[-./]").all():
        try:
            dt = pd.to_datetime(series, errors="coerce", dayfirst=True)
            if dt.notna().sum() == len(non_empty):
                # Wenn alle Uhrzeiten 00:00:00 sind -> reines DATE
                valid_dt = dt.dropna()
                if (valid_dt == valid_dt.dt.normalize()).all():
                    return dt.dt.date
                return dt
        except Exception:
            pass
    return None


# Platzhalter für fehlende Werte. Sie würden sonst ganze Zahlenspalten zu Text machen.
# Nur eindeutige Schreibweisen: "NA" oder "KA" können echte Kürzel sein (Länder, Kennzeichen).
_PLACEHOLDER_RE = re.compile(r"^(k\.\s?a\.?|n/a|n\.\s?a\.|#n/?a|#nv|-{1,2}|–|keine angabe)$", re.I)
# Summen- und Ergebniszeilen aus Berichten. Nur das Wort allein zählt, "Total Commander" bleibt.
_SUMMARY_RE = re.compile(r"^(gesamt|gesamtsumme|gesamtergebnis|summe|endsumme|zwischensumme|insgesamt|total|"
                         r"grand total|subtotal|sum)\s*:?$", re.I)


def _drop_summary_rows(df: pd.DataFrame, table: str, checks: list | None) -> pd.DataFrame:
    """Entfernt Summenzeilen, damit SUM() sie nicht doppelt zählt."""
    if df.empty:
        return df
    lead = df.iloc[:, : min(2, len(df.columns))].astype("string").apply(lambda c: c.str.strip())
    mask = lead.apply(lambda c: c.fillna("").str.fullmatch(_SUMMARY_RE.pattern, case=False)).any(axis=1)
    if mask.any():
        labels = sorted({str(v).strip() for v in lead[mask].stack() if _SUMMARY_RE.match(str(v).strip())})
        if checks is not None:
            checks.append(dict(table=table, column=str(df.columns[0]), kind="summary",
                               sample=f"{int(mask.sum())} Summenzeile(n) „{', '.join(labels)}“ nicht übernommen"))
        df = df[~mask]
    return df


def _find_header_row(raw: pd.DataFrame) -> int:
    """Erste Zeile, die wie eine Kopfzeile aussieht. Titelzeilen darüber werden übersprungen."""
    head = raw.head(30)
    counts = head.notna().sum(axis=1)
    if head.empty or counts.max() < 2:
        return 0
    for idx in range(min(10, len(head) - 1)):
        row = head.iloc[idx].dropna()
        if counts.iloc[idx] >= max(2, 0.6 * counts.max()) and all(isinstance(v, str) for v in row):
            return idx
    return 0


def _clean_dataframe(df: pd.DataFrame, checks: list | None = None) -> pd.DataFrame:
    """Bereinigt Spaltennamen, entfernt leere Spalten/Zeilen und typisiert Zahlen/Daten."""
    if df.empty:
        return df

    df = df.dropna(how="all").dropna(axis=1, how="all").copy()
    if df.empty:
        return df

    seen_cols: set[str] = set()
    new_cols: list[str] = []
    for idx, col in enumerate(df.columns):
        base = sanitize_identifier(str(col), fallback=f"spalte_{idx + 1}")
        new_cols.append(_unique_name(base, seen_cols))
    df.columns = new_cols

    for col in df.columns:
        ser = df[col]
        # Pandas 3 nutzt StringDtype oder object für Textspalten
        if pd.api.types.is_string_dtype(ser) or ser.dtype == object:
            ser = ser.map(lambda v: None if isinstance(v, str) and _PLACEHOLDER_RE.match(v.strip()) else v)
            if ser.map(lambda v: isinstance(v, (list, dict))).any():
                ser = ser.map(lambda v: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
            # Zuerst Datum prüfen (damit z.B. 2024-01-01 nicht als Zahl fehlinterpretiert wird)
            dt_ser = _try_convert_series_date(col, ser)
            if dt_ser is not None:
                if checks is not None and _DATE_COL_HINT_RE.search(col):
                    raw = ser.dropna().astype(str).str.strip()
                    if raw.str.fullmatch(r"(?:0?[1-9]|1[0-2])/(?:0?[1-9]|1[0-2])/\d{4}").all():
                        example = next((v for v in raw if int(v.split("/")[0]) != int(v.split("/")[1])), None)
                        if example:
                            d, m, year = example.split("/")
                            checks.append(dict(column=col, kind="date", sample=example,
                                               current=f"{d}.{m}.{year}", alternative=f"{m}.{d}.{year}"))
                df[col] = dt_ser
                continue
            filled = ser.dropna().astype(str).str.strip()
            filled = filled[filled != ""]
            percent = not filled.empty and filled.str.endswith("%").all()
            num_ser = _try_convert_series_numeric(ser.astype("string").str.strip().str[:-1] if percent else ser)
            suffix = "_pct" if percent else ""
            if num_ser is not None and pd.api.types.is_float_dtype(num_ser):
                currencies = filled.str.extract(f"({_CURRENCY_RE.pattern})", flags=re.I, expand=False)
                codes = set(currencies.dropna().str.upper().replace(_CURRENCY_CODES))
                if len(codes) > 1 or (codes and percent):
                    num_ser = None  # Keine gemischten Einheiten zusammenziehen.
                    if checks is not None:
                        checks.append(dict(column=col, kind="mixed", sample=", ".join(sorted(codes))))
                elif codes and codes != {"EUR"}:
                    suffix = "_" + next(iter(codes)).lower()
            if num_ser is not None:
                if checks is not None and not suffix and filled.str.fullmatch(r"[+-]?[1-9]\d{0,2}\.\d{3}").all():
                    sample = filled.iloc[0]
                    checks.append(dict(column=col, kind="thousands", sample=sample, current=sample.replace(".", ","),
                                       alternative=sample.replace(".", "")))
                df[col] = num_ser
                if suffix and not col.endswith(suffix):
                    # Behalte das Einheitenkürzel auch bei Namenskollisionen am Ende.
                    base = col[:64 - len(suffix)]
                    df = df.rename(columns={col: _unique_name(base, seen_cols, suffix)})
                continue
            # Whitespace trimmen, leere Strings -> None
            cleaned = ser.map(lambda v: None if pd.isna(v) or str(v).strip() == "" else str(v).strip())
            df[col] = cleaned

    if checks is not None:
        for name, series in df.items():
            if (not name.endswith("_pct") and re.search(r"quote|prozent|anteil|percent|rabatt|_rate$", name, re.I)
                    and pd.api.types.is_numeric_dtype(series)):
                valid = series.dropna()
                if not valid.empty and valid.between(0, 1).all() and (valid > 0).any():
                    value = float(valid[valid > 0].iloc[0])
                    checks.append(dict(column=name, kind="percent", sample=str(value).replace(".", ","),
                                       current=f"{value:g} %".replace(".", ","), alternative=f"{value * 100:g} %".replace(".", ",")))
    return df


def _register_dataframe(
    conn: duckdb.DuckDBPyConnection,
    table_name: str,
    df: pd.DataFrame,
    checks: list | None = None,
) -> int:
    """Speichert einen DataFrame verlustfrei als native DuckDB-Tabelle."""
    review = [] if checks is not None else None
    cleaned = _clean_dataframe(df, review)
    if checks is not None:
        checks.extend(dict(table=table_name, **item) for item in review)
    if cleaned.empty or len(cleaned.columns) == 0:
        return 0
    tmp_view = "_dc_import_df"
    conn.register(tmp_view, cleaned)
    try:
        conn.execute(f'CREATE TABLE "{table_name}" AS SELECT * FROM {tmp_view}')
    finally:
        conn.unregister(tmp_view)
    return len(cleaned)


def _decode_csv_bytes(file_bytes: bytes) -> str:
    if file_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        return file_bytes.decode("utf-16")
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return file_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return file_bytes.decode("utf-8", errors="replace")


def _ingest_csv_or_tsv(
    conn: duckdb.DuckDBPyConnection,
    file_bytes: bytes,
    filename: str,
    existing_tables: set[str],
    checks: list | None = None,
) -> list[str]:
    text = _decode_csv_bytes(file_bytes)
    ext = Path(filename).suffix.lower()
    text = text.lstrip("\r\n")
    hint = re.match(r"(?i)^sep=([,;\t|])\r?\n", text)
    if hint:
        text = text[hint.end():]
        sep = hint[1]
    elif ext == ".tsv":
        sep = "\t"
    else:
        # Nur die Kopfzeile betrachten, damit Dezimalkommas nicht als Trenner zählen.
        header = text.partition("\n")[0]
        try:
            sep = csv.Sniffer().sniff(header, delimiters="\t;,|").delimiter
        except csv.Error:
            sep = "\x1f"  # Tabelle mit einer einzigen Spalte
    if len(file_bytes) >= _LARGE_CSV_BYTES:
        large = _ingest_large_csv(conn, text, sep, filename, existing_tables, checks)
        if large:
            return large
    try:
        reader = csv.reader(io.StringIO(text), delimiter=sep, strict=True)
        names = next(reader, [])
        def records():
            for row in reader:
                if len(row) > len(names):
                    raise ValueError(
                        f"{filename}, Zeile {reader.line_num} enthält {len(row)} Felder. "
                        f"Die Kopfzeile hat nur {len(names)}. Bitte prüfe die Trennzeichen."
                    )
                if row:
                    yield [v.strip() or None for v in row] + [None] * (len(names) - len(row))
        df = pd.DataFrame.from_records(records(), columns=names)
    except csv.Error as exc:
        raise ValueError(f"{filename}, Zeile {reader.line_num} ist nicht lesbar. Bitte prüfe die Anführungszeichen.") from exc
    tbl = _unique_name(sanitize_identifier(Path(filename).stem, "tabelle"), existing_tables)
    df = _drop_summary_rows(df, tbl, checks)
    if _register_dataframe(conn, tbl, df, checks) == 0:
        raise ValueError(f"Die Datei '{filename}' enthält keine auswertbaren Zeilen.")
    return [tbl]


_LARGE_CSV_BYTES = int(os.environ.get("LARGE_CSV_MB", "20")) * 1024 * 1024
_PLAIN_FLOAT = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"


def _q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _ingest_large_csv(conn: duckdb.DuckDBPyConnection, text: str, sep: str, filename: str,
                      existing_tables: set[str], checks: list | None) -> list[str] | None:
    """Große CSV-Dateien über DuckDB statt pandas: gleiche Regeln wie _drop_summary_rows und _clean_dataframe,
    aber über ganze Spalten in SQL geprüft. Gibt None zurück, wenn ein Fall den bisherigen Weg braucht
    (fehlerhafte Zeilen, Dollar- und Pfundangaben, Datumsangaben ohne festes Format)."""
    names = next(csv.reader(io.StringIO(text.partition("\n")[0]), delimiter=sep), [])
    if not names:
        return None
    raw = [f"c{i}" for i in range(len(names))]
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".csv", delete=False, newline="")
    try:
        handle.write(text)
        handle.close()
        columns = "{" + ", ".join(f"{_q(c)}: 'VARCHAR'" for c in raw) + "}"
        try:
            conn.execute(
                f"CREATE TEMP TABLE _dc_raw AS SELECT * FROM read_csv({_q(Path(handle.name).as_posix())}, "
                f"delim={_q(sep)}, header=true, quote='\"', escape='\"', auto_detect=false, strict_mode=true, "
                f"null_padding=true, columns={columns})")
        except duckdb.Error:
            return None
    finally:
        os.unlink(handle.name)
    try:
        ph = _q(_PLACEHOLDER_RE.pattern)
        pattern = _q(_SUMMARY_RE.pattern)
        summary = " OR ".join(f"coalesce(regexp_full_match(trim({c}), {pattern}, 'i'), false)" for c in raw[:2])
        conn.execute("CREATE TEMP TABLE _dc_base AS SELECT " + ", ".join(
            f"CASE WHEN trim({c}) = '' OR regexp_full_match(trim({c}), {ph}, 'i') THEN NULL ELSE trim({c}) END AS {c}"
            for c in raw) + f", ({summary}) AS _dc_sum FROM _dc_raw")
        notes: list[dict] = []
        hits, labels = conn.execute(
            f"SELECT count(*), list(DISTINCT trim(x)) FILTER (WHERE regexp_full_match(trim(x), {pattern}, 'i')) "
            f"FROM (SELECT unnest([{', '.join(raw[:2])}]) AS x FROM _dc_raw WHERE {summary})").fetchone()
        if hits:  # wie _drop_summary_rows
            rows = conn.execute("SELECT count(*) FROM _dc_base WHERE _dc_sum").fetchone()[0]
            conn.execute("DELETE FROM _dc_base WHERE _dc_sum")
            notes.append(dict(column=str(names[0]), kind="summary",
                              sample=f"{rows} Summenzeile(n) „{', '.join(sorted(labels))}“ nicht übernommen"))
        conn.execute("DELETE FROM _dc_base WHERE " + " AND ".join(f"{c} IS NULL" for c in raw))
        counts = conn.execute("SELECT " + ", ".join(f"count({c})" for c in raw) + " FROM _dc_base").fetchone()
        if not any(counts):
            return None
        kept = [(c, n) for c, n in zip(raw, names) if counts[raw.index(c)]]
        pct = conn.execute("SELECT " + ", ".join(f"coalesce(bool_and(ends_with({c}, '%')), false)" for c, _ in kept)
                           + " FROM _dc_base").fetchone()
        seen: set[str] = set()
        select: list[str] = []
        review: list[dict] = notes
        for idx, ((c, original), percent) in enumerate(zip(kept, pct)):
            col = _unique_name(sanitize_identifier(str(original), fallback=f"spalte_{idx + 1}"), seen)
            expr = _large_csv_column(conn, c, col, percent, seen, review)
            if expr is None:
                return None
            select.append(expr)
        tbl = _unique_name(sanitize_identifier(Path(filename).stem, "tabelle"), existing_tables)
        conn.execute(f'CREATE TABLE "{tbl}" AS SELECT {", ".join(select)} FROM _dc_base')
        if checks is not None:
            checks.extend(dict(table=tbl, **item) for item in review)
        return [tbl]
    finally:
        conn.execute("DROP TABLE IF EXISTS _dc_raw")
        conn.execute("DROP TABLE IF EXISTS _dc_base")


def _large_csv_column(conn: duckdb.DuckDBPyConnection, c: str, col: str, percent: bool, seen: set[str],
                      review: list[dict]) -> str | None:
    """SQL-Ausdruck für eine Spalte nach den Regeln von _try_convert_series_date und _try_convert_series_numeric."""
    alias = lambda name: '"' + name.replace('"', '""') + '"'  # noqa: E731
    sample = [r[0] for r in conn.execute(f"SELECT {c} FROM _dc_base WHERE {c} IS NOT NULL LIMIT 30").fetchall()]
    for pat, fmt, has_time in _DATE_FORMATS:
        if sum(1 for v in sample if pat.match(v)) / len(sample) >= 0.85:
            conv = f"TRY_STRPTIME({c}, {_q(fmt)})" if fmt else f"TRY_CAST({c} AS TIMESTAMP)"
            ok = conn.execute(f"SELECT count({c}) = count({conv}) FROM _dc_base").fetchone()[0]
            if ok:
                return f"{conv}{'' if has_time else '::DATE'} AS {alias(col)}"
            break  # wie im pandas-Weg: das erste passende Format entscheidet
    else:
        if _DATE_COL_HINT_RE.search(col) and all(re.search(r"[-./]", v) for v in sample):
            return None  # freie Datumserkennung (dateutil) gibt es nur im pandas-Weg
    e = f"trim(left({c}, length({c}) - 1))" if percent else c
    x = (f"replace(replace(trim(regexp_replace({e}, {_q(_CURRENCY_RE.pattern)}, '', 'gi')), chr(160), ''), ' ', '')")
    de, en = (f"regexp_full_match({x}, {_q(r.pattern)})" for r in (_DE_NUMBER_RE, _EN_NUMBER_RE))
    flags = conn.execute(
        f"SELECT bool_or(regexp_full_match({e}, '0\\d+')), bool_and(regexp_full_match({e}, '[+-]?\\d+')), "
        f"bool_and(regexp_full_match({e}, {_q(_PLAIN_FLOAT)})), bool_or(regexp_matches({e}, 'USD|GBP|[$£]', 'i')), "
        f"bool_and({de} OR {en}), count({e}) = count(TRY_CAST({e} AS BIGINT)), "
        f"list(DISTINCT upper(regexp_extract({c}, {_q(_CURRENCY_RE.pattern)}, 0, 'i'))) "
        f"FILTER (WHERE regexp_matches({c}, {_q(_CURRENCY_RE.pattern)}, 'i')), "
        f"bool_and(regexp_full_match({c}, '[+-]?[1-9]\\d{{0,2}}\\.\\d{{3}}')), "
        f"first({c} ORDER BY rowid) FILTER (WHERE {c} IS NOT NULL) "
        f"FROM _dc_base").fetchone()
    lead0, is_int, plain, usd, parsed, int_fits, currencies, thousands, first = flags
    suffix = "_pct" if percent else ""
    if lead0:
        value = None
    elif is_int:
        value = f"CAST({e} AS BIGINT)" if int_fits else None
    elif plain:
        value = f"CAST({e} AS DOUBLE)"
    elif usd:
        return None  # Dollar- und Pfundangaben je Wert im pandas-Weg
    elif parsed:
        value = (f"CASE WHEN {de} THEN CAST(replace(replace({x}, '.', ''), ',', '.') AS DOUBLE) "
                 f"ELSE CAST(replace({x}, ',', '') AS DOUBLE) END")
    else:
        value = None
    if value is not None and not is_int:
        codes = {_CURRENCY_CODES.get(code, code) for code in (currencies or [])}
        if len(codes) > 1 or (codes and percent):
            review.append(dict(column=col, kind="mixed", sample=", ".join(sorted(codes))))
            value = None
        elif codes and codes != {"EUR"}:
            suffix = "_" + next(iter(codes)).lower()
    if value is None:
        return f"{c} AS {alias(col)}"
    if not suffix and thousands:
        review.append(dict(column=col, kind="thousands", sample=first, current=first.replace(".", ","),
                           alternative=first.replace(".", "")))
    name = col
    if suffix and not col.endswith(suffix):
        name = _unique_name(col[:64 - len(suffix)], seen, suffix)
    if (not name.endswith("_pct") and re.search(r"quote|prozent|anteil|percent|rabatt|_rate$", name, re.I)):
        share = conn.execute(f"SELECT bool_and({value} BETWEEN 0 AND 1) AND bool_or({value} > 0), "
                             f"first({value} ORDER BY rowid) FILTER (WHERE {value} > 0) FROM _dc_base").fetchone()
        if share[0]:
            v = float(share[1])
            review.append(dict(column=name, kind="percent", sample=str(v).replace(".", ","),
                               current=f"{v:g} %".replace(".", ","), alternative=f"{v * 100:g} %".replace(".", ",")))
    return f"{value} AS {alias(name)}"


def _ingest_excel(
    conn: duckdb.DuckDBPyConnection,
    file_bytes: bytes,
    filename: str,
    existing_tables: set[str],
    checks: list | None = None,
) -> list[str]:
    ext = Path(filename).suffix.lower()
    engine = "odf" if ext == ".ods" else None
    xf = pd.ExcelFile(io.BytesIO(file_bytes), engine=engine)
    created: list[str] = []
    for sheet in xf.sheet_names:
        raw = pd.read_excel(xf, sheet_name=sheet, dtype=object, keep_default_na=False, na_values=[""], header=None)
        raw = raw.dropna(how="all").reset_index(drop=True)
        if raw.empty:
            continue
        base = sanitize_identifier(sheet, fallback=sanitize_identifier(Path(filename).stem, "sheet"))
        tbl = _unique_name(base, existing_tables)
        header = _find_header_row(raw)
        if header and checks is not None:
            titles = [str(v).strip() for v in raw.iloc[:header].to_numpy().ravel()
                      if not pd.isna(v) and str(v).strip()][:2]
            checks.append(dict(table=tbl, column="", kind="header",
                               sample=f"{header} Titelzeile(n) über der Kopfzeile übersprungen: „{' · '.join(titles)}“"))
        names = [v if v is not None and not (isinstance(v, float) and pd.isna(v)) else f"spalte_{i + 1}"
                 for i, v in enumerate(raw.iloc[header].tolist())]
        df = raw.iloc[header + 1:].reset_index(drop=True)
        df.columns = names
        df = _drop_summary_rows(df.infer_objects(), tbl, checks)
        if _register_dataframe(conn, tbl, df, checks) > 0:
            created.append(tbl)
    if not created:
        raise ValueError(f"Keine nicht-leeren Tabellenblätter in '{filename}' gefunden.")
    return created


def _ingest_xml(
    conn: duckdb.DuckDBPyConnection,
    file_bytes: bytes,
    filename: str,
    existing_tables: set[str],
) -> list[str]:
    try:
        df = pd.read_xml(io.BytesIO(file_bytes), parser="etree")
    except Exception as e:
        raise ValueError(f"XML-Datei '{filename}' konnte nicht als Tabelle gelesen werden: {e}") from e
    tbl = _unique_name(sanitize_identifier(Path(filename).stem, "tabelle"), existing_tables)
    if _register_dataframe(conn, tbl, df) == 0:
        raise ValueError(f"XML-Datei '{filename}' enthält keine auswertbaren Zeilen.")
    return [tbl]


def _ingest_duckdb_bytes(
    conn: duckdb.DuckDBPyConnection,
    file_bytes: bytes,
    existing_tables: set[str],
) -> list[str]:
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".duckdb")
    created: list[str] = []
    try:
        tmp.write(file_bytes)
        tmp.close()
        escaped = tmp.name.replace("'", "''")
        conn.execute(f"ATTACH '{escaped}' AS _up_duck (READ_ONLY)")
        try:
            tbls = [
                r[0]
                for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_catalog = '_up_duck' AND table_schema = 'main' "
                    "AND table_type = 'BASE TABLE' ORDER BY table_name"
                ).fetchall()
            ]
            if not tbls:
                raise ValueError("Keine Tabellen in der DuckDB-Datei gefunden.")
            for raw_tbl in tbls:
                norm_tbl = _unique_name(sanitize_identifier(raw_tbl, "tabelle"), existing_tables)
                conn.execute(f'CREATE TABLE "{norm_tbl}" AS SELECT * FROM _up_duck.main."{raw_tbl}"')
                _normalize_duckdb_table_columns(conn, norm_tbl)
                created.append(norm_tbl)
        finally:
            try:
                conn.execute("DETACH _up_duck")
            except Exception:
                pass
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)
    return created


def _unpack_zip_files(file_bytes: bytes, filename: str) -> list[tuple[str, bytes]]:
    """Entpackt unterstützte Datendateien aus einem ZIP-Archiv (mit Größen- & Anzahl-Schutz)."""
    extracted: list[tuple[str, bytes]] = []
    total_unpacked = 0
    try:
        zf = zipfile.ZipFile(io.BytesIO(file_bytes))
    except zipfile.BadZipFile as e:
        raise ValueError(f"ZIP-Archiv '{filename}' ist beschädigt.") from e

    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            member_name = Path(info.filename).name
            if not member_name or member_name.startswith(".") or "__MACOSX" in info.filename:
                continue
            ext = Path(member_name).suffix.lower()
            if ext not in ALLOWED_EXTENSIONS or ext == ".zip":
                continue
            if len(extracted) >= 20:
                raise ValueError(f"Bitte verteile die Daten in '{filename}' auf Archive mit höchstens 20 Datendateien.")
            total_unpacked += info.file_size
            if total_unpacked > config.MAX_UPLOAD_BYTES:
                raise ValueError(
                    f"Entpackte Daten in '{filename}' überschreiten das Limit von {config.MAX_UPLOAD_MB} MB."
                )
            raw = zf.read(info)
            if raw:
                extracted.append((member_name, raw))
    if not extracted:
        raise ValueError(f"Keine unterstützten Datendateien im ZIP-Archiv '{filename}' gefunden.")
    return extracted


def _ingest_parquet(
    conn: duckdb.DuckDBPyConnection,
    file_bytes: bytes,
    filename: str,
    existing_tables: set[str],
) -> list[str]:
    tbl = _unique_name(sanitize_identifier(Path(filename).stem, "tabelle"), existing_tables)
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".parquet")
    try:
        tmp.write(file_bytes)
        tmp.close()
        escaped = tmp.name.replace("'", "''")
        conn.execute(f"CREATE TABLE \"{tbl}\" AS SELECT * FROM read_parquet('{escaped}')")
        # Spaltennamen sauber normalisieren, falls Leerzeichen/Sonderzeichen enthalten sind
        _normalize_duckdb_table_columns(conn, tbl)
        cnt = conn.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()
        if not cnt or cnt[0] == 0:
            conn.execute(f'DROP TABLE IF EXISTS "{tbl}"')
            raise ValueError(f"Parquet-Datei '{filename}' enthält keine Zeilen.")
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)
    return [tbl]


def _ingest_json(
    conn: duckdb.DuckDBPyConnection,
    file_bytes: bytes,
    filename: str,
    existing_tables: set[str],
) -> list[str]:
    text = _decode_csv_bytes(file_bytes).strip()
    if not text:
        raise ValueError(f"JSON-Datei '{filename}' ist leer.")
    tbl = _unique_name(sanitize_identifier(Path(filename).stem, "tabelle"), existing_tables)

    # Versuche JSON / JSONL als DataFrame zu laden (robust bei verschachtelten Objekten)
    ext = Path(filename).suffix.lower()
    df: pd.DataFrame | None = None
    if ext in (".jsonl", ".ndjson"):
        df = pd.json_normalize([json.loads(line) for line in text.splitlines() if line.strip()], sep="_")
    else:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            df = pd.json_normalize(parsed, sep="_")
        elif isinstance(parsed, dict):
            # Suche nach Top-Level-Liste(n) im JSON-Objekt (z.B. {"items": [...], "customers": [...]})
            list_keys = [k for k, v in parsed.items() if isinstance(v, list) and v]
            if len(list_keys) > 1 and all(isinstance(parsed[k][0], dict) for k in list_keys):
                created: list[str] = []
                for k in list_keys:
                    sub_tbl = _unique_name(sanitize_identifier(k, "tabelle"), existing_tables)
                    sub_df = pd.json_normalize(parsed[k], sep="_")
                    if _register_dataframe(conn, sub_tbl, sub_df) > 0:
                        created.append(sub_tbl)
                if created:
                    return created
            if len(list_keys) == 1:
                df = pd.json_normalize(parsed[list_keys[0]], sep="_")
            else:
                df = pd.json_normalize([parsed], sep="_")
        else:
            raise ValueError("JSON-Wurzel muss ein Array oder Objekt sein.")

    if df is None or _register_dataframe(conn, tbl, df) == 0:
        raise ValueError(f"Keine auswertbaren Datensätze in '{filename}' gefunden.")
    return [tbl]


def _normalize_duckdb_table_columns(conn: duckdb.DuckDBPyConnection, table_name: str) -> None:
    cols = [r[0] for r in conn.execute(f'DESCRIBE "{table_name}"').fetchall()]
    seen: set[str] = set()
    renames: list[tuple[str, str]] = []
    for i, c in enumerate(cols):
        new_c = _unique_name(sanitize_identifier(c, f"spalte_{i + 1}"), seen)
        if new_c != c:
            renames.append((c, new_c))
    for old_c, new_c in renames:
        conn.execute(f'ALTER TABLE "{table_name}" RENAME COLUMN "{old_c}" TO "{new_c}"')


def _ingest_sqlite_connection(
    conn: duckdb.DuckDBPyConnection,
    sconn: sqlite3.Connection,
    existing_tables: set[str],
) -> tuple[list[str], list[dict[str, str]]]:
    """Importiert ALLE Tabellen und ALLE Zeilen aus einer SQLite-Connection verlustfrei in DuckDB."""
    raw_tables = [
        r[0]
        for r in sconn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    if not raw_tables:
        raise ValueError("Keine Tabellen in der SQLite-Datenbank gefunden.")

    table_map: dict[str, str] = {}
    col_maps: dict[str, dict[str, str]] = {}
    created: list[str] = []

    for raw_tbl in raw_tables:
        df = pd.read_sql_query(f'SELECT * FROM "{raw_tbl}"', sconn)
        if df.empty and len(df.columns) == 0:
            continue
        norm_tbl = _unique_name(sanitize_identifier(raw_tbl, "tabelle"), existing_tables)
        table_map[raw_tbl] = norm_tbl

        # Merke Spalten-Mapping für Foreign Keys
        seen_c: set[str] = set()
        cmap: dict[str, str] = {}
        for idx, c in enumerate(df.columns):
            cmap[str(c)] = _unique_name(sanitize_identifier(str(c), f"spalte_{idx + 1}"), seen_c)
        col_maps[raw_tbl] = cmap

        if df.empty:
            # Leere Tabelle trotzdem mit Schema anlegen
            col_defs = ", ".join(f'"{cmap[str(c)]}" VARCHAR' for c in df.columns)
            conn.execute(f'CREATE TABLE "{norm_tbl}" ({col_defs})')
            created.append(norm_tbl)
        else:
            _register_dataframe(conn, norm_tbl, df)
            created.append(norm_tbl)

    # Explizite Foreign Keys aus SQLite auslesen
    explicit_fks: list[dict[str, str]] = []
    for raw_tbl, norm_tbl in table_map.items():
        try:
            fks = sconn.execute(f'PRAGMA foreign_key_list("{raw_tbl}")').fetchall()
        except Exception:
            continue
        for fk in fks:
            # PRAGMA foreign_key_list: (id, seq, table, from, to, on_update, on_delete, match)
            ref_raw_tbl, from_col, to_col = fk[2], fk[3], fk[4]
            if ref_raw_tbl in table_map:
                ref_norm_tbl = table_map[ref_raw_tbl]
                norm_from = col_maps.get(raw_tbl, {}).get(from_col, sanitize_identifier(from_col))
                norm_to = col_maps.get(ref_raw_tbl, {}).get(to_col or "id", sanitize_identifier(to_col or "id"))
                explicit_fks.append(
                    {
                        "from_table": norm_tbl,
                        "from_column": norm_from,
                        "to_table": ref_norm_tbl,
                        "to_column": norm_to,
                        "source": "foreign_key",
                    }
                )

    return created, explicit_fks


def _ingest_sqlite_bytes(
    conn: duckdb.DuckDBPyConnection,
    file_bytes: bytes,
    existing_tables: set[str],
) -> tuple[list[str], list[dict[str, str]]]:
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
    try:
        tmp.write(file_bytes)
        tmp.close()
        sconn = sqlite3.connect(tmp.name)
        try:
            return _ingest_sqlite_connection(conn, sconn, existing_tables)
        finally:
            sconn.close()
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)


def _normalize_sql_dump_for_sqlite(sql_text: str) -> str:
    """Normalisiert gängige MySQL/PostgreSQL-Dump-Konstrukte für den Import über SQLite."""
    normalized = sql_text
    replacements = [
        (r"\bENGINE\s*=\s*\w+", ""),
        (r"\bDEFAULT\s+CHARSET\s*=\s*\w+", ""),
        (r"\bCHARACTER\s+SET\s+\w+", ""),
        (r"\bCOLLATE\s+\w+", ""),
        (r"\bAUTO_INCREMENT\s*=?\s*\d*", ""),
        (r"\bSERIAL\b", "INTEGER"),
        (r"\bBIGSERIAL\b", "INTEGER"),
        (r"\bUNSIGNED\b", ""),
        (r"\bCOMMENT\s+'[^']*'", ""),
        (r"\b(?:VAR)?CHAR\s*\(\d+\)", "TEXT"),
        (r"\b(?:TINY|MEDIUM|LONG)?TEXT\b", "TEXT"),
        (r"\b(?:TINY|SMALL|MEDIUM|BIG)?INT\s*\(\d+\)", "INTEGER"),
        (r"\bDECIMAL\s*\(\d+(?:,\d+)?\)", "REAL"),
        (r"\bENUM\s*\([^)]+\)", "TEXT"),
        (r"\bSET\s*\([^)]+\)", "TEXT"),
        (r",?\s*(?:UNIQUE\s+)?(?:KEY|INDEX)\s+[\"`]?\w+[\"`]?\s*\([^)]+\)", ""),
        (r",\s*\)", ")"),
        (r"^\s*(?:SET|USE|LOCK|UNLOCK|START\s+TRANSACTION|BEGIN|COMMIT)\b[^\n;]*;?", ""),
    ]
    for pat, repl in replacements:
        normalized = re.sub(pat, repl, normalized, flags=re.IGNORECASE | re.MULTILINE)
    return normalized.replace("`", '"')


def _ingest_sql_dump(
    conn: duckdb.DuckDBPyConnection,
    file_bytes: bytes,
    existing_tables: set[str],
) -> tuple[list[str], list[dict[str, str]]]:
    sql_text = _decode_csv_bytes(file_bytes)
    normalized = _normalize_sql_dump_for_sqlite(sql_text)
    sconn = sqlite3.connect(":memory:")
    try:
        sconn.executescript(normalized)
        return _ingest_sqlite_connection(conn, sconn, existing_tables)
    except Exception as e:
        raise ValueError(f"SQL-Dump konnte nicht eingelesen werden: {e}") from e
    finally:
        sconn.close()


# ---------------------------------------------------------------------------
# Profiling, JOIN-Erkennung & Starter-Fragen
# ---------------------------------------------------------------------------

def _infer_relationships(
    conn: duckdb.DuckDBPyConnection,
    tables_info: list[dict[str, Any]],
    explicit_fks: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Erkennt verlässliche JOIN-Beziehungen (explizite FKs + echte Wertüberlappung in DuckDB)."""
    rels: list[dict[str, str]] = []
    seen: set[tuple[str, str, str, str]] = set()

    def _add(ft: str, fc: str, tt: str, tc: str, source: str) -> None:
        pair = (ft, fc, tt, tc)
        rev = (tt, tc, ft, fc)
        if pair in seen or rev in seen or ft == tt:
            return
        seen.add(pair)
        rels.append(
            {
                "from_table": ft,
                "from_column": fc,
                "to_table": tt,
                "to_column": tc,
                "source": source,
                "sql": f'JOIN "{tt}" ON "{ft}"."{fc}" = "{tt}"."{tc}"',
            }
        )

    table_cols: dict[str, set[str]] = {
        t["name"]: {c["name"] for c in t["columns"]} for t in tables_info
    }

    for fk in explicit_fks or []:
        ft, fc, tt, tc = fk["from_table"], fk["from_column"], fk["to_table"], fk["to_column"]
        if ft in table_cols and tt in table_cols and fc in table_cols[ft] and tc in table_cols[tt]:
            _add(ft, fc, tt, tc, "foreign_key")

    if len(tables_info) < 2:
        return rels

    unique_keys: dict[tuple[str, str], bool] = {}

    def _values_overlap(t1: str, c1: str, t2: str, c2: str) -> bool:
        # Bei zwei Faktentabellen mit demselben Fremdschlüssel würde ein direkter
        # JOIN Beträge vervielfachen. Nur eindeutige Zielspalten vorschlagen.
        try:
            if (t2, c2) not in unique_keys:
                unique_keys[t2, c2] = conn.execute(
                    f'SELECT COUNT("{c2}") = COUNT(DISTINCT "{c2}") FROM "{t2}"'
                ).fetchone()[0]
            if not unique_keys[t2, c2]:
                return False
            row = conn.execute(
                f"""
                SELECT 1 FROM "{t1}" a JOIN "{t2}" b
                ON CAST(a."{c1}" AS VARCHAR) = CAST(b."{c2}" AS VARCHAR)
                LIMIT 1
                """
            ).fetchone()
            return bool(row and row[0] > 0)
        except Exception:
            return False

    table_names = [t["name"] for t in tables_info]
    for t in tables_info:
        tname = t["name"]
        for col in t["columns"]:
            cname = col["name"]
            if cname == "id":
                continue
            is_id_like = cname.endswith("_id") or (cname.endswith("id") and len(cname) > 3)
            if not is_id_like:
                continue

            # Strategie 1: Identischer FK-Spaltenname in anderer Tabelle (z.B. kunden_id = kunden_id)
            for other in table_names:
                if other == tname:
                    continue
                if cname in table_cols[other] and _values_overlap(tname, cname, other, cname):
                    _add(tname, cname, other, cname, "inferred")

            # Strategie 2: prefix_id / prefixid -> Zieltabelle.id
            prefix = cname[:-3] if cname.endswith("_id") else cname[:-2]
            prefix = prefix.rstrip("_")
            if len(prefix) < 3:
                continue
            for other in table_names:
                if other == tname or "id" not in table_cols[other]:
                    continue
                stem_match = (
                    other == prefix
                    or other.startswith(prefix)
                    or prefix.startswith(other)
                    or (min(len(other), len(prefix)) >= 4 and other[:4] == prefix[:4])
                )
                if stem_match and _values_overlap(tname, cname, other, "id"):
                    _add(tname, cname, other, "id", "inferred")

    return rels


_MONEY_METRIC_RE = re.compile(r"umsatz|revenue|sales|betrag|amount|erloes|erlös|line_?total|sub_?total|total_?due|_eur$", re.I)
_QUANTITY_RE = re.compile(r"menge|quantity|qty|stueck|stück", re.I)
_UNIT_COL_RE = re.compile(r"(^|_)(einheit|mengeneinheit|unit|uom)$", re.I)
_STATUS_RE = re.compile(r"(^|_)(status|state|zustand)(_|$)", re.I)
_NOT_ADDITIVE_RE = re.compile(r"(^|_)(id|nr|code|plz|jahr|year|alter|age|score|rating|quote|rate|durchschnitt|avg)(_|$)|(preis|price)(_|$)|_pct$", re.I)  # auch einzelpreis_eur, unitprice


def _de_number(value: float, digits: int = 0) -> str:
    text = f"{value:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return text


def _discover_findings(conn: duckdb.DuckDBPyConnection, tables_info: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Schnellscan nach dem Import: Monatsveränderung und Konzentration der Hauptkennzahl, ohne Modellaufruf.

    Prüft die Tabellen nach Größe und nimmt die erste mit Ergebnis. JOINs macht der Scan nicht.
    """
    for table in sorted(tables_info, key=lambda t: -t["row_count"]):
        found = _scan_table(conn, table)
        if found:
            return found
    return []


def _unit_column(cols: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Textspalte wie „Einheit“ mit mindestens zwei verschiedenen Werten."""
    return next((c for c in cols if not c["is_numeric"] and _UNIT_COL_RE.search(c["name"])
                 and int(c.get("unique_count") or 0) >= 2), None)


def _scan_table(conn: duckdb.DuckDBPyConnection, table: dict[str, Any]) -> list[dict[str, str]]:
    cols = table["columns"]
    metrics = [c for c in cols if c["is_numeric"] and not _NOT_ADDITIVE_RE.search(c["name"])]
    # Geld vor Menge. Mengen in Stunden, Stück und Jahren lassen sich nicht addieren.
    metric = next((c for c in metrics if _MONEY_METRIC_RE.search(c["name"])), None)
    if metric is None and not _unit_column(cols):
        metric = next((c for c in metrics if _QUANTITY_RE.search(c["name"])), None)
    date_col = next((c for c in cols if c["is_temporal"] and c["type"].upper().startswith(("DATE", "TIMESTAMP"))), None)
    q = lambda name: '"' + name.replace('"', '""') + '"'
    tname = q(table["name"])
    if metric is not None:
        value = q(metric["name"])
        euro = metric["name"].endswith("_eur") or bool(re.search(r"umsatz|betrag|erl", metric["name"], re.I))
        label = re.sub(r"_eur$", "", metric["name"]).replace("_", " ")
    elif date_col is not None:
        value, euro, label = "1", False, "Anzahl " + table["name"].replace("_", " ").title()  # Zeilen zählen, z. B. Bestellungen
    else:
        return []
    unit = " €" if euro else ""
    label = label[:1].upper() + label[1:]
    categories = [c for c in cols if not c["is_numeric"] and not c["is_temporal"] and not _STATUS_RE.search(c["name"])
                  and 2 <= len(c.get("top_values") or []) <= 12]
    findings: list[dict[str, str]] = []

    if date_col:
        d = q(date_col["name"])
        try:
            months = conn.execute(
                f"SELECT date_trunc('month', {d})::DATE AS m, SUM({value}) FROM {tname} WHERE {d} IS NOT NULL "
                f"AND {value} IS NOT NULL GROUP BY 1 ORDER BY 1").fetchall()
            last_day = conn.execute(f"SELECT MAX({d})::DATE, last_day(MAX({d})::DATE) FROM {tname}").fetchone()
        except duckdb.Error:
            months, last_day = [], None
        if months and last_day and last_day[0] < last_day[1] - timedelta(days=2):
            months = months[:-1]  # laufender Monat ist unvollständig
        if len(months) >= 2 and months[-2][1]:
            (prev_m, prev_v), (cur_m, cur_v) = months[-2], months[-1]
            change = (cur_v - prev_v) / abs(prev_v) * 100
            if abs(change) >= 5:
                lbl = lambda m: m.strftime("%m/%Y")
                text = (f"{label} {lbl(cur_m)}: {_de_number(cur_v)}{unit} "
                        f"({'+' if change > 0 else '−'}{_de_number(abs(change))} % zu {lbl(prev_m)})")
                best = None
                for cat in categories:
                    c = q(cat["name"])
                    rows = conn.execute(
                        f"SELECT CAST({c} AS VARCHAR), SUM(CASE WHEN date_trunc('month', {d})::DATE = ? THEN {value} ELSE 0 END) "
                        f"- SUM(CASE WHEN date_trunc('month', {d})::DATE = ? THEN {value} ELSE 0 END) AS delta "
                        f"FROM {tname} WHERE {c} IS NOT NULL GROUP BY 1 ORDER BY abs(delta) DESC LIMIT 1",
                        [cur_m, prev_m]).fetchone()
                    if rows and (best is None or abs(rows[1]) > abs(best[1])):
                        best = rows
                if best and best[1]:
                    text += f". Größter Beitrag: {best[0]} ({'+' if best[1] > 0 else '−'}{_de_number(abs(best[1]))}{unit})"
                findings.append({"kind": "trend", "title": "Letzter Monat", "text": text,
                                 "question": f"Was erklärt die Veränderung von {label} zwischen {lbl(prev_m)} und {lbl(cur_m)}?"})

    shares = []
    for cat in categories:
        c = q(cat["name"])
        rows = conn.execute(f"SELECT CAST({c} AS VARCHAR), SUM({value}) AS v FROM {tname} WHERE {c} IS NOT NULL "
                            f"AND {value} IS NOT NULL GROUP BY 1 ORDER BY v DESC").fetchall()
        total = sum(r[1] or 0 for r in rows)
        if len(rows) >= 3 and total > 0 and all((r[1] or 0) >= 0 for r in rows):
            top = rows[0][1] / total
            if top >= max(0.3, 1.5 / len(rows)):
                shares.append((top, cat["name"], rows[0][0], len(rows)))
    for top, col, name, n in sorted(shares, reverse=True)[:2]:
        group = col.replace("_", " ")
        findings.append({"kind": "concentration", "title": "Schwerpunkt",
                         "text": f"{name}: {_de_number(top * 100, 1)} % von {label} ({n} Werte in {group})",
                         "question": f"Wie verteilt sich {label} nach {group}, und warum liegt {name} vorne?"})
    return findings[:3]


_ID_LIKE_RE = re.compile(r"(^|_)(id|nr|nummer|no|code|plz|zip|key|uuid)$|^id_|(?<=[a-z])id$", re.I)
_GROUP_PRIORITY_RE = re.compile(r"kunde|customer|region|land|stadt|kategorie|category|produkt|product|artikel|"
                                r"branche|segment|gruppe|vertrieb|abteilung|lieferant|kanal", re.I)


def _readable(name: str) -> str:
    text = re.sub(r"_(eur|usd|chf|gbp|pct)$", "", name, flags=re.I).replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def _build_starter_questions(tables_info: list[dict[str, Any]], relationships: list[dict[str, str]]) -> list[str]:
    """Vier Einstiegsfragen in Alltagssprache aus Kennzahl, Gruppierung und Zeitraum der wichtigsten Tabelle.

    Bevorzugt eine Tabelle mit Datum und Geldspalte (z. B. Aufträge), nicht einfach die größte. IDs und Nummern
    sind keine Kennzahlen und keine Gruppen.
    """
    if not tables_info:
        return []

    def metric_of(t: dict[str, Any]) -> dict[str, Any] | None:
        cols = [c for c in t["columns"] if c["is_numeric"] and not _ID_LIKE_RE.search(c["name"])
                and not _NOT_ADDITIVE_RE.search(c["name"])]
        money = next((c for c in cols if _MONEY_METRIC_RE.search(c["name"]) and not _NOT_REVENUE_RE.search(c["name"])), None)
        if money or _unit_column(t["columns"]):
            return money
        return next((c for c in cols if _QUANTITY_RE.search(c["name"])), None)

    def date_of(t: dict[str, Any]) -> dict[str, Any] | None:
        return next((c for c in t["columns"] if c["is_temporal"]), None)

    def rank(t: dict[str, Any]) -> tuple[bool, bool, int]:
        metric = metric_of(t)
        money = metric is not None and bool(_MONEY_METRIC_RE.search(metric["name"]))
        return metric is not None and date_of(t) is not None, money, t["row_count"]

    ranked = sorted(tables_info, key=rank, reverse=True)
    table = ranked[0]
    metric, date = metric_of(table), date_of(table)
    groups = [c for c in table["columns"] if not c["is_numeric"] and not c["is_temporal"]
              and not _ID_LIKE_RE.search(c["name"]) and 2 <= int(c.get("unique_count") or 0) <= 30]
    group = next((c for c in groups if _GROUP_PRIORITY_RE.search(c["name"])), groups[0] if groups else None)

    questions: list[str] = []
    if metric is not None:
        m = _readable(metric["name"])
        if date is not None:
            years = sorted({str(v)[:4] for v in (date.get("min"), date.get("max")) if v and str(v)[:4].isdigit()})
            if len(years) == 2 and int(years[1]) - int(years[0]) >= 1:
                prev = str(int(years[1]) - 1)
                questions.append(f"Wie hat sich {m} {years[1]} gegenüber {prev} entwickelt?")
            questions.append(f"Wie entwickelt sich {m} pro Monat, und wo gibt es Ausreißer?")
        if group is not None:
            questions.append(f"{m} nach {_readable(group['name'])}: Wer liegt vorne, und warum?")
    elif group is not None:
        questions.append(f"Wie verteilen sich die Einträge in {_readable(table['name'])} nach {_readable(group['name'])}?")
    questions.append("Was sind die drei wichtigsten Auffälligkeiten in diesen Daten?")
    return list(dict.fromkeys(questions))[:4]


# Höchstzahl Datenzeilen je Tabellenblatt: .xls 65.536, .xlsx 1.048.576 (je mit oder ohne Kopfzeile).
_SHEET_ROW_LIMITS = {65535, 65536, 1048575, 1048576}
_OPTIONAL_COL_RE = re.compile(
    r"(enddate|end_?date|end_?datum|enddatum|ende$|(^|_)bis(_|$)|until|discontinu|cancel|storno|scrap|reason|grund"
    r"|bemerkung|kommentar|notiz|note|comment|hinweis|beschreibung|description)", re.I)


def truncation_note(table: str, rows: int) -> str:
    count = f"{rows:,}".replace(",", ".")
    return (f"{table}: genau {count} Zeilen, die Höchstgrenze eines Excel-Tabellenblatts. Die Tabelle ist vermutlich "
            "beim Export abgeschnitten, spätere Daten fehlen. Als .xlsx oder CSV exportieren.")


def _gap_by_category(conn: duckdb.DuckDBPyConnection, t: dict[str, Any], cname: str) -> tuple[str, list[str]] | None:
    """Spalte, die genau für bestimmte Kategorien leer ist (z. B. Lagerbestand bei Dienstleistungen)."""
    q = lambda n: '"' + n.replace('"', '""') + '"'
    limit = min(12, max(2, t["row_count"] // 3))
    for cat in t["columns"]:
        uniq = int(cat.get("unique_count") or 0)
        if cat["name"] == cname or cat["is_numeric"] or cat["is_temporal"] or not 2 <= uniq <= limit:
            continue
        try:
            rows = conn.execute(f"SELECT CAST({q(cat['name'])} AS VARCHAR), COUNT(*), COUNT({q(cname)}) "
                                f"FROM {q(t['name'])} WHERE {q(cat['name'])} IS NOT NULL GROUP BY 1 ORDER BY 1").fetchall()
        except Exception:
            continue
        empty = [r[0] for r in rows if r[2] == 0]
        if empty and len(empty) < len(rows) and all(r[2] in (0, r[1]) for r in rows):
            return cat["name"], empty
    return None


_REVENUE_LABEL_RE = re.compile(r"umsatz|revenue|erl[öo]e?s", re.I)
_NOT_REVENUE_RE = re.compile(r"brutto|mwst|steuer|tax|kosten|ergebnis|ebit|rohertrag|deckungsbeitrag|db\d|marge|gehalt|preis|price", re.I)


def _stated_amount(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    text = str(raw)
    factor = 1e9 if re.search(r"\bmrd", text, re.I) else 1e6 if re.search(r"\bmio", text, re.I) else 1.0
    num = _parse_formatted_number(re.sub(r"(?i)\b(mrd|mio)\.?", "", text))
    return num * factor if num is not None else None


def _revenue_mismatch(conn: duckdb.DuckDBPyConnection, tables_info: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Vergleicht einen genannten Jahresumsatz (z. B. im Unternehmensprofil) mit der Summe der Auftragsbeträge."""
    q = lambda n: '"' + n.replace('"', '""') + '"'
    stated = None
    for t in tables_info:
        if not 0 < t["row_count"] <= 60:
            continue
        for row in conn.execute(f"SELECT * FROM {q(t['name'])}").fetchall():
            for i, cell in enumerate(row[:-1]):
                year = re.search(r"\b(19|20)\d{2}\b", str(cell))
                if isinstance(cell, str) and _REVENUE_LABEL_RE.search(cell) and year:
                    amount = _stated_amount(row[i + 1])
                    if amount and amount > 0:
                        stated = (t["name"], cell.strip(), int(year.group()), amount, str(row[i + 1]))
                        break
            if stated:
                break
        if stated:
            break
    if not stated:
        return None
    ptable, label, year, amount, raw = stated
    best = None
    for t in tables_info:
        date = next((c for c in t["columns"] if c["type"].upper().startswith(("DATE", "TIMESTAMP"))), None)
        if t["name"] == ptable or date is None:
            continue
        for c in t["columns"]:
            if c["is_numeric"] and _MONEY_METRIC_RE.search(c["name"]) and not _NOT_REVENUE_RE.search(c["name"]):
                total = conn.execute(f"SELECT SUM({q(c['name'])}) FROM {q(t['name'])} "
                                     f"WHERE year({q(date['name'])}) = ?", [year]).fetchone()[0]
                if total and total > 0 and (best is None or total > best[2]):
                    best = (t["name"], c["name"], float(total))
    if best is None or 0.5 <= best[2] / amount <= 2:
        return None
    unit = " €" if re.search(r"€|eur", raw, re.I) or best[1].endswith("_eur") else ""
    pct = _de_number(best[2] / amount * 100, 1)
    return {
        "severity": "high",
        "category": "revenue_mismatch",
        "table": best[0],
        "column": best[1],
        "message": f"{ptable} nennt {label}: {_de_number(amount)}{unit}. Die Summe von {best[0]}.{best[1]} für {year} "
                   f"beträgt {_de_number(best[2])}{unit}, also {pct} % davon. Entweder fehlen Umsätze in den Daten, "
                   "oder die Angabe stimmt nicht. Aussagen zu Gewinn und Wachstum sind deshalb unsicher.",
    }


def _analyze_data_health(
    conn: duckdb.DuckDBPyConnection,
    tables_info: list[dict[str, Any]],
    relationships: list[dict[str, str]],
) -> dict[str, Any]:
    """Prüft die Datenqualität per DuckDB: NULL-Quoten, ID-Duplikate, Case-Varianten, Ausreißer, verwaiste FKs."""
    issues: list[dict[str, Any]] = []
    penalty = 0

    for t in tables_info:
        tname = t["name"]
        rcount = t["row_count"]
        if rcount in _SHEET_ROW_LIMITS:
            issues.append(
                {
                    "severity": "high",
                    "category": "truncated",
                    "table": tname,
                    "column": None,
                    "message": truncation_note(tname, rcount),
                }
            )
            penalty += 10
        missing_penalty = 0
        if rcount == 0:
            issues.append(
                {
                    "severity": "high",
                    "category": "empty_table",
                    "table": tname,
                    "column": None,
                    "message": f"Tabelle '{tname}' enthält 0 Zeilen.",
                }
            )
            penalty += 15
            continue

        for c in t["columns"]:
            cname = c["name"]
            null_pct = float(c.get("null_pct") or 0.0)
            uniq = int(c.get("unique_count") or 0)

            # 1. Hohe NULL-Quote. Enddatum, Grund oder Bemerkung sind oft zu Recht leer (noch aktiv, kein Ausschuss).
            by_cat = _gap_by_category(conn, t, cname) if null_pct >= 15.0 else None
            if by_cat:
                issues.append(
                    {
                        "severity": "info",
                        "category": "missing_values",
                        "table": tname,
                        "column": cname,
                        "message": f"{tname}.{cname}: {null_pct:.0f}% leer, und zwar genau bei {by_cat[0]} = "
                                   f"{', '.join(by_cat[1][:4])}. Vermutlich gibt es dort keinen Wert.",
                    }
                )
            elif null_pct >= 15.0 and _OPTIONAL_COL_RE.search(cname):
                issues.append(
                    {
                        "severity": "info",
                        "category": "missing_values",
                        "table": tname,
                        "column": cname,
                        "message": f"{tname}.{cname}: {null_pct:.0f}% leer, bei dieser Spalte meist erwartbar "
                                   "(z. B. noch nicht beendet oder kein Grund nötig).",
                    }
                )
            elif null_pct >= 50.0:
                issues.append(
                    {
                        "severity": "high",
                        "category": "missing_values",
                        "table": tname,
                        "column": cname,
                        "message": f"{tname}.{cname}: {null_pct:.0f}% fehlende Werte (NULL).",
                    }
                )
                missing_penalty += 8
            elif null_pct >= 15.0:
                issues.append(
                    {
                        "severity": "warn",
                        "category": "missing_values",
                        "table": tname,
                        "column": cname,
                        "message": f"{tname}.{cname}: {null_pct:.0f}% fehlende Werte (NULL).",
                    }
                )
                missing_penalty += 3

            # 2. ID-Duplikate
            if cname == "id" and rcount > 1:
                try:
                    dups = conn.execute(f'SELECT COUNT("id") - COUNT(DISTINCT "id") FROM "{tname}"').fetchone()[0]
                    if dups > 0:
                        issues.append(
                            {
                                "severity": "high",
                                "category": "duplicates",
                                "table": tname,
                                "column": "id",
                                "message": f"{tname}.id enthält {dups} Duplikat(e) (Achtung bei Verknüpfungen).",
                            }
                        )
                        penalty += 12
                except Exception:
                    pass

            # 3. Konstante Spalte (nur 1 Wert bei >=20 Zeilen)
            if rcount >= 20 and uniq == 1 and null_pct < 95:
                issues.append(
                    {
                        "severity": "info",
                        "category": "constant_column",
                        "table": tname,
                        "column": cname,
                        "message": f"{tname}.{cname} hat durchgehend denselben Wert.",
                    }
                )
                penalty += 1

            # 4. Inkonsistente Schreibweisen (Groß/Klein oder Leerzeichen) bei Kategorien
            if (not c["is_numeric"]) and (not c["is_temporal"]) and 2 <= uniq <= 60:
                try:
                    row = conn.execute(
                        f'SELECT COUNT(DISTINCT "{cname}"), COUNT(DISTINCT LOWER(TRIM("{cname}"))) '
                        f'FROM "{tname}" WHERE "{cname}" IS NOT NULL'
                    ).fetchone()
                    if row and int(row[0]) > int(row[1]):
                        diff = int(row[0]) - int(row[1])
                        issues.append(
                            {
                                "severity": "warn",
                                "category": "inconsistent_casing",
                                "table": tname,
                                "column": cname,
                                "message": (
                                    f"{tname}.{cname}: {diff} Schreibweisen-Variante(n) "
                                    f"(Groß/Klein oder Leerzeichen) gefunden."
                                ),
                            }
                        )
                        penalty += 5
                except Exception:
                    pass

            # 5. Extreme Ausreißer (3x IQR) bei numerischen Nicht-ID-Spalten
            if (
                c["is_numeric"]
                and rcount >= 25
                and cname != "id"
                and not cname.endswith("_id")
                and not cname.endswith("id")
            ):
                try:
                    unit = _unit_column(t["columns"]) if _QUANTITY_RE.search(cname) else None
                    if unit:
                        # Mengen nur innerhalb derselben Einheit vergleichen: 80 Stunden sind kein Ausreißer unter Stückzahlen.
                        u = '"' + unit["name"].replace('"', '""') + '"'
                        out_cnt = conn.execute(
                            f'WITH q AS (SELECT {u} AS u, QUANTILE_CONT("{cname}", 0.25) AS q25, '
                            f'QUANTILE_CONT("{cname}", 0.75) AS q75 FROM "{tname}" WHERE "{cname}" IS NOT NULL GROUP BY 1) '
                            f'SELECT COUNT(*) FROM "{tname}" t JOIN q ON t.{u} = q.u WHERE q.q75 > q.q25 '
                            f'AND ("{cname}" < q.q25 - 3 * (q.q75 - q.q25) OR "{cname}" > q.q75 + 3 * (q.q75 - q.q25))'
                        ).fetchone()[0]
                        if out_cnt:
                            pct = int(out_cnt) * 100.0 / rcount
                            issues.append(
                                {
                                    "severity": "info",
                                    "category": "outliers",
                                    "table": tname,
                                    "column": cname,
                                    "message": f"{tname}.{cname}: {int(out_cnt)} Extremwert(e) ({pct:.1f}%) außerhalb 3×IQR, "
                                               f"je {unit['name']} gerechnet.",
                                }
                            )
                            penalty += 1
                        continue
                    qrow = conn.execute(
                        f'SELECT QUANTILE_CONT("{cname}", 0.25), QUANTILE_CONT("{cname}", 0.75) '
                        f'FROM "{tname}" WHERE "{cname}" IS NOT NULL'
                    ).fetchone()
                    if qrow and qrow[0] is not None and qrow[1] is not None:
                        q25, q75 = float(qrow[0]), float(qrow[1])
                        iqr = q75 - q25
                        if iqr > 0:
                            lo, hi = q25 - 3.0 * iqr, q75 + 3.0 * iqr
                            out_cnt = conn.execute(
                                f'SELECT COUNT(*) FROM "{tname}" '
                                f'WHERE "{cname}" IS NOT NULL AND ("{cname}" < ? OR "{cname}" > ?)',
                                [lo, hi],
                            ).fetchone()[0]
                            if out_cnt and int(out_cnt) > 0:
                                pct = int(out_cnt) * 100.0 / rcount
                                issues.append(
                                    {
                                        "severity": "info",
                                        "category": "outliers",
                                        "table": tname,
                                        "column": cname,
                                        "message": f"{tname}.{cname}: {int(out_cnt)} Extremwert(e) ({pct:.1f}%) außerhalb 3×IQR.",
                                    }
                                )
                                penalty += 1
                except Exception:
                    pass
        # Viele dünn besetzte Attributspalten einer Tabelle sind ein Befund, nicht zwölf.
        penalty += min(missing_penalty, 16)

    # 6. Verwaiste Fremdschlüssel
    for rel in relationships:
        ft, fc, tt, tc = rel["from_table"], rel["from_column"], rel["to_table"], rel["to_column"]
        try:
            orphans = conn.execute(
                f'SELECT COUNT(*) FROM "{ft}" a '
                f'LEFT JOIN "{tt}" b ON CAST(a."{fc}" AS VARCHAR) = CAST(b."{tc}" AS VARCHAR) '
                f'WHERE a."{fc}" IS NOT NULL AND b."{tc}" IS NULL'
            ).fetchone()[0]
            if orphans and int(orphans) > 0:
                issues.append(
                    {
                        "severity": "warn",
                        "category": "orphan_fk",
                        "table": ft,
                        "column": fc,
                        "message": f"{int(orphans)} Verknüpfung(en) in {ft}.{fc} ohne Gegenstück in {tt}.{tc} (LEFT JOIN beachten).",
                    }
                )
                penalty += 6
        except Exception:
            pass

    try:
        mismatch = _revenue_mismatch(conn, tables_info)
    except duckdb.Error:
        mismatch = None
    if mismatch:
        issues.append(mismatch)
        penalty += 8

    sev_rank = {"high": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda x: (x["category"] != "truncated", sev_rank.get(x["severity"], 9)))
    score = max(15, min(100, 100 - penalty))
    return {"score": score, "issues": issues[:20]}


_SMALL_TABLE_ROWS = 25
_SMALL_TABLE_COLS = 10
_WHOLE_TABLE_BUDGET = 8000


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return _num(value)
    return str(value)[:80]


def _num(value: Any) -> str:
    """Kurze Zahl für den Prompt: 8382.977499999999 wird 8382.98."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number.is_integer():
        return str(int(number))
    return f"{number:.2f}" if abs(number) >= 1 else f"{number:.4g}"


def _build_schema_prompt(
    tables_info: list[dict[str, Any]],
    relationships: list[dict[str, str]],
    data_health: dict[str, Any] | None = None,
) -> str:
    """Kompakte Schema-Beschreibung für den Agenten: genaue Zählungen, gerundete Zahlen, kleine Tabellen vollständig."""
    lines: list[str] = ["TABELLEN & SPALTEN (DuckDB SQL):"]
    # Ganze kleine Tabellen kosten Platz: höchstens _WHOLE_TABLE_BUDGET Zeichen, kleinste zuerst (Profile, Stammdaten).
    budget, whole_tables = _WHOLE_TABLE_BUDGET, set()
    for t in sorted((t for t in tables_info if t.get("all_rows")), key=lambda t: t["row_count"]):
        size = sum(len(" | ".join(r)) + 5 for r in t["all_rows"])
        if size <= budget:
            whole_tables.add(t["name"])
            budget -= size
    for t in tables_info:
        lines.append(f'\nTabelle "{t["name"]}" ({t["row_count"]:,} Zeilen):'.replace(",", "."))
        whole = t["name"] in whole_tables
        if whole:
            # Kleine Tabelle: Spaltentypen in einer Zeile, danach alle Zeilen. Werte und Bereiche stehen in den Zeilen.
            lines.append("  Spalten: " + ", ".join(f'"{c["name"]}" {c["type"]}' for c in t["columns"]))
            lines.append("  Alle Zeilen (" + " | ".join(c["name"] for c in t["columns"]) + "):")
            lines.extend("    " + " | ".join(row) for row in t["all_rows"])
            continue
        for c in t["columns"]:
            meta_parts: list[str] = [c["type"]]
            if c.get("null_pct", 0) > 0:
                meta_parts.append(f"{c['null_pct']:.0f}% NULL")
            unique = c.get("unique_count")
            id_like = bool(_ID_LIKE_RE.search(c["name"])) and unique is not None and unique >= 0.9 * max(t["row_count"], 1)
            if unique is not None:
                meta_parts.append(f"{unique} eindeutig")
            if c.get("min") is not None and c.get("max") is not None and (c["is_numeric"] or c["is_temporal"]):
                low, high = (_num(c["min"]), _num(c["max"])) if c["is_numeric"] else (c["min"], c["max"])
                meta_parts.append(f"Bereich: {low} bis {high}")
            if c["is_numeric"] and c.get("median") is not None and not _ID_LIKE_RE.search(c["name"]):
                meta_parts.append(f"Quartile: {_num(c['q25'])} / {_num(c['median'])} / {_num(c['q75'])}")
            if c["name"].endswith("_pct"):
                meta_parts.append("Prozentpunkte, 12.5 bedeutet 12.5 %")
            if id_like and (c.get("sample_values") or c.get("top_values")):
                vals = ", ".join(f"'{v}'" for v in (c.get("sample_values") or c["top_values"])[:2])
                meta_parts.append(f"Kennung, z. B. {vals}")
            elif c.get("top_values"):
                vals = ", ".join(f"'{v}'" for v in c["top_values"][:8])
                meta_parts.append(f"Werte: [{vals}]")
            elif c.get("sample_values"):
                vals = ", ".join(f"'{v}'" for v in c["sample_values"])
                meta_parts.append(f"Beispiele (häufigste, Liste unvollständig): [{vals}]")
            lines.append(f'  - "{c["name"]}" ({", ".join(meta_parts)})')

    if relationships:
        orphans = {(i["table"], i["column"]): i["message"] for i in (data_health or {}).get("issues", [])
                   if i["category"] == "orphan_fk"}
        lines.append("\nERKANNTE TABELLEN-BEZIEHUNGEN (JOINs):")
        for r in relationships:
            if r.get("source") == "foreign_key":
                source = "Fremdschlüssel"
            elif (r["from_table"], r["from_column"]) in orphans:
                source = "Vermutung, nicht alle Werte haben ein Gegenstück, LEFT JOIN verwenden"
            else:
                source = "beim Import geprüft, alle Werte haben ein Gegenstück"
            lines.append(f"  - {r['sql']} ({source})")

    if data_health and data_health.get("issues"):
        important = [i for i in data_health["issues"] if i["severity"] in ("high", "warn")][:6]
        if important:
            lines.append("\nDATENQUALITÄTS-HINWEISE (bei Abfragen berücksichtigen):")
            for iss in important:
                lines.append(f"  - {iss['message']}")

    return "\n".join(lines)


def profile_database(
    session_id: str,
    explicit_fks: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Profiliert alle Tabellen einer DuckDB-Session vollständig via DuckDB SUMMARIZE."""
    with open_readonly(session_id) as conn:
        table_rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'main' AND table_type = 'BASE TABLE' ORDER BY table_name"
        ).fetchall()
        table_names = [r[0] for r in table_rows]

        tables_info: list[dict[str, Any]] = []
        total_rows = 0

        for tname in table_names:
            cnt_row = conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()
            rcount = int(cnt_row[0]) if cnt_row else 0
            total_rows += rcount

            summary_rows = conn.execute(f'SUMMARIZE "{tname}"').fetchall()
            # SUMMARIZE schätzt die Zahl eindeutiger Werte. Exakt zählen ist bei diesen Größen schnell genug.
            exact_unique: list[int] = []
            if summary_rows and rcount:
                exact_unique = list(conn.execute("SELECT " + ", ".join(
                    'COUNT(DISTINCT "' + str(s[0]).replace('"', '""') + '")' for s in summary_rows)
                    + f' FROM "{tname}"').fetchone())
            # SUMMARIZE Spalten:
            # 0:column_name, 1:column_type, 2:min, 3:max, 4:approx_unique,
            # 5:avg, 6:std, 7:q25, 8:q50, 9:q75, 10:count, 11:null_percentage
            columns_info: list[dict[str, Any]] = []
            for s in summary_rows:
                cname = str(s[0])
                ctype = str(s[1])
                cmin = str(s[2]) if s[2] is not None else None
                cmax = str(s[3]) if s[3] is not None else None
                approx_unique = int(exact_unique[len(columns_info)]) if exact_unique else int(s[4] or 0)
                cavg = str(s[5]) if s[5] is not None else None
                null_pct = float(s[11]) if s[11] is not None else 0.0

                ctype_up = ctype.upper()
                is_numeric = bool(re.fullmatch(r"U?(?:TINY|SMALL|BIG|HUGE)?INT(?:EGER)?|DOUBLE|FLOAT|DECIMAL\(.*\)|NUMERIC", ctype_up))
                is_temporal = ctype_up.startswith(("DATE", "TIME")) and "[" not in ctype_up

                top_values: list[str] = []
                sample_values: list[str] = []
                if (not is_numeric) and (not is_temporal) and rcount > 0:
                    try:
                        # Bis 20 Werte: vollständige Liste. Darüber: fünf häufigste als Schreibweisen-Beispiele.
                        tv = conn.execute(
                            f'SELECT "{cname}", COUNT(*) AS c FROM "{tname}" '
                            f'WHERE "{cname}" IS NOT NULL GROUP BY "{cname}" ORDER BY c DESC, 1 '
                            f'LIMIT {12 if approx_unique <= 20 else 5}'
                        ).fetchall()
                        values = [str(v[0]) for v in tv if len(str(v[0])) <= 40]
                        if approx_unique <= 20:
                            top_values = values
                        else:
                            sample_values = values
                    except Exception:
                        pass

                columns_info.append(
                    {
                        "name": cname,
                        "type": ctype,
                        "is_numeric": is_numeric,
                        "is_temporal": is_temporal,
                        "unique_count": approx_unique,
                        "null_pct": round(null_pct, 1),
                        "min": cmin,
                        "max": cmax,
                        "avg": cavg,
                        "q25": s[7] if is_numeric else None,
                        "median": s[8] if is_numeric else None,
                        "q75": s[9] if is_numeric else None,
                        "top_values": top_values,
                        "sample_values": sample_values,
                    }
                )

            table_entry: dict[str, Any] = {
                "name": tname,
                "row_count": rcount,
                "column_count": len(columns_info),
                "columns": columns_info,
            }
            if 0 < rcount <= _SMALL_TABLE_ROWS and len(columns_info) <= _SMALL_TABLE_COLS:
                # Stammdaten wie ein Unternehmensprofil: Feld und Wert gehören zusammen, deshalb ganze Zeilen.
                table_entry["all_rows"] = [[_cell(v) for v in row]
                                           for row in conn.execute(f'SELECT * FROM "{tname}"').fetchall()]
            tables_info.append(table_entry)

        relationships = _infer_relationships(conn, tables_info, explicit_fks)
        data_health = _analyze_data_health(conn, tables_info, relationships)
        try:
            findings = _discover_findings(conn, tables_info)
        except duckdb.Error:
            findings = []

    schema_prompt = _build_schema_prompt(tables_info, relationships, data_health)
    starter_questions = _build_starter_questions(tables_info, relationships)

    return {
        "table_names": table_names,
        "table_count": len(table_names),
        "row_count": total_rows,
        "profile": {
            "tables": tables_info,
            "relationships": relationships,
            "findings": findings,
        },
        "data_health": data_health,
        "schema_prompt": schema_prompt,
        "starter_questions": starter_questions,
    }


def ingest_files_into_session(
    session_id: str,
    files: list[tuple[str, bytes]],
) -> dict[str, Any]:
    """Lädt eine oder mehrere Dateien verlustfrei in eine Session-DuckDB und aktualisiert das Profil."""
    meta = load_meta(session_id)
    if meta is None:
        raise KeyError("Session nicht gefunden.")

    existing_tables: set[str] = set(meta.get("table_names", []))
    explicit_fks: list[dict[str, str]] = list(
        [r for r in meta.get("profile", {}).get("relationships", []) if r.get("source") == "foreign_key"]
    )
    added_files: list[dict[str, Any]] = []
    checks = meta.setdefault("format_checks", [])

    # ZIP-Archive vorab sicher in einzelne Dateien auflösen
    expanded_files: list[tuple[str, bytes]] = []
    for filename, file_bytes in files:
        if Path(filename).suffix.lower() == ".zip":
            expanded_files.extend(_unpack_zip_files(file_bytes, filename))
        else:
            expanded_files.append((filename, file_bytes))

    with open_readwrite(session_id) as conn:
        # Bei einem Fehler in Datei 2 darf Datei 1 nicht unsichtbar in der DB bleiben.
        conn.execute("BEGIN TRANSACTION")
        for filename, file_bytes in expanded_files:
            ext = Path(filename).suffix.lower()
            if ext not in ALLOWED_EXTENSIONS:
                raise ValueError(
                    f"Nicht unterstütztes Format '{ext}'. Erlaubt: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
                )

            if ext in (".csv", ".tsv", ".txt"):
                created = _ingest_csv_or_tsv(conn, file_bytes, filename, existing_tables, checks)
            elif ext in (".xlsx", ".xlsm", ".xls", ".ods"):
                created = _ingest_excel(conn, file_bytes, filename, existing_tables, checks)
            elif ext == ".parquet":
                created = _ingest_parquet(conn, file_bytes, filename, existing_tables)
            elif ext in (".json", ".jsonl", ".ndjson"):
                created = _ingest_json(conn, file_bytes, filename, existing_tables)
            elif ext == ".xml":
                created = _ingest_xml(conn, file_bytes, filename, existing_tables)
            elif ext in (".db", ".sqlite", ".sqlite3"):
                created, fks = _ingest_sqlite_bytes(conn, file_bytes, existing_tables)
                explicit_fks.extend(fks)
            elif ext == ".duckdb":
                created = _ingest_duckdb_bytes(conn, file_bytes, existing_tables)
            elif ext == ".sql":
                created, fks = _ingest_sql_dump(conn, file_bytes, existing_tables)
                explicit_fks.extend(fks)
            else:
                raise ValueError(f"Nicht unterstütztes Format '{ext}'.")

            added_files.append(
                {
                    "filename": filename,
                    "size_bytes": len(file_bytes),
                    "tables": created,
                }
            )

        conn.execute("COMMIT")
    profiled = profile_database(session_id, explicit_fks=explicit_fks)
    meta["files"].extend(added_files)
    meta["table_names"] = profiled["table_names"]
    meta["table_count"] = profiled["table_count"]
    meta["row_count"] = profiled["row_count"]
    meta["profile"] = profiled["profile"]
    meta["data_health"] = profiled["data_health"]
    meta["schema_prompt"] = profiled["schema_prompt"]
    meta["starter_questions"] = profiled["starter_questions"]
    save_meta(session_id, meta)
    return meta


def reanalyze_session(session_id: str) -> dict[str, Any]:
    """Berechnet Profil, Datenqualität, Prompt und Einstiegsfragen aus den gespeicherten Daten neu.

    Fragen, Antworten, Fachregeln und Formatentscheidungen bleiben erhalten. Die Demo behält ihre festen Fragen.
    """
    with session_lock(session_id):
        meta = load_meta(session_id)
        if meta is None:
            raise KeyError("Analyse nicht gefunden.")
        explicit_fks = [r for r in (meta.get("profile") or {}).get("relationships", []) if r.get("source") == "foreign_key"]
        profiled = profile_database(session_id, explicit_fks=explicit_fks)
        demo = any(f.get("filename") == "nordlicht_handel_demo.duckdb" for f in meta.get("files", []))
        for key in ("table_names", "table_count", "row_count", "profile", "data_health", "schema_prompt"):
            meta[key] = profiled[key]
        if not demo:
            meta["starter_questions"] = profiled["starter_questions"]
        save_meta(session_id, meta)
        return meta


def confirm_format(session_id: str, table: str, column: str, kind: str, alternative: bool) -> dict:
    """Persist the choice with this source. Derived columns keep the original and past reports intact."""
    with session_lock(session_id):
        meta = load_meta(session_id)
        if not meta:
            raise KeyError("Analyse nicht gefunden.")
        check = next((c for c in meta.get("format_checks", []) if
                      (c["table"], c["column"], c["kind"]) == (table, column, kind)), None)
        if not check or "selected" in check or kind == "mixed" and alternative:
            raise ValueError("Diese Auswahl ist nicht verfügbar. Bitte aktualisiere die Übersicht.")
        corrected = column
        if alternative or kind == "percent":
            tbl = next(t for t in meta["profile"]["tables"] if t["name"] == table)
            suffix = "_pct" if kind == "percent" else "_korrigiert"
            corrected = _unique_name(column[:50], {c["name"] for c in tbl["columns"]}, suffix)
            source = '"' + column.replace('"', '""') + '"'
            target = '"' + table.replace('"', '""') + '"'
            if kind == "date":
                expr = f"make_date(year({source}), day({source}), month({source}))"
                dtype = "DATE"
            else:
                multiplier = 1000 if kind == "thousands" else 100 if alternative else 1
                expr = f"round({source} * {multiplier}, 0)" if multiplier == 1000 else f"{source} * {multiplier}"
                dtype = "DOUBLE"
            with open_readwrite(session_id) as conn:
                conn.execute("BEGIN TRANSACTION")
                conn.execute(f'ALTER TABLE {target} ADD COLUMN "{corrected}" {dtype}')
                conn.execute(f'UPDATE {target} SET "{corrected}" = {expr}')
                conn.execute("COMMIT")
            fks = [r for r in meta["profile"]["relationships"] if r.get("source") == "foreign_key"]
            meta.update(profile_database(session_id, explicit_fks=fks))
        check.update(selected="alternative" if alternative else "current", result=corrected)
        save_meta(session_id, meta)
        return meta


def create_session_from_files(files: list[tuple[str, bytes]]) -> dict[str, Any]:
    """Erstellt eine neue persistente Session aus 1..N hochgeladenen Dateien."""
    if not files:
        raise ValueError("Keine Datei übermittelt.")
    first_name = Path(files[0][0]).stem
    title = first_name if len(files) == 1 else f"{first_name} (+{len(files) - 1} weitere)"
    meta = create_session(title=title)
    try:
        return ingest_files_into_session(meta["session_id"], files)
    except Exception:
        delete_session(meta["session_id"])
        raise


# ---------------------------------------------------------------------------
# Zusätzliche Datenquellen: Clipboard-Paste, URL/Google Sheets, Live-DB
# ---------------------------------------------------------------------------

def ingest_pasted_text(
    session_id: str,
    text: str,
    table_name: str = "eingefuegte_daten",
) -> dict[str, Any]:
    """Importiert direkt eingefügte Tabellen (Excel/Sheets TSV, CSV oder JSON) in eine Session."""
    cleaned = (text or "").strip("\r\n")
    if not cleaned.strip():
        raise ValueError("Der eingefügte Text ist leer.")

    safe_base = sanitize_identifier(table_name or "eingefuegte_daten", "eingefuegte_daten")
    if cleaned.lstrip().startswith(("[", "{")):
        fname = f"{safe_base}.json"
    elif "\t" in cleaned.splitlines()[0]:
        fname = f"{safe_base}.tsv"
    else:
        fname = f"{safe_base}.csv"

    return ingest_files_into_session(session_id, [(fname, cleaned.encode("utf-8"))])


def create_session_from_paste(text: str, table_name: str = "eingefuegte_daten") -> dict[str, Any]:
    title = (table_name or "Eingefügte Tabelle").strip()[:80]
    meta = create_session(title=title)
    try:
        return ingest_pasted_text(meta["session_id"], text, table_name=table_name)
    except Exception:
        delete_session(meta["session_id"])
        raise


def _normalize_google_sheets_url(url: str) -> tuple[str, str | None]:
    """Wandelt öffentliche Google-Sheets-Links automatisch in einen CSV-Export-Link um."""
    m = re.match(r"^https?://docs\.google\.com/spreadsheets/d/([a-zA-Z0-9_-]+)", url)
    if not m:
        return url, None
    sheet_id = m.group(1)
    gid_match = re.search(r"[#&?]gid=(\d+)", url)
    gid_param = f"&gid={gid_match.group(1)}" if gid_match else ""
    export_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv{gid_param}"
    return export_url, "google_sheet.csv"


def _validate_public_url(url: str) -> str:
    """SSRF-Schutz: erlaubt nur öffentliche http/https-URLs, blockiert Loopback/Private/Link-Local IPs."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Bitte eine gültige http(s)-URL angeben.")

    host = parsed.hostname.lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("Lokale oder interne Hostnamen sind aus Sicherheitsgründen nicht erlaubt.")

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise ValueError(f"Host '{host}' konnte nicht aufgelöst werden.") from e

    for info in infos:
        ip_str = info[4][0]
        ip = ipaddress.ip_address(ip_str)
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("Zugriff auf private oder lokale IP-Adressen ist nicht erlaubt.")

    return parsed.geturl()


def _download_public_url(url: str) -> tuple[str, bytes]:
    norm_url, forced_name = _normalize_google_sheets_url(url.strip())
    def check_target(request: httpx.Request) -> None:
        _validate_public_url(str(request.url))

    chunks: list[bytes] = []
    total = 0
    with httpx.Client(follow_redirects=True, max_redirects=5, timeout=20.0,
                      event_hooks={"request": [check_target]}) as client:
        with client.stream("GET", norm_url, headers={"User-Agent": "DataChat/3.0"}) as resp:
            if resp.status_code >= 400:
                raise ValueError(f"Download fehlgeschlagen (HTTP {resp.status_code}).")
            content_type = (resp.headers.get("content-type") or "").lower()
            if "text/html" in content_type:
                raise ValueError("Der Link öffnet eine Webseite. Bitte nutze einen öffentlichen Link zur Datei oder Tabelle.")
            for chunk in resp.iter_bytes(chunk_size=65_536):
                total += len(chunk)
                if total > config.MAX_UPLOAD_BYTES:
                    raise ValueError(f"Datei überschreitet das Limit von {config.MAX_UPLOAD_MB} MB.")
                chunks.append(chunk)

    raw = b"".join(chunks)
    if not raw:
        raise ValueError("Die geladene URL enthält keine Daten.")

    if forced_name:
        fname = forced_name
    else:
        url_path = Path(resp.url.path).name
        if Path(url_path).suffix.lower() not in ALLOWED_EXTENSIONS:
            url_path = Path(urlparse(norm_url).path).name
        ext = Path(url_path).suffix.lower()
        if ext in ALLOWED_EXTENSIONS:
            fname = url_path
        elif "ndjson" in content_type:
            fname = (Path(url_path).stem or "web_daten") + ".ndjson"
        elif "json" in content_type:
            fname = (Path(url_path).stem or "web_daten") + ".json"
        elif "parquet" in content_type:
            fname = (Path(url_path).stem or "web_daten") + ".parquet"
        else:
            fname = (Path(url_path).stem or "web_daten") + ".csv"

    return fname, raw


def ingest_url_into_session(session_id: str, url: str) -> dict[str, Any]:
    fname, raw = _download_public_url(url)
    return ingest_files_into_session(session_id, [(fname, raw)])


def create_session_from_url(url: str, title: str | None = None) -> dict[str, Any]:
    fname, raw = _download_public_url(url)
    session_title = (title or Path(fname).stem or "Web-Datensatz").strip()[:80]
    meta = create_session(title=session_title)
    try:
        return ingest_files_into_session(meta["session_id"], [(fname, raw)])
    except Exception:
        delete_session(meta["session_id"])
        raise


def create_session_from_database(
    db_type: str,
    connection_string: str,
    *,
    tables: list[str] | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """
    Importiert Tabellen aus einer externen Datenbank (PostgreSQL, MySQL, SQLite-Pfad)
    schreibgeschützt als Snapshot in eine isolierte lokale Session-DuckDB.
    """
    dtype = (db_type or "").strip().lower()
    conn_str = (connection_string or "").strip()
    if dtype not in ("postgres", "mysql", "sqlite"):
        raise ValueError("Unterstützte Datenbanktypen: postgres, mysql, sqlite.")
    if not conn_str:
        raise ValueError("Verbindungsstring darf nicht leer sein.")

    session_title = (title or f"{dtype.upper()}-Datenbank").strip()[:80]
    meta = create_session(title=session_title)
    sid = meta["session_id"]

    try:
        created: list[str] = []
        explicit_fks: list[dict[str, str]] = []
        existing_tables: set[str] = set()

        with open_readwrite(sid) as conn:
            if dtype == "sqlite":
                p = Path(conn_str).expanduser().resolve()
                if not p.is_file():
                    raise ValueError(f"SQLite-Datei nicht gefunden: {p.name}")
                sconn = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
                try:
                    created, explicit_fks = _ingest_sqlite_connection(conn, sconn, existing_tables)
                finally:
                    sconn.close()
            else:
                # DuckDB Native Federation (READ_ONLY) -> lokaler Snapshot
                escaped = conn_str.replace("'", "''")
                conn.execute(f"ATTACH '{escaped}' AS _ext_src (TYPE {dtype}, READ_ONLY)")
                try:
                    schema_filter = "table_schema = 'public'" if dtype == "postgres" else "table_schema NOT IN ('information_schema', 'mysql', 'performance_schema', 'sys')"
                    rows = conn.execute(
                        f"SELECT table_schema, table_name FROM information_schema.tables "
                        f"WHERE table_catalog = '_ext_src' AND {schema_filter} "
                        f"AND table_type IN ('BASE TABLE', 'VIEW') ORDER BY table_name"
                    ).fetchall()
                    if not rows:
                        raise ValueError("Keine lesbaren Tabellen in der verbundenen Datenbank gefunden.")

                    requested = {t.strip().lower() for t in (tables or []) if t.strip()}
                    if requested - {name.lower() for _, name in rows}:
                        raise ValueError("Mindestens eine ausgewählte Tabelle fehlt. Bitte prüfe die Namen.")
                    if sum(1 for _, name in rows if not requested or name.lower() in requested) > 30:
                        raise ValueError("Bitte wähle höchstens 30 Tabellen für den Import aus.")
                    for sch, raw_tbl in rows:
                        if requested and raw_tbl.lower() not in requested:
                            continue
                        norm_tbl = _unique_name(sanitize_identifier(raw_tbl, "tabelle"), existing_tables)
                        source = '.'.join('"' + part.replace('"', '""') + '"' for part in (sch, raw_tbl))
                        count = conn.execute(
                            f'CREATE TABLE "{norm_tbl}" AS SELECT * FROM _ext_src.{source} LIMIT 500001'
                        ).fetchone()[0]
                        if count > 500000:
                            raise ValueError(f"{norm_tbl} hat mehr als 500.000 Zeilen. Bitte als Datei importieren oder eine kleinere Ansicht wählen.")
                        _normalize_duckdb_table_columns(conn, norm_tbl)
                        created.append(norm_tbl)
                    if not created:
                        raise ValueError("Keine der angegebenen Tabellen gefunden.")
                finally:
                    try:
                        conn.execute("DETACH _ext_src")
                    except Exception:
                        pass

        profiled = profile_database(sid, explicit_fks=explicit_fks)
        meta["files"] = [
            {
                "filename": f"{dtype}://snapshot",
                "size_bytes": 0,
                "tables": created,
            }
        ]
        meta["table_names"] = profiled["table_names"]
        meta["table_count"] = profiled["table_count"]
        meta["row_count"] = profiled["row_count"]
        meta["profile"] = profiled["profile"]
        meta["data_health"] = profiled["data_health"]
        meta["schema_prompt"] = profiled["schema_prompt"]
        meta["starter_questions"] = profiled["starter_questions"]
        save_meta(sid, meta)
        return meta
    except Exception:
        delete_session(sid)
        raise


def create_demo_session() -> dict[str, Any]:
    """Erzeugt eine sofort testbare Demo-Session (Nordlicht Handel GmbH, 4 verknüpfte Tabellen)."""
    rng = random.Random(42)

    regionen = ["Nord", "Süd", "West", "Ost", "Österreich", "Schweiz"]
    segmente = ["Privat", "KMU", "Enterprise"]
    staedte = {
        "Nord": ["Hamburg", "Bremen", "Hannover"],
        "Süd": ["München", "Stuttgart", "Nürnberg"],
        "West": ["Köln", "Düsseldorf", "Frankfurt"],
        "Ost": ["Berlin", "Leipzig", "Dresden"],
        "Österreich": ["Wien", "Graz", "Linz"],
        "Schweiz": ["Zürich", "Basel", "Bern"],
    }

    kunden_rows = []
    for kid in range(1, 81):
        reg = rng.choice(regionen)
        seg = rng.choices(segmente, weights=[50, 35, 15])[0]
        stadt = rng.choice(staedte[reg])
        reg_datum = date(2023, 1, 1) + timedelta(days=rng.randint(0, 900))
        prefix = "Firma " if seg != "Privat" else ""
        kunden_rows.append(
            {
                "id": kid,
                "kundenname": f"{prefix}Kunde {kid:03d}",
                "segment": seg,
                "region": reg,
                "stadt": stadt,
                "registriert_am": reg_datum,
            }
        )

    produkt_katalog = [
        ("Laptop Pro 14", "Elektronik", 820.0, 1299.0),
        ("Laptop Air 13", "Elektronik", 610.0, 999.0),
        ("Monitor UltraWide 34", "Elektronik", 310.0, 549.0),
        ("USB-C Dock Studio", "Elektronik", 78.0, 169.0),
        ("Noise-Cancelling Headset", "Audio", 95.0, 229.0),
        ("Konferenz-Lautsprecher", "Audio", 62.0, 149.0),
        ("Studio Mikrofon USB", "Audio", 55.0, 139.0),
        ("Bluetooth Earbuds XR-7", "Audio", 42.0, 119.0),  # Bewusst hohe Retourenquote!
        ("Ergonomischer Bürostuhl", "Büro", 190.0, 429.0),
        ("Stehschreibtisch Elektrisch", "Büro", 260.0, 589.0),
        ("Monitorarm Dual", "Büro", 38.0, 89.0),
        ("LED Schreibtischlampe", "Büro", 22.0, 59.0),
        ("Mechanische Tastatur", "Zubehör", 48.0, 129.0),
        ("Vertikale Funkmaus", "Zubehör", 24.0, 69.0),
        ("Webcam 4K Pro", "Zubehör", 65.0, 159.0),
        ("Laptop-Rucksack Tech", "Zubehör", 29.0, 79.0),
        ("SSD Extern 2TB", "Speicher", 88.0, 169.0),
        ("NAS 4-Bay Gehäuse", "Speicher", 240.0, 449.0),
        ("USB-Stick 256GB", "Speicher", 11.0, 29.0),
        ("Cloud-Backup Lizenz 1J", "Software", 12.0, 79.0),
        ("Analytics Suite Pro 1J", "Software", 25.0, 249.0),
        ("Security Shield Team 1J", "Software", 18.0, 149.0),
    ]
    produkte_rows = [
        {
            "id": idx + 1,
            "produktname": name,
            "kategorie": kat,
            "einkaufspreis": ek,
            "listenpreis": vk,
            "lagerbestand": rng.randint(8, 220),
        }
        for idx, (name, kat, ek, vk) in enumerate(produkt_katalog)
    ]

    kanaele = ["Webshop", "B2B-Direkt", "Marktplatz"]
    bestellungen_rows = []
    positionen_rows = []
    pos_id = 1

    start_day = date(2024, 1, 1)
    total_days = (date(2026, 11, 30) - start_day).days

    for oid in range(1, 421):
        kunde = rng.choice(kunden_rows)
        # Leichte Q4-Saisonalität
        day_offset = rng.randint(0, total_days)
        order_date = start_day + timedelta(days=day_offset)
        if order_date.month in (1, 2) and rng.random() < 0.25:
            order_date = date(order_date.year, rng.choice([10, 11, 12]), rng.randint(1, 28))
            if order_date > date(2026, 11, 30):
                order_date = date(2026, 11, rng.randint(1, 28))

        kanal = "B2B-Direkt" if kunde["segment"] == "Enterprise" and rng.random() < 0.7 else rng.choice(kanaele)
        n_items = rng.randint(1, 4)
        chosen_prods = rng.sample(produkte_rows, k=n_items)

        has_xr7 = any(p["produktname"] == "Bluetooth Earbuds XR-7" for p in chosen_prods)
        if has_xr7 and rng.random() < 0.34:
            status = "retourniert"
        else:
            status = rng.choices(["abgeschlossen", "retourniert", "storniert"], weights=[84, 10, 6])[0]

        liefertage = rng.randint(1, 7) if status != "storniert" else None
        versandkosten = 0.0 if kunde["segment"] == "Enterprise" else rng.choice([0.0, 4.9, 6.9, 9.9])

        bestellungen_rows.append(
            {
                "id": oid,
                "kunden_id": kunde["id"],
                "bestelldatum": order_date,
                "status": status,
                "vertriebskanal": kanal,
                "versandkosten": versandkosten,
                "liefertage": liefertage,
            }
        )

        for prod in chosen_prods:
            menge = rng.randint(2, 12) if kunde["segment"] == "Enterprise" else rng.randint(1, 4)
            rabatt = rng.choices([0.0, 0.05, 0.10, 0.15], weights=[55, 20, 18, 7])[0]
            positionen_rows.append(
                {
                    "id": pos_id,
                    "bestellung_id": oid,
                    "produkt_id": prod["id"],
                    "menge": menge,
                    "einzelpreis": prod["listenpreis"],
                    "rabatt_anteil": rabatt,
                }
            )
            pos_id += 1

    meta = create_session(title="Nordlicht Handel (Demo)")
    sid = meta["session_id"]
    with open_readwrite(sid) as conn:
        _register_dataframe(conn, "kunden", pd.DataFrame(kunden_rows))
        _register_dataframe(conn, "produkte", pd.DataFrame(produkte_rows))
        _register_dataframe(conn, "bestellungen", pd.DataFrame(bestellungen_rows))
        _register_dataframe(conn, "bestellpositionen", pd.DataFrame(positionen_rows))

    explicit_fks = [
        {"from_table": "bestellungen", "from_column": "kunden_id", "to_table": "kunden", "to_column": "id", "source": "foreign_key"},
        {"from_table": "bestellpositionen", "from_column": "bestellung_id", "to_table": "bestellungen", "to_column": "id", "source": "foreign_key"},
        {"from_table": "bestellpositionen", "from_column": "produkt_id", "to_table": "produkte", "to_column": "id", "source": "foreign_key"},
    ]
    profiled = profile_database(sid, explicit_fks=explicit_fks)
    meta["files"] = [
        {
            "filename": "nordlicht_handel_demo.duckdb",
            "size_bytes": 0,
            "tables": profiled["table_names"],
        }
    ]
    meta["table_names"] = profiled["table_names"]
    meta["table_count"] = profiled["table_count"]
    meta["row_count"] = profiled["row_count"]
    meta["profile"] = profiled["profile"]
    meta["data_health"] = profiled["data_health"]
    meta["schema_prompt"] = profiled["schema_prompt"]
    meta["semantic_context"] = DEMO_RULE
    meta["starter_questions"] = [
        "Wie hat sich der monatliche Netto-Umsatz entwickelt und wie sieht die 3-Monats-Prognose aus?",
        "Welche Produktkategorien erzielen den höchsten Umsatz und die beste Marge?",
        "Welches Produkt hat die höchste Retourenquote und ist der Unterschied statistisch signifikant?",
        "Vergleiche den Netto-Umsatz nach Region und Kundensegment.",
    ]
    save_meta(sid, meta)
    return meta
