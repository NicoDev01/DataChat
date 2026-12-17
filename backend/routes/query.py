"""Query-, SSE-Streaming-, Direkt-SQL-, Direkt-Python- und Export-Routen."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

import config
from services import chart as chart_service
from services import insights
from services.agent import stream_analysis
from services.python_sandbox import execute_safe_python
from services.sql_guard import execute_safe_sql
from services.storage import append_message, load_meta

router = APIRouter(prefix="/api", tags=["query"])

STALL_MESSAGE = "Die KI antwortet momentan nicht. Versuche den anderen Modus oder nutze „Werte vergleichen“ in der Datenübersicht."


class QueryRequest(BaseModel):
    session_id: str
    question: str
    mode: Literal["fast", "deep"] = "fast"


class DirectSqlRequest(BaseModel):
    sql: str
    save_to_history: bool = False
    label: str | None = None


class DirectPythonRequest(BaseModel):
    code: str
    save_to_history: bool = False
    label: str | None = None


class CompareRequest(BaseModel):
    table: str
    group: str
    metric: str
    method: Literal["sum", "avg", "median", "ratio"]
    denominator: str | None = None
    forecast: bool = False
    filter_column: str | None = None
    filter_value: str | None = None


class ExportRequest(BaseModel):
    sql: str | None = None
    columns: list[str] | None = None
    rows: list[list[Any]] | None = None
    format: Literal["csv", "json"] = "csv"
    filename: str = "datachat_export"


async def _query_meta(req: QueryRequest):
    if not req.question.strip():
        raise HTTPException(400, "Frage darf nicht leer sein.")
    meta = await asyncio.to_thread(load_meta, req.session_id)
    if meta is None:
        raise HTTPException(404, "Analyse nicht gefunden. Bitte Datei erneut hochladen.")
    return meta


# Ausgefallene Modelle: Modell -> (verfügbar ab, Grund). Spart bei Limits und Überlastung die Wartezeit.
_down: dict[str, tuple[float, str]] = {}
_now = time.monotonic


def _pause_seconds(reason: str) -> float:
    if "Kontingent" in reason or "nicht verfügbar" in reason:
        return 6 * 3600
    return 15 * 60 if "Anfragelimit" in reason else 2 * 60


async def _analysis_events(req: QueryRequest, meta: dict):
    """Switch to the fallback model once, only before any answer or computation has started."""
    settings = config.get_llm_settings()
    selected = settings["deep_model" if req.mode == "deep" else "fast_model"]
    fallback = settings.get("fallback_model") or (config.GEMINI_FALLBACK_MODEL if settings["provider"] == "gemini" else "")
    can_switch = bool(fallback and selected != fallback)
    until, reason = _down.get(selected, (0.0, ""))
    start = 1 if can_switch and _now() < until else 0
    began = time.perf_counter()
    for attempt in range(start, 2):
        stream = stream_analysis(req.session_id, meta, req.question.strip(), mode=req.mode,
                                 fallback_model=fallback if attempt else None)
        if attempt:
            yield {"type": "status", "step": "fallback", "detail": f"{selected}: {reason}. Antwort kommt von {fallback}…"}
        waiting = bool(can_switch and not attempt)
        while True:
            # At most one outstanding next(). After timeout the abandoned generator cannot
            # advance to another model call or persist a late response in the session.
            try:
                seconds = (14 if req.mode == "fast" else 22) if waiting else (45 if req.mode == "fast" else 65)
                item = await asyncio.wait_for(asyncio.to_thread(next, stream, None), seconds)
            except TimeoutError:
                item = {"type": "error", "error": STALL_MESSAGE, "unavailable": True,
                        "reason": f"keine Antwort innerhalb von {seconds} s"}
            except Exception:
                item = {"type": "error", "error": "Die Auswertung konnte nicht abgeschlossen werden. Bitte versuche es erneut."}
            if not item:
                return
            if waiting and item.get("unavailable"):
                reason = item.get("reason") or "nicht erreichbar"
                _down[selected] = (_now() + _pause_seconds(reason), reason)
                break
            if item.get("step") != "thinking":
                waiting = False
            if item["type"] == "done":
                msg = item["message"]
                if attempt:
                    msg["fallback_from"], msg["fallback_reason"] = selected, reason
                if isinstance(msg.get("usage"), dict):
                    # Gesamtzeit aus Nutzersicht, inklusive Warten auf ein ausgefallenes Modell.
                    total = int((time.perf_counter() - began) * 1000)
                    msg["usage"]["wait_ms"] = max(total - msg["usage"].get("total_ms", 0), 0)
                    msg["usage"]["total_ms"] = total
                if msg.get("success") or msg.get("sql") or msg.get("python_code"):
                    try:
                        await asyncio.to_thread(append_message, req.session_id, msg)
                    except Exception:
                        msg["warning"] = ((msg.get("warning") or "") + " Antwort konnte nicht gespeichert werden.").strip()
            yield item
            if item["type"] in ("done", "error"):
                return


@router.post("/query")
async def query_sync(req: QueryRequest) -> dict[str, Any]:
    meta = await _query_meta(req)
    async for event in _analysis_events(req, meta):
        if event["type"] == "done":
            return event["message"]
        if event["type"] == "error":
            raise HTTPException(503 if event.get("unavailable") else 400, event["error"])
    raise HTTPException(502, STALL_MESSAGE)


@router.post("/query/stream")
async def query_stream(req: QueryRequest) -> StreamingResponse:
    meta = await _query_meta(req)

    async def _event_generator():
        async for item in _analysis_events(req, meta):
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/sql")
async def run_direct_sql(session_id: str, req: DirectSqlRequest) -> dict[str, Any]:
    meta = await asyncio.to_thread(load_meta, session_id)
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")

    res = await asyncio.to_thread(execute_safe_sql, session_id, req.sql)
    label = req.label.strip() if req.label and req.label.strip() else "Direkte SQL-Abfrage"
    chart_cfg = (
        chart_service.detect(res.columns, res.rows, question=label)
        if res.error is None
        else chart_service.detect([], [])
    )
    artifact = (
        {
            "id": str(uuid.uuid4()),
            "kind": "sql",
            "title": label,
            "sql": res.sql,
            "python_code": None,
            "duration_ms": res.duration_ms,
            "total_rows": res.total_rows,
            "truncated": res.truncated,
            "warning": res.warning,
            "chart": chart_cfg,
            "table": {"columns": res.columns, "rows": res.rows},
        }
        if res.error is None
        else None
    )

    msg: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "question": label,
        "mode": "sql",
        "model": "duckdb",
        "success": res.error is None,
        "error": res.error,
        "warning": res.warning,
        "sql": res.sql,
        "python_code": None,
        "answer": (
            f"SQL erfolgreich ausgeführt: **{res.total_rows:,} Zeile{'n' if res.total_rows != 1 else ''}** "
            f"in {res.duration_ms} ms."
            if res.error is None
            else f"SQL-Fehler: {res.error}"
        ),
        "chart": chart_cfg,
        "table": {"columns": res.columns, "rows": res.rows},
        "artifacts": [artifact] if artifact else [],
        "total_rows": res.total_rows,
        "truncated": res.truncated,
        "duration_ms": res.duration_ms,
        "steps": [
            {
                "tool": "run_sql",
                "summary": label,
                "sql": res.sql,
                "duration_ms": res.duration_ms,
                "row_count": res.total_rows,
                "ok": res.error is None,
                "error": res.error,
            }
        ],
        "followups": [],
        "pinned": False,
    }

    if artifact:
        artifact["insights"] = insights.describe(artifact)
    chart_service.localize_message(msg, meta)
    if req.save_to_history:
        await asyncio.to_thread(append_message, session_id, msg)
    return msg


@router.post("/sessions/{session_id}/compare")
async def compare_groups(session_id: str, req: CompareRequest) -> dict[str, Any]:
    """Vergleich auf einer klar definierten Zeilenebene, ohne Modellaufruf."""
    meta = await asyncio.to_thread(load_meta, session_id)
    if not meta:
        raise HTTPException(404, "Analyse nicht gefunden.")
    table = next((t for t in meta["profile"]["tables"] if t["name"] == req.table), None)
    fields = {c["name"]: c for c in table["columns"]} if table else {}
    metric, group = fields.get(req.metric), fields.get(req.group)
    if not group or not metric or not metric["is_numeric"] or req.group == req.metric:
        raise HTTPException(400, "Bitte wähle eine Gruppe und eine Zahlenspalte aus derselben Tabelle.")
    if req.method in {"sum", "ratio"} and req.metric.endswith("_pct"):
        raise HTTPException(400, "Prozentwerte mit verschiedenen Bezugsgrößen lassen sich nicht addieren.")

    def quote(name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    date_group = group["is_temporal"] and group["type"].startswith(("DATE", "TIMESTAMP"))
    key, value = quote(req.group), quote(req.metric)
    dimension = f"STRFTIME({key}, '%Y-%m')" if date_group else f"CAST({key} AS VARCHAR)"
    method = {"sum": "Summe", "avg": "Durchschnitt", "median": "Median", "ratio": "Quote"}[req.method]
    by = "Monat" if date_group else req.group.replace("_", " ").capitalize()
    metric_label = req.metric.removesuffix("_eur").removesuffix("_pct").replace("_", " ").capitalize()
    label = f"{metric_label} nach {by} ({method})"
    metric_name = req.metric
    aggregate = f"{req.method.upper()}({value})"
    condition = extra = ""
    filter_text = ""
    if req.filter_column:
        if req.filter_column not in fields or req.filter_value is None:
            raise HTTPException(400, "Bitte wähle für den Filter eine Spalte und einen Wert aus dieser Tabelle.")
        literal = "'" + req.filter_value.replace("'", "''") + "'"
        condition = f" AND CAST({quote(req.filter_column)} AS VARCHAR) = {literal}"
        filter_text = f"{req.filter_column} = {req.filter_value}"
        label += f", nur {filter_text}"
    if req.method == "ratio":
        den = req.denominator
        if not den or den in (req.metric, req.group) or not fields.get(den, {}).get("is_numeric") or den.endswith("_pct"):
            raise HTTPException(400, "Bitte wähle eine andere Zahlenspalte als Bezugsgröße.")
        denom = quote(den)
        condition += f" AND isfinite({denom}) AND {denom} > 0"
        aggregate = f"100.0 * SUM({value}) / NULLIF(SUM({denom}), 0)"
        extra = f", SUM({value}) AS zaehler, SUM({denom}) AS bezug"
        metric_name = req.metric + "_pct"
        base_label = den.replace("_", " ").capitalize().replace("Auftraege", "Aufträge")
        label = f"{metric_label} im Verhältnis zu {base_label} nach {by}"
    sql = (
        f"SELECT {dimension} AS gruppe, {aggregate} AS messwert, COUNT(*) AS eintraege{extra}\n"
        f"FROM {quote(req.table)}\nWHERE {key} IS NOT NULL AND {value} IS NOT NULL AND isfinite({value}){condition}\n"
        f"GROUP BY 1 ORDER BY {'1' if date_group else '2 DESC, 1'}"
    )
    msg = await run_direct_sql(session_id, DirectSqlRequest(sql=sql, label=label))
    if not msg["success"]:
        raise HTTPException(400, msg["error"])
    if msg["truncated"]:
        raise HTTPException(400, "Zu viele Gruppen für den Vergleich. Bitte wähle eine andere Spalte.")
    rows = msg["table"]["rows"]
    if len(rows) < 2:
        raise HTTPException(400, "Für einen Vergleich brauchen mindestens zwei Gruppen gültige Werte.")
    if any(row[1] is None for row in rows):
        raise HTTPException(400, "Mindestens ein Ergebnis ist zu groß für den Vergleich.")
    used = sum(row[2] for row in rows)
    high = max(rows, key=lambda row: row[1])
    low = min(rows, key=lambda row: row[1])
    unit = chart_service.explicit_unit(metric_name)
    precision = 2
    while precision < 12 and high[1] != low[1] and round(high[1], precision) == round(low[1], precision):
        precision += 1

    def display(n: float) -> str:
        value = f"{n:,.{precision}f}".rstrip("0").rstrip(".").translate(str.maketrans(",.", ".,"))
        return f"{value} {unit}" if unit else value

    if high[1] == low[1]:
        facts = [("Alle Gruppen gleich", f"{display(high[1])} ({len(rows)} Gruppen)")]
    else:
        facts = [("Höchster Wert", f"{high[0]} ({display(high[1])})"), ("Niedrigster Wert", f"{low[0]} ({display(low[1])})")]
    if req.method == "ratio":
        num = sum(r[3] for r in rows)
        den_sum = sum(r[4] for r in rows)
        facts.insert(0, ("Insgesamt", f"{display(100 * num / den_sum)} ({insights.fmt(num)} von {insights.fmt(den_sum)})"))
    lines = [f"**{facts[0][0]}: {facts[0][1]}**"] + [f"- **{k}:** {v}" for k, v in facts[1:]]
    notes = []
    if used < table["row_count"] and not filter_text:
        notes.append("nur vollständige Paare mit positiver Bezugsgröße" if req.method == "ratio"
                     else "ohne Zeilen mit fehlender Gruppe oder Zahl")
    if req.method == "avg":
        notes.append("jede Zeile zählt gleich")
    if filter_text:
        notes.insert(0, f"Filter: {filter_text}")
    lines.append(f"- **Basis:** {used} von {table['row_count']} Zeilen aus „{req.table}“"
                 + (f" ({', '.join(notes)})" if notes else ""))
    if (meta.get("semantic_context") or "").strip() and not filter_text:
        lines.append("- **Fachregeln:** gelten hier nicht automatisch (bei Bedarf Filter setzen)")
    msg["answer"] = "\n".join(lines)
    # Die Gruppengröße ist eine Lesehilfe in der Tabelle, keine zweite Messreihe.
    names = ["monat" if date_group else req.group, metric_name]
    if names[0] == names[1]:
        names[0] = "gruppe"
    view = {"columns": names, "rows": [row[:2] for row in rows]}
    chart = chart_service.detect(
        names, view["rows"], question="Vergleich",
        preferred_type="line" if date_group else "bar",
    )
    msg["chart"] = msg["artifacts"][0]["chart"] = chart
    art = msg["artifacts"][0]
    art["insights"] = insights.describe({**art, "table": view})
    if not date_group and any(r[2] < 5 for r in rows):
        art["insights"]["notes"].append("Einzelne Gruppen haben weniger als fünf Einträge. Prüfe ihre Größe in der Tabelle.")
    if req.forecast:
        if not date_group or req.method == "ratio" or unit == "%":
            raise HTTPException(400, "Wähle für den Ausblick ein Datum und eine Kennzahl ohne Prozentangabe.")
        projected = {**art, "table": view, "id": str(uuid.uuid4()), "title": "Ausblick auf drei Monate"}
        try:
            insights.add_forecast(projected, 3)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        end = projected["table"]["rows"][-1]
        msg["answer"] += f"\n- **Ausblick {end[0]}:** {display(end[2])} (bei unverändertem Verlauf)"
        msg["artifacts"].append(projected)
    chart_service.localize_message(msg, meta)
    await asyncio.to_thread(append_message, session_id, msg)
    return msg


@router.post("/sessions/{session_id}/python")
async def run_direct_python(session_id: str, req: DirectPythonRequest) -> dict[str, Any]:
    """Führt ein Python-Analyse-Skript direkt in der isolierten Read-Only-Sandbox aus."""
    meta = await asyncio.to_thread(load_meta, session_id)
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")

    res = await asyncio.to_thread(execute_safe_python, session_id, req.code)
    label = req.label.strip() if req.label and req.label.strip() else "Python-Analyse"
    chart_cfg = (
        chart_service.detect(res.columns, res.rows, question=label)
        if res.error is None and res.columns and not res.stat_test  # Entscheidungskarte statt Diagramm
        else chart_service.detect([], [])
    )
    artifact = (
        {
            "id": str(uuid.uuid4()),
            "kind": "python",
            "title": label,
            "sql": res.queries[-1] if res.queries else "",
            "python_code": res.code,
            "duration_ms": res.duration_ms,
            "total_rows": res.total_rows,
            "truncated": res.truncated,
            "warning": None,
            "metrics": res.metrics,
            **({"stat_test": res.stat_test} if res.stat_test else {}),
            "chart": chart_cfg,
            "table": {"columns": res.columns, "rows": res.rows},
        }
        if res.error is None
        else None
    )

    summary_text = (
        f"Python-Analyse abgeschlossen (**{res.total_rows:,} Zeile{'n' if res.total_rows != 1 else ''}** in {res.duration_ms} ms)."
        if res.error is None
        else f"Python-Fehler: {res.error}"
    )
    if res.error is None and res.stdout.strip():
        summary_text += f"\n\n{res.stdout.strip()[:800]}"

    msg: dict[str, Any] = {
        "id": str(uuid.uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "question": label,
        "mode": "python",
        "model": "python-sandbox",
        "success": res.error is None,
        "error": res.error,
        "warning": None,
        "sql": res.queries[-1] if res.queries else "",
        "python_code": res.code,
        "answer": summary_text,
        "chart": chart_cfg,
        "table": {"columns": res.columns, "rows": res.rows},
        "artifacts": [artifact] if artifact else [],
        "total_rows": res.total_rows,
        "truncated": res.truncated,
        "duration_ms": res.duration_ms,
        "steps": [
            {
                "tool": "run_python",
                "summary": label,
                "python_code": res.code,
                "duration_ms": res.duration_ms,
                "row_count": res.total_rows,
                "ok": res.error is None,
                "error": res.error,
            }
        ],
        "followups": [],
        "pinned": False,
    }

    if artifact:
        artifact["insights"] = insights.describe(artifact)
    chart_service.localize_message(msg, meta)
    if req.save_to_history:
        await asyncio.to_thread(append_message, session_id, msg)
    return msg


@router.post("/sessions/{session_id}/export")
async def export_query_result(session_id: str, req: ExportRequest) -> Response:
    """Exportiert Ergebnisse einer SQL-Query (bis 100k Zeilen) oder direkt übergebener Python-Tabellen als CSV/JSON."""
    meta = await asyncio.to_thread(load_meta, session_id)
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")

    if req.sql and req.sql.strip():
        res = await asyncio.to_thread(
            execute_safe_sql,
            session_id,
            req.sql,
            max_rows=config.MAX_EXPORT_ROWS,
        )
        if res.error:
            raise HTTPException(400, res.error)
        if res.truncated:
            raise HTTPException(400, f"Mehr als {config.MAX_EXPORT_ROWS} Zeilen. Bitte grenze den Export ein.")
        columns, rows = res.columns, res.rows
    elif req.columns and req.rows is not None:
        columns, rows = req.columns, req.rows
    else:
        raise HTTPException(400, "Weder SQL noch Tabellendaten für den Export angegeben.")

    safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in req.filename)[:60] or "export"

    if req.format == "json":
        records = [dict(zip(columns, row)) for row in rows]
        content = json.dumps(records, ensure_ascii=False, indent=2)
        return Response(
            content=content.encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_name}.json"'},
        )

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(columns)
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}.csv"'},
    )
