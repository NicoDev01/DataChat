"""Vergleichsgruppe für den Prüfsatz: ein allgemeiner Agent mit SQL-Zugriff, ohne DataChat-Zusätze.

So arbeitet ein allgemeiner Agent wie Claude Code oder ChatGPT mit Datenbankzugriff: Er sieht Tabellen, Spalten und
Zeilenzahlen, darf beliebig viele lesende SQL-Abfragen stellen und schreibt dann eine Antwort. Es fehlen alles, was
DataChat ausmacht: Spaltenprofil mit Beispielwerten, Datenqualitätshinweise, Prüfhinweise zu SQL-Ergebnissen,
Statistik-Werkzeuge, Python, Belegprüfung und die Rechenregeln im Systemprompt.

Gleich bleiben: Modell, Datenbank, SQL-Wächter, Fachregeln des Nutzers und die Bitte um eine direkte erste Zeile
(sonst würde der Vergleich die Form statt des Inhalts messen).
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

import config
from services.agent import _add_usage, _stream_openai_compat_turn
from services.sql_guard import execute_safe_sql
from services.storage import open_readonly

MAX_STEPS = 10
MAX_ROWS = 50

_TOOL = {
    "type": "function",
    "name": "run_sql",
    "description": "Führt eine lesende DuckDB-Abfrage (SELECT/WITH) aus und gibt bis zu 50 Zeilen zurück.",
    "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]},
}


def _schema(session_id: str) -> str:
    lines = []
    with open_readonly(session_id) as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY 1").fetchall()]
        for t in tables:
            cols = conn.execute(
                "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = ? "
                "ORDER BY ordinal_position", [t]).fetchall()
            rows = conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
            lines.append(f"- {t} ({rows} Zeilen): " + ", ".join(f"{c} {d}" for c, d in cols))
    return "\n".join(lines)


def _system(session_id: str, meta: dict[str, Any]) -> str:
    rules = (meta.get("semantic_context") or "").strip()
    return (
        "Du bist ein Datenanalyst mit Lesezugriff auf eine DuckDB-Datenbank. Beantworte die Frage des Nutzers "
        "auf Deutsch anhand der Daten. Nutze das Werkzeug run_sql so oft wie nötig.\n"
        "Die erste Zeile deiner Antwort ist die direkte Antwort als ganzer Satz. Danach kurze Stichpunkte.\n\n"
        f"TABELLEN:\n{_schema(session_id)}\n"
        + (f"\nFACHREGELN DES NUTZERS:\n{rules}\n" if rules else "")
    )


def run_baseline(session_id: str, meta: dict[str, Any], question: str, *, mode: str = "fast",
                 history: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """Gleiche Rückgabeform wie services.agent.run_analysis, soweit der Prüfsatz sie braucht."""
    settings = config.get_llm_settings()
    model = settings["deep_model"] if mode == "deep" else settings["fast_model"]
    messages: list[dict[str, Any]] = [{"role": "system", "content": _system(session_id, meta)}]
    for turn in history or []:
        messages += [{"role": "user", "content": turn["question"]}, {"role": "assistant", "content": turn["answer"]}]
    messages.append({"role": "user", "content": question})
    stats: dict[str, Any] = {"requests": 0, "prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0, "cost": 0.0}
    steps: list[dict[str, Any]] = []
    answer, error = "", None
    started = time.perf_counter()
    try:
        for hop in range(MAX_STEPS + 1):
            calls, text = [], ""
            stats["requests"] += 1
            for kind, payload in _stream_openai_compat_turn(
                    base_url=settings["openai_base_url"], api_key=settings["openai_api_key"], model=model,
                    messages=messages, tools=[] if hop == MAX_STEPS else [_TOOL]):
                if kind == "usage":
                    _add_usage(stats, payload)
                elif kind == "turn_end":
                    _, calls, text = payload
            if not calls:
                answer = text.strip()
                break
            messages.append({"role": "assistant", "content": text or None, "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)}}
                for c in calls]})
            for c in calls:
                sql = str(c["arguments"].get("sql") or "")
                res = execute_safe_sql(session_id, sql, max_rows=MAX_ROWS)
                out = ({"error": res.error} if res.error else
                       {"columns": res.columns, "rows": res.rows, "total_rows": res.total_rows})
                steps.append({"tool": "run_sql", "sql": sql, "ok": not res.error})
                messages.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": json.dumps(out, ensure_ascii=False, default=str)[:12000]})
    except Exception as exc:  # Anbieterfehler zählt als nicht bestanden
        error = str(exc)[:300]
    return {"id": str(uuid.uuid4()), "question": question, "model": f"baseline:{model}", "success": bool(answer),
            "error": error, "answer": answer or error or "", "steps": steps, "artifacts": [],
            "usage": {**stats, "total_ms": int((time.perf_counter() - started) * 1000)}}
