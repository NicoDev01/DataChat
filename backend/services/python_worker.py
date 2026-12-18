"""
Isolierter Subprozess-Worker für sichere Python-Datenanalysen (Forecasting, Statistik, Korrelation, Clustering).
Wird ausschließlich von services/python_sandbox.py über stdin/stdout-JSON gestartet.
"""
from __future__ import annotations

import builtins
import datetime
import io
import json
import math
import statistics
import sys
import traceback
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

# Stelle sicher, dass backend/ im sys.path liegt (für sql_guard)
_BACKEND_DIR = str(Path(__file__).resolve().parent.parent)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

import duckdb
import numpy as np
import pandas as pd
from scipy import stats as scipy_stats

from services import stat_tools
from services.sandbox_policy import import_allowed, install_runtime_guard
from services.sql_guard import validate_sql


_SAFE_BUILTINS = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "frozenset": frozenset,
    "int": int,
    "isinstance": isinstance,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "pow": pow,
    "print": print,
    "range": range,
    "reversed": reversed,
    "round": round,
    "set": set,
    "slice": slice,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "Exception": Exception,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "ZeroDivisionError": ZeroDivisionError,
}


def _safe_import(name: str, globals_=None, locals_=None, fromlist=(), level=0):
    if level != 0:
        raise ImportError("Relative Imports sind in der Sandbox nicht erlaubt.")
    if not import_allowed(name):
        raise ImportError(f"Import '{name}' ist in der Analyse-Sandbox nicht erlaubt.")
    return builtins.__import__(name, globals_, locals_, fromlist, level)


def _clean_value(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, (bool, np.bool_)):
        return bool(val)
    if isinstance(val, (int, np.integer)):
        return int(val)
    if isinstance(val, (float, np.floating)):
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else round(f, 6)
    if isinstance(val, (pd.Timestamp, datetime.datetime, datetime.date)):
        return val.isoformat()[:19]
    if pd.isna(val):
        return None
    return str(val)


def main() -> None:
    payload = json.loads(sys.stdin.read())
    db_file: str = payload["db_path"]
    code: str = payload["code"]
    max_rows: int = int(payload.get("max_rows", 500))

    conn = duckdb.connect(db_file, read_only=True)
    conn.execute("SET enable_external_access = false")
    # Ab hier keine Dateien außerhalb der Python-Installation, kein Netzwerk, keine Prozesse.
    install_runtime_guard(payload.get("deny_roots") or [])

    executed_queries: list[str] = []

    def query(sql: str) -> pd.DataFrame:
        clean_sql = validate_sql(sql)
        executed_queries.append(clean_sql)
        rel = conn.execute(clean_sql)
        cols = [d[0] for d in (rel.description or [])]
        rows = rel.fetchmany(50_001)
        if len(rows) > 50_000:
            raise ValueError(
                "Die Abfrage liefert mehr als 50.000 Zeilen. Fasse zuerst alle relevanten Zeilen "
                "in SQL zusammen und übergib dann die Ergebnisse an Python. "
                "Ein einfaches LIMIT würde die Auswertung verfälschen."
            )
        return pd.DataFrame(rows, columns=cols)

    safe_builtins = dict(_SAFE_BUILTINS)
    safe_builtins["__import__"] = _safe_import

    env: dict[str, Any] = {
        "__builtins__": safe_builtins,
        "query": query,
        "pd": pd,
        "np": np,
        "stats": scipy_stats,
        "math": math,
        "statistics": statistics,
        "datetime": datetime,
        "result_df": None,
        "result_metrics": None,
        "result_test": None,
        "compare_groups": stat_tools.compare_groups,
        "compare_shares": stat_tools.compare_shares,
        "decompose_change": stat_tools.decompose_change,
        "compare_periods": stat_tools.compare_periods,
    }

    stdout_buf = io.StringIO()
    try:
        with redirect_stdout(stdout_buf):
            exec(compile(code, "<datachat_analysis>", "exec"), env, env)

        columns: list[str] = []
        rows: list[list[Any]] = []
        total_rows = 0
        truncated = False

        res_df = env.get("result_df")
        res_metrics = env.get("result_metrics")

        if isinstance(res_df, pd.Series):
            res_df = res_df.reset_index()

        if isinstance(res_df, pd.DataFrame) and len(res_df.columns) > 0:
            # Wenn ein sinnvoller benannter Index existiert (z. B. Korrelationsmatrix), als erste Spalte übernehmen
            if not isinstance(res_df.index, pd.RangeIndex):
                res_df = res_df.reset_index()
            total_rows = len(res_df)
            truncated = total_rows > max_rows
            subset = res_df.head(max_rows)
            columns = [str(c) for c in subset.columns]
            rows = [[_clean_value(cell) for cell in rec] for rec in subset.itertuples(index=False, name=None)]
        elif isinstance(res_metrics, dict) and res_metrics:
            columns = [str(k) for k in res_metrics.keys()]
            rows = [[_clean_value(v) for v in res_metrics.values()]]
            total_rows = 1

        clean_metrics = (
            {str(k): _clean_value(v) for k, v in res_metrics.items()}
            if isinstance(res_metrics, dict)
            else None
        )

        res_test = env.get("result_test")
        out = {
            "test": json.loads(json.dumps(res_test, default=_clean_value)) if isinstance(res_test, dict) else None,
            "ok": True,
            "columns": columns,
            "rows": rows,
            "total_rows": total_rows,
            "truncated": truncated,
            "metrics": clean_metrics,
            "stdout": stdout_buf.getvalue()[:4000],
            "queries": executed_queries,
            "error": None,
        }
    except Exception as e:
        tb_lines = traceback.format_exception_only(type(e), e)
        out = {
            "ok": False,
            "columns": [],
            "rows": [],
            "total_rows": 0,
            "truncated": False,
            "metrics": None,
            "stdout": stdout_buf.getvalue()[:2000],
            "queries": executed_queries,
            "error": "".join(tb_lines).strip(),
        }
    finally:
        try:
            conn.close()
        except Exception:
            pass

    sys.stdout.write(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
