"""
AST-Validierung und isolierte Subprozess-Ausführung für Python-Datenanalysen (Forecasts, Statistik, ML).
Kein Netzwerk, kein Dateisystem-Schreibzugriff, keine Env-Secrets, harter Timeout.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import config
from services.sandbox_policy import attribute_blocked, import_allowed
from services.storage import db_path

_WORKER_SCRIPT = Path(__file__).resolve().parent / "python_worker.py"


_FORBIDDEN_CALLS = {
    "open",
    "exec",
    "eval",
    "compile",
    "__import__",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "dir",
    "breakpoint",
    "input",
    "exit",
    "quit",
}


@dataclass
class PythonExecutionResult:
    code: str
    columns: list[str]
    rows: list[list[Any]]
    total_rows: int
    truncated: bool
    duration_ms: int
    metrics: dict[str, Any] | None = None
    stat_test: dict[str, Any] | None = None
    stdout: str = ""
    queries: list[str] = field(default_factory=list)
    error: str | None = None


def validate_python_code(code: str) -> str:
    """Statischer AST-Security-Check: blockt unsichere Imports, Builtins und Dunder-Zugriffe."""
    cleaned = (code or "").strip()
    if not cleaned:
        raise ValueError("Python-Code darf nicht leer sein.")
    if len(cleaned) > 12_000:
        raise ValueError("Python-Skript ist zu lang (max. 12.000 Zeichen).")

    try:
        tree = ast.parse(cleaned, mode="exec")
    except SyntaxError as e:
        raise ValueError(f"Python-Syntaxfehler in Zeile {e.lineno}: {e.msg}") from e

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mod = alias.name
                if not import_allowed(mod):
                    raise ValueError(f"Import '{mod}' ist in der Analyse-Sandbox nicht erlaubt.")
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0 or not node.module:
                raise ValueError("Relative Imports sind in der Sandbox nicht erlaubt.")
            mod = node.module
            if not import_allowed(mod) or any(attribute_blocked(a.name) for a in node.names):
                raise ValueError(f"Import aus '{mod}' ist in der Analyse-Sandbox nicht erlaubt.")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                raise ValueError(f"Zugriff auf internes Attribut '{node.attr}' ist nicht erlaubt.")
            if attribute_blocked(node.attr):
                raise ValueError(f"'{node.attr}' ist in der Analyse-Sandbox nicht erlaubt (kein Datei-, Netzwerk- oder Prozesszugriff).")
        elif isinstance(node, ast.Name):
            if node.id.startswith("__") and node.id.endswith("__"):
                raise ValueError(f"Zugriff auf '{node.id}' ist nicht erlaubt.")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
                raise ValueError(f"Funktion '{node.func.id}()' ist in der Analyse-Sandbox nicht erlaubt.")

    return cleaned


def _sanitized_env() -> dict[str, str]:
    """Minimale Prozessumgebung ohne API-Keys oder sonstige Secrets."""
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "PYTHONPATH")
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def execute_safe_python(
    session_id: str,
    code: str,
    *,
    max_rows: int = config.MAX_TABLE_ROWS,
    timeout_s: float = config.PYTHON_TIMEOUT_SECONDS,
) -> PythonExecutionResult:
    """Validiert Python-Code per AST und führt ihn isoliert in einem Read-Only-Subprozess aus."""
    t0 = time.perf_counter()
    try:
        clean_code = validate_python_code(code)
    except ValueError as e:
        return PythonExecutionResult(
            code=code,
            columns=[],
            rows=[],
            total_rows=0,
            truncated=False,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            error=str(e),
        )

    session_db = db_path(session_id)
    if not session_db.is_file():
        return PythonExecutionResult(
            code=clean_code,
            columns=[],
            rows=[],
            total_rows=0,
            truncated=False,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            error="Session-Datenbank nicht gefunden.",
        )

    payload = json.dumps(
        {
            "db_path": str(session_db),
            "code": clean_code,
            "max_rows": max_rows,
            "deny_roots": [str(config.BACKEND_DIR), str(config.DATA_DIR), str(config.DATA_DIR.parent),
                           str(config.PROJECT_ROOT / ".env")],
        },
        ensure_ascii=False,
    )

    try:
        proc = subprocess.run(
            [sys.executable, str(_WORKER_SCRIPT)],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_s,
            env=_sanitized_env(),
        )
    except subprocess.TimeoutExpired:
        return PythonExecutionResult(
            code=clean_code,
            columns=[],
            rows=[],
            total_rows=0,
            truncated=False,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            error=f"Python-Analyse hat das Zeitlimit von {timeout_s:.0f} Sekunden überschritten.",
        )
    except Exception as e:
        return PythonExecutionResult(
            code=clean_code,
            columns=[],
            rows=[],
            total_rows=0,
            truncated=False,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            error=f"Sandbox-Start fehlgeschlagen: {e}",
        )

    duration_ms = int((time.perf_counter() - t0) * 1000)
    if not proc.stdout.strip():
        err_msg = proc.stderr.strip()[-500:] or f"Worker beendet mit Code {proc.returncode}"
        return PythonExecutionResult(
            code=clean_code,
            columns=[],
            rows=[],
            total_rows=0,
            truncated=False,
            duration_ms=duration_ms,
            error=err_msg,
        )

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return PythonExecutionResult(
            code=clean_code,
            columns=[],
            rows=[],
            total_rows=0,
            truncated=False,
            duration_ms=duration_ms,
            error=f"Ungültige Sandbox-Antwort: {proc.stdout[:200]}",
        )

    return PythonExecutionResult(
        code=clean_code,
        columns=data.get("columns", []),
        rows=data.get("rows", []),
        total_rows=int(data.get("total_rows", 0)),
        truncated=bool(data.get("truncated", False)),
        duration_ms=duration_ms,
        metrics=data.get("metrics"),
        stat_test=data.get("test") if isinstance(data.get("test"), dict) else None,
        stdout=data.get("stdout", ""),
        queries=data.get("queries", []),
        error=data.get("error"),
    )
