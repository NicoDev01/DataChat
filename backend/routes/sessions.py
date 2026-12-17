"""Session-, Multi-Source-Import- (Datei, Paste, URL, DB), Demo-, Kontext- & Nachrichten-Routen."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

import config
from services.ingest import (
    ALLOWED_EXTENSIONS,
    confirm_format,
    create_demo_session,
    create_session_from_database,
    create_session_from_files,
    create_session_from_paste,
    create_session_from_url,
    ingest_files_into_session,
    ingest_pasted_text,
    ingest_url_into_session,
    reanalyze_session,
)
from services.sql_guard import execute_safe_sql
from services.storage import (
    delete_message,
    delete_session,
    list_sessions,
    load_meta,
    toggle_pin_message,
    update_session_context,
)

router = APIRouter(prefix="/api", tags=["sessions"])


class ContextUpdateRequest(BaseModel):
    title: str | None = None
    semantic_context: str | None = None


class PasteImportRequest(BaseModel):
    text: str
    table_name: str = "eingefuegte_daten"


class UrlImportRequest(BaseModel):
    url: str
    title: str | None = None


class DatabaseImportRequest(BaseModel):
    db_type: Literal["postgres", "mysql", "sqlite"]
    connection_string: str
    tables: list[str] | None = None
    title: str | None = None


class FormatRequest(BaseModel):
    table: str
    column: str
    kind: Literal["thousands", "date", "percent", "mixed"]
    alternative: bool = False


@router.post("/sessions/{session_id}/format")
def resolve_format(session_id: str, req: FormatRequest):
    try:
        return _decorate_session(confirm_format(session_id, **req.model_dump()))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "Analyse nicht gefunden.") from exc


class PinRequest(BaseModel):
    pinned: bool | None = None


def _decorate_session(meta: dict[str, Any]) -> dict[str, Any]:
    return {
        **meta,
        "filename": meta["files"][0]["filename"] if meta.get("files") else meta.get("title", ""),
        "schema_description": meta.get("schema_prompt", ""),
        "data_health": meta.get("data_health") or {"score": 100, "issues": []},
    }


async def _read_validated_uploads(uploads: list[UploadFile]) -> list[tuple[str, bytes]]:
    if not uploads:
        raise HTTPException(400, "Bitte mindestens eine Datei auswählen.")

    items: list[tuple[str, bytes]] = []
    total_size = 0
    for up in uploads:
        fname = Path(up.filename or "datei.csv").name
        ext = Path(fname).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(
                400,
                f"Nicht unterstütztes Format '{ext}' ({fname}). "
                f"Erlaubt: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
            )
        raw = await up.read()
        if not raw:
            raise HTTPException(400, f"Datei '{fname}' ist leer.")
        total_size += len(raw)
        if total_size > config.MAX_UPLOAD_BYTES:
            raise HTTPException(
                400,
                f"Upload überschreitet das Limit von {config.MAX_UPLOAD_MB} MB.",
            )
        items.append((fname, raw))
    return items


@router.get("/sessions")
async def get_sessions() -> dict[str, Any]:
    items = await asyncio.to_thread(list_sessions)
    return {"sessions": items}


@router.post("/upload")
async def upload_files(
    files: list[UploadFile] | None = File(default=None),
    file: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    collected: list[UploadFile] = []
    if files:
        collected.extend(files)
    if file is not None:
        collected.append(file)

    validated = await _read_validated_uploads(collected)
    try:
        meta = await asyncio.to_thread(create_session_from_files, validated)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(400, f"Fehler beim Einlesen der Datei: {e}") from e

    return _decorate_session(meta)


@router.post("/import/paste")
async def import_paste(req: PasteImportRequest) -> dict[str, Any]:
    """Erstellt eine Session direkt aus eingefügten Tabellen (Excel/Sheets TSV, CSV oder JSON)."""
    try:
        meta = await asyncio.to_thread(create_session_from_paste, req.text, req.table_name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(400, f"Text konnte nicht als Tabelle gelesen werden: {e}") from e
    return _decorate_session(meta)


@router.post("/import/url")
async def import_url(req: UrlImportRequest) -> dict[str, Any]:
    """Importiert öffentliche CSV/Parquet/JSON/Google-Sheets-URLs (mit SSRF-Schutz)."""
    try:
        meta = await asyncio.to_thread(create_session_from_url, req.url, req.title)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(400, f"URL-Import fehlgeschlagen: {e}") from e
    return _decorate_session(meta)


@router.post("/import/database")
async def import_database(req: DatabaseImportRequest) -> dict[str, Any]:
    """Importiert Tabellen schreibgeschützt aus PostgreSQL, MySQL oder lokalem SQLite-Pfad."""
    try:
        meta = await asyncio.to_thread(
            create_session_from_database,
            req.db_type,
            req.connection_string,
            tables=req.tables,
            title=req.title,
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(400, f"Datenbank-Import fehlgeschlagen: {e}") from e
    return _decorate_session(meta)


@router.post("/demo")
async def create_demo() -> dict[str, Any]:
    meta = await asyncio.to_thread(create_demo_session)
    return _decorate_session(meta)


@router.get("/sessions/{session_id}")
async def get_session_detail(session_id: str) -> dict[str, Any]:
    meta = await asyncio.to_thread(load_meta, session_id)
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")
    return _decorate_session(meta)


@router.post("/sessions/{session_id}/reanalyze")
async def reanalyze(session_id: str) -> dict[str, Any]:
    """Prüfungen neu ausführen, ohne die Datei erneut hochzuladen."""
    try:
        meta = await asyncio.to_thread(reanalyze_session, session_id)
    except (KeyError, ValueError) as exc:
        raise HTTPException(404, "Analyse nicht gefunden.") from exc
    return _decorate_session(meta)


@router.delete("/sessions/{session_id}")
async def remove_session(session_id: str) -> dict[str, Any]:
    deleted = await asyncio.to_thread(delete_session, session_id)
    if not deleted:
        raise HTTPException(404, "Session nicht gefunden.")
    return {"deleted": True, "session_id": session_id}


@router.patch("/sessions/{session_id}/context")
async def patch_session_context(session_id: str, req: ContextUpdateRequest) -> dict[str, Any]:
    meta = await asyncio.to_thread(
        update_session_context,
        session_id,
        title=req.title,
        semantic_context=req.semantic_context,
    )
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")
    return {
        "session_id": meta["session_id"],
        "title": meta["title"],
        "semantic_context": meta["semantic_context"],
        "updated_at": meta["updated_at"],
    }


@router.post("/sessions/{session_id}/files")
async def add_files_to_session(
    session_id: str,
    files: list[UploadFile] | None = File(default=None),
    file: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    meta = await asyncio.to_thread(load_meta, session_id)
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")

    collected: list[UploadFile] = []
    if files:
        collected.extend(files)
    if file is not None:
        collected.append(file)

    validated = await _read_validated_uploads(collected)
    try:
        updated = await asyncio.to_thread(ingest_files_into_session, session_id, validated)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        raise HTTPException(400, f"Fehler beim Hinzufügen der Datei: {e}") from e
    return _decorate_session(updated)


@router.post("/sessions/{session_id}/paste")
async def add_paste_to_session(session_id: str, req: PasteImportRequest) -> dict[str, Any]:
    meta = await asyncio.to_thread(load_meta, session_id)
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")
    try:
        updated = await asyncio.to_thread(ingest_pasted_text, session_id, req.text, req.table_name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return _decorate_session(updated)


@router.post("/sessions/{session_id}/url")
async def add_url_to_session(session_id: str, req: UrlImportRequest) -> dict[str, Any]:
    meta = await asyncio.to_thread(load_meta, session_id)
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")
    try:
        updated = await asyncio.to_thread(ingest_url_into_session, session_id, req.url)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return _decorate_session(updated)


@router.delete("/sessions/{session_id}/messages/{message_id}")
async def remove_message(session_id: str, message_id: str) -> dict[str, Any]:
    ok = await asyncio.to_thread(delete_message, session_id, message_id)
    if not ok:
        raise HTTPException(404, "Nachricht oder Session nicht gefunden.")
    return {"deleted": True, "message_id": message_id}


@router.patch("/sessions/{session_id}/messages/{message_id}/pin")
async def pin_message(session_id: str, message_id: str, req: PinRequest) -> dict[str, Any]:
    updated = await asyncio.to_thread(toggle_pin_message, session_id, message_id, req.pinned)
    if updated is None:
        raise HTTPException(404, "Nachricht oder Session nicht gefunden.")
    return {"message_id": message_id, "pinned": bool(updated.get("pinned"))}


@router.get("/sessions/{session_id}/tables/{table_name}/distribution")
def column_distribution(session_id: str, table_name: str, column: str) -> dict[str, Any]:
    """Aggregiert über alle Zeilen. Nur die Anzeige der Gruppen wird begrenzt."""
    meta = load_meta(session_id)
    if not meta:
        raise HTTPException(404, "Analyse nicht gefunden.")
    table = next((t for t in meta["profile"]["tables"] if t["name"] == table_name), None)
    field = next((c for c in table["columns"] if c["name"] == column), None) if table else None
    if not field:
        raise HTTPException(404, "Tabelle oder Spalte nicht gefunden.")

    identifier = '"' + column.replace('"', '""') + '"'
    source = '"' + table_name.replace('"', '""') + '"'
    numeric = field["is_numeric"] and not column.endswith("_id") and column not in (
        "id", "plz", "zip", "code", "nr", "nummer", "jahr", "year",
    )
    calendar = field["type"].startswith(("DATE", "TIMESTAMP")) and field["is_temporal"]
    stats = ", MEDIAN(v), AVG(v), MIN(v), MAX(v)" if numeric else ", COUNT(DISTINCT v)"
    filter_sql = "AND isfinite(v)" if numeric else ""
    values = f'SELECT {identifier} AS v FROM {source} WHERE {identifier} IS NOT NULL {filter_sql}'
    result = execute_safe_sql(session_id, f"SELECT COUNT(*){stats} FROM ({values}) AS src")
    if result.error:
        raise HTTPException(400, result.error)
    count, *numbers = result.rows[0]
    summary = dict(zip(("median", "average", "min", "max"), numbers)) if numeric else {}
    kind = "category"
    group = "v"
    labels = "LEFT(CAST(v AS VARCHAR), 100)"
    order = "n DESC, v"
    if numeric and count:
        # Zeige den kleinsten und größten tatsächlich beobachteten Wert je Klasse.
        kind = "number"
        values = f"SELECT v, MIN(v) OVER () AS lo, MAX(v) OVER () AS hi FROM ({values}) AS src"
        group = "LEAST(5, FLOOR((v::DOUBLE - lo::DOUBLE) / NULLIF(hi::DOUBLE - lo::DOUBLE, 0) * 6))"
        labels = "MIN(v), MAX(v)"
        order = group
    elif calendar and count:
        kind = "month" if str(field["min"])[:4] == str(field["max"])[:4] else "year"
        group = "STRFTIME(v, '%Y-%m')" if kind == "month" else "STRFTIME(v, '%Y')"
        labels = group
        order = "1 DESC"
    limit = 12 if calendar else 6
    groups = execute_safe_sql(
        session_id,
        f"SELECT {labels}, COUNT(*) AS n FROM ({values}) AS src "
        f"GROUP BY {group} ORDER BY {order} LIMIT {limit}",
        max_rows=limit,
    )
    if groups.error:
        raise HTTPException(400, groups.error)
    rows = groups.rows[::-1] if calendar else groups.rows
    return {
        "kind": kind, "count": count, "summary": summary,
        "distinct": None if numeric else numbers[0],
        "groups": [{"label": row[0], "end": row[1] if numeric else None, "count": row[-1]} for row in rows],
        "other": count - sum(row[-1] for row in rows),
    }


@router.get("/sessions/{session_id}/tables/{table_name}/preview")
async def preview_table(
    session_id: str,
    table_name: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    meta = await asyncio.to_thread(load_meta, session_id)
    if meta is None:
        raise HTTPException(404, "Session nicht gefunden.")

    allowed_tables = set(meta.get("table_names", []))
    if table_name not in allowed_tables:
        raise HTTPException(404, f"Tabelle '{table_name}' nicht gefunden.")

    sql = f'SELECT * FROM "{table_name}" LIMIT {int(limit)} OFFSET {int(offset)}'
    res = await asyncio.to_thread(execute_safe_sql, session_id, sql, max_rows=limit)
    if res.error:
        raise HTTPException(500, res.error)

    table_meta = next(
        (t for t in meta.get("profile", {}).get("tables", []) if t["name"] == table_name),
        None,
    )
    total_rows = table_meta["row_count"] if table_meta else len(res.rows)
    return {
        "table_name": table_name,
        "columns": res.columns,
        "rows": res.rows,
        "offset": offset,
        "limit": limit,
        "total_rows": total_rows,
        "duration_ms": res.duration_ms,
    }
