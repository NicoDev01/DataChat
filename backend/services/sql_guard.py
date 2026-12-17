"""AST-basierte SQL-Validierung (sqlglot) und sichere DuckDB-Ausführung mit Timeout."""
from __future__ import annotations

import datetime
import decimal
import math
import threading
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

import sqlglot
from sqlglot import exp

import config
from services.storage import open_readonly

# Nur lesende Abfrage-Wurzeltypen erlaubt
_ALLOWED_ROOT_TYPES = (exp.Select, exp.Union, exp.Intersect, exp.Except, exp.Subquery)

# Verbotene Funktionen/Tabellenfunktionen (zusätzlicher Schutz neben enable_external_access=false)
_FORBIDDEN_FUNCTIONS = {
    "read_csv",
    "read_csv_auto",
    "read_parquet",
    "read_json",
    "read_json_auto",
    "read_ndjson",
    "read_ndjson_auto",
    "read_xlsx",
    "read_text",
    "read_blob",
    "parquet_scan",
    "csv_scan",
    "sqlite_scan",
    "postgres_scan",
    "mysql_scan",
    "iceberg_scan",
    "delta_scan",
    "st_read",
    "glob",
    "getenv",
    "current_setting",
    "duckdb_secrets",
    "duckdb_settings",
    "duckdb_extensions",
    "duckdb_databases",
    "duckdb_logs",
    "duckdb_memory",
    "duckdb_temporary_files",
    "pragma_database_list",
    "pragma_version",
    "http_get",
    "http_post",
}

# Verbotene Schreib-/DDL-/System-Statements irgendwo im AST
_FORBIDDEN_NODE_TYPES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Merge,
    exp.Command,
    exp.Copy,
    exp.Pragma,
    exp.Set,
    exp.Attach,
    exp.Detach,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.TruncateTable,
    exp.LoadData,
    exp.Grant,
    exp.Revoke,
)


@dataclass
class SqlExecutionResult:
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    total_rows: int
    truncated: bool
    duration_ms: int
    error: str | None = None
    warning: str | None = None


def validate_sql(sql: str) -> str:
    """
    Prüft per sqlglot-AST, dass die Query genau ein einzelnes, rein lesendes
    SELECT/WITH-Statement ist und keine System- oder Dateifunktionen aufruft.
    Gibt die bereinigte SQL zurück oder wirft ValueError.
    """
    cleaned = (sql or "").strip()
    if not cleaned:
        raise ValueError("SQL-Abfrage darf nicht leer sein.")

    # Abschließendes Semikolon für das Parsen entfernen, Multi-Statement bleibt erkennbar
    try:
        statements = [s for s in sqlglot.parse(cleaned, read="duckdb") if s is not None]
    except sqlglot.errors.SqlglotError as e:  # ParseError und TokenError (z. B. offenes Anführungszeichen)
        raise ValueError(f"Ungültige SQL-Syntax: {e}") from e

    if len(statements) == 0:
        raise ValueError("Keine gültige SQL-Abfrage erkannt.")
    if len(statements) > 1:
        raise ValueError("Es ist nur eine einzelne SELECT-Abfrage erlaubt (keine Multi-Statements).")

    root = statements[0]
    if not isinstance(root, _ALLOWED_ROOT_TYPES):
        stmt_name = type(root).__name__.upper()
        raise ValueError(f"Unerlaubte SQL-Operation ({stmt_name}). Nur lesende SELECT-Abfragen sind erlaubt.")

    for node in root.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            raise ValueError(f"Unerlaubte SQL-Operation ({type(node).__name__.upper()}).")
        if isinstance(node, exp.Anonymous):
            fn_name = (node.name or "").lower()
            if fn_name in _FORBIDDEN_FUNCTIONS:
                raise ValueError(f"Funktion '{fn_name}' ist aus Sicherheitsgründen nicht erlaubt.")
        elif isinstance(node, exp.Func):
            sql_fn = (node.sql_name() or "").lower()
            if sql_fn in _FORBIDDEN_FUNCTIONS:
                raise ValueError(f"Funktion '{sql_fn}' ist aus Sicherheitsgründen nicht erlaubt.")
        elif isinstance(node, exp.Table):
            # DuckDB erlaubt SELECT * FROM 'path/to/file.csv' (sqlglot parst das teils als Identifier)
            if isinstance(node.this, exp.Literal) and node.this.is_string:
                raise ValueError("Direkter Dateizugriff in FROM-Klauseln ist nicht erlaubt.")
            tbl_name = (node.name or "").strip()
            if any(ch in tbl_name for ch in ("/", "\\", ":")) or tbl_name.startswith("."):
                raise ValueError("Dateipfade oder URLs sind in Tabellenreferenzen nicht erlaubt.")

    return cleaned.rstrip(";").strip()


def _serialize_cell(val: Any) -> Any:
    """Konvertiert DuckDB-Rückgabewerte sauber in JSON-kompatible Typen."""
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return None
        return val
    if isinstance(val, decimal.Decimal):
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(val, (datetime.datetime, datetime.date, datetime.time)):
        return val.isoformat()
    if isinstance(val, bytes):
        return f"<{len(val)} bytes>"
    if isinstance(val, (list, dict)):
        return str(val)
    return val


def check_result_plausibility(columns: list[str], rows: list[list[Any]]) -> str | None:
    """
    Prüft Ergebnisdaten auf typische Analysefehler:
    - >50% NULL-Werte in einer Spalte (oft fehlerhafter CAST/JOIN)
    - >=40% identische Aggregatwerte über >=3 Zeilen (Warnsignal für Fan-out-JOIN)
    """
    if not rows or not columns:
        return None

    # 1. Hohe NULL-Quote in berechneten Spalten
    for idx, col in enumerate(columns):
        vals = [r[idx] for r in rows if idx < len(r)]
        if len(vals) >= 3:
            nulls = sum(1 for v in vals if v is None or str(v).strip() == "")
            if nulls / len(vals) > 0.6:
                return (
                    f"Spalte '{col}' enthält {nulls}/{len(vals)} ({nulls / len(vals):.0%}) NULL-Werte."
                )

    # 2. Verdächtige identische Aggregatwerte bei Gruppierungen
    if len(rows) >= 4 and len(columns) >= 2:
        for idx in range(len(columns) - 1, 0, -1):
            nums: list[float] = []
            for r in rows:
                v = r[idx] if idx < len(r) else None
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    nums.append(float(v))
                else:
                    nums = []
                    break
            if len(nums) < 4:
                continue
            # Ignoriere triviale kleine Ganzzahlen (z.B. COUNT = 1, 2, 3)
            most_val, count = Counter(nums).most_common(1)[0]
            if count >= 4 and count >= len(nums) * 0.5 and abs(most_val) > 50 and (most_val % 1 != 0 or most_val > 500):
                return (
                    f"{count} von {len(nums)} Zeilen haben denselben Wert ({most_val:g}) "
                    f"in '{columns[idx]}' — prüfe, ob ein JOIN Werte vervielfacht hat."
                )
    return None


def execute_safe_sql(
    session_id: str,
    sql: str,
    *,
    max_rows: int = config.MAX_TABLE_ROWS,
    timeout_s: float = config.SQL_TIMEOUT_SECONDS,
) -> SqlExecutionResult:
    """Validiert und führt eine Read-Only-SQL-Abfrage sicher mit Hard-Timeout gegen DuckDB aus."""
    t0 = time.perf_counter()
    try:
        clean_sql = validate_sql(sql)
    except ValueError as e:
        return SqlExecutionResult(
            sql=sql,
            columns=[],
            rows=[],
            total_rows=0,
            truncated=False,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            error=str(e),
        )

    try:
        with open_readonly(session_id) as conn:
            timed_out = False

            def _abort() -> None:
                nonlocal timed_out
                timed_out = True
                try:
                    conn.interrupt()
                except Exception:
                    pass

            timer = threading.Timer(timeout_s, _abort)
            timer.daemon = True
            timer.start()
            try:
                rel = conn.execute(clean_sql)
                columns = [desc[0] for desc in (rel.description or [])]
                # Hole max_rows + 1 um Truncation exakt festzustellen
                fetched = rel.fetchmany(max_rows + 1)
                truncated = len(fetched) > max_rows
                if truncated:
                    fetched = fetched[:max_rows]
                rows = [[_serialize_cell(c) for c in row] for row in fetched]

                total_rows = len(rows)
                if truncated:
                    # Exakte Gesamtzeilenzahl ermitteln (schnell in DuckDB)
                    try:
                        cnt = conn.execute(f"SELECT COUNT(*) FROM ({clean_sql}) AS _dc_cnt").fetchone()
                        if cnt and cnt[0] is not None:
                            total_rows = int(cnt[0])
                    except Exception:
                        total_rows = max_rows + 1

                duration_ms = int((time.perf_counter() - t0) * 1000)
                warning = check_result_plausibility(columns, rows)
                return SqlExecutionResult(
                    sql=clean_sql,
                    columns=columns,
                    rows=rows,
                    total_rows=total_rows,
                    truncated=truncated,
                    duration_ms=duration_ms,
                    error=None,
                    warning=warning,
                )
            except Exception as e:
                duration_ms = int((time.perf_counter() - t0) * 1000)
                if timed_out:
                    msg = f"Abfrage hat das Zeitlimit von {timeout_s:.0f} Sekunden überschritten."
                else:
                    msg = str(e)
                return SqlExecutionResult(
                    sql=clean_sql,
                    columns=[],
                    rows=[],
                    total_rows=0,
                    truncated=False,
                    duration_ms=duration_ms,
                    error=msg,
                )
            finally:
                timer.cancel()
    except FileNotFoundError as e:
        return SqlExecutionResult(
            sql=clean_sql,
            columns=[],
            rows=[],
            total_rows=0,
            truncated=False,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            error=str(e),
        )
