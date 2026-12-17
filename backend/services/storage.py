"""Persistente Session-Verwaltung mit DuckDB-Dateien und JSON-Metadaten."""
from __future__ import annotations

import json
import re
import shutil
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import duckdb

import config

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_locks_guard = threading.Lock()
_session_locks: dict[str, threading.RLock] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_lock(session_id: str) -> threading.RLock:
    with _locks_guard:
        lock = _session_locks.get(session_id)
        if lock is None:
            lock = threading.RLock()
            _session_locks[session_id] = lock
        return lock


def session_lock(session_id: str) -> threading.RLock:
    return _get_lock(validate_session_id(session_id))


def validate_session_id(session_id: str) -> str:
    """Stellt sicher, dass session_id eine gültige UUID ist (Schutz vor Path Traversal)."""
    if not session_id or not _UUID_RE.match(session_id):
        raise ValueError("Ungültige Session-ID.")
    return session_id


def _data_dir() -> Path:
    d = config.DATA_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def session_dir(session_id: str) -> Path:
    sid = validate_session_id(session_id)
    target = (_data_dir() / sid).resolve()
    root = _data_dir().resolve()
    if not target.is_relative_to(root):
        raise ValueError("Ungültiger Session-Pfad.")
    return target


def db_path(session_id: str) -> Path:
    return session_dir(session_id) / "data.duckdb"


def meta_path(session_id: str) -> Path:
    return session_dir(session_id) / "meta.json"


def create_session(title: str = "Neue Analyse") -> dict[str, Any]:
    """Legt eine neue persistente Session auf Disk an."""
    sid = str(uuid.uuid4())
    sdir = session_dir(sid)
    sdir.mkdir(parents=True, exist_ok=True)
    now = _now_iso()
    meta: dict[str, Any] = {
        "session_id": sid,
        "title": title,
        "created_at": now,
        "updated_at": now,
        "files": [],
        "table_names": [],
        "table_count": 0,
        "row_count": 0,
        "profile": {"tables": [], "relationships": []},
        "data_health": {"score": 100, "issues": []},
        "schema_prompt": "",
        "starter_questions": [],
        "semantic_context": "",
        "messages": [],
    }
    save_meta(sid, meta)
    return meta


def session_exists(session_id: str) -> bool:
    try:
        return meta_path(session_id).is_file()
    except ValueError:
        return False


def load_meta(session_id: str) -> dict[str, Any] | None:
    try:
        path = meta_path(session_id)
    except ValueError:
        return None
    if not path.is_file():
        return None
    with _get_lock(session_id):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None


def save_meta(session_id: str, meta: dict[str, Any]) -> None:
    path = meta_path(session_id)
    meta["updated_at"] = _now_iso()
    with _get_lock(session_id):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def list_sessions() -> list[dict[str, Any]]:
    """Gibt eine kompakte Übersicht aller gespeicherten Sessions (neueste zuerst) zurück."""
    root = _data_dir()
    items: list[dict[str, Any]] = []
    for entry in root.iterdir():
        if not entry.is_dir() or not _UUID_RE.match(entry.name):
            continue
        meta = load_meta(entry.name)
        if not meta:
            continue
        items.append(
            {
                "session_id": meta["session_id"],
                "title": meta.get("title", "Analyse"),
                "created_at": meta.get("created_at", ""),
                "updated_at": meta.get("updated_at", ""),
                "table_count": meta.get("table_count", 0),
                "row_count": meta.get("row_count", 0),
                "table_names": meta.get("table_names", []),
                "file_count": len(meta.get("files", [])),
                "message_count": len(meta.get("messages", [])),
            }
        )
    items.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return items


def delete_session(session_id: str) -> bool:
    try:
        sdir = session_dir(session_id)
    except ValueError:
        return False
    if not sdir.exists():
        return False
    with _get_lock(session_id):
        shutil.rmtree(sdir, ignore_errors=True)
    with _locks_guard:
        _session_locks.pop(session_id, None)
    return True


def append_message(session_id: str, message: dict[str, Any]) -> dict[str, Any]:
    """Hängt eine Chat-Nachricht persistent an die Session an."""
    with _get_lock(session_id):
        meta = load_meta(session_id)
        if meta is None:
            raise KeyError("Session nicht gefunden.")
        msgs = meta.setdefault("messages", [])
        msgs.append(message)
        # Begrenze Verlauf auf max. 100 Nachrichten pro Session
        if len(msgs) > 100:
            del msgs[:-100]
        save_meta(session_id, meta)
        return meta


def delete_message(session_id: str, message_id: str) -> bool:
    """Entfernt eine einzelne Nachricht aus dem persistenten Chat-Verlauf."""
    with _get_lock(session_id):
        meta = load_meta(session_id)
        if meta is None:
            return False
        msgs = meta.get("messages", [])
        before = len(msgs)
        meta["messages"] = [m for m in msgs if m.get("id") != message_id]
        if len(meta["messages"]) == before:
            return False
        save_meta(session_id, meta)
        return True


def toggle_pin_message(session_id: str, message_id: str, pinned: bool | None = None) -> dict[str, Any] | None:
    """Pinnt eine Antwort an das Session-Berichtsboard (oder löst den Pin)."""
    with _get_lock(session_id):
        meta = load_meta(session_id)
        if meta is None:
            return None
        for m in meta.get("messages", []):
            if m.get("id") == message_id:
                m["pinned"] = (not bool(m.get("pinned"))) if pinned is None else bool(pinned)
                save_meta(session_id, meta)
                return m
        return None


def update_session_context(
    session_id: str,
    title: str | None = None,
    semantic_context: str | None = None,
) -> dict[str, Any] | None:
    with _get_lock(session_id):
        meta = load_meta(session_id)
        if meta is None:
            return None
        if title is not None and title.strip():
            meta["title"] = title.strip()[:120]
        if semantic_context is not None:
            meta["semantic_context"] = semantic_context.strip()[:8000]
        save_meta(session_id, meta)
        return meta


@contextmanager
def open_readwrite(session_id: str) -> Iterator[duckdb.DuckDBPyConnection]:
    """Öffnet die Session-DuckDB im Schreibmodus (nur für Daten-Import)."""
    path = db_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _get_lock(session_id):
        conn = duckdb.connect(str(path), read_only=False)
        try:
            yield conn
        finally:
            conn.close()


@contextmanager
def open_readonly(session_id: str) -> Iterator[duckdb.DuckDBPyConnection]:
    """
    Öffnet die Session-DuckDB strikt schreibgeschützt UND ohne externen Zugriff.
    Verhindert Dateisystem-Reads, HTTP-Calls, Extensions und Datenänderungen auf Engine-Ebene.
    """
    path = db_path(session_id)
    if not path.is_file():
        raise FileNotFoundError("Session-Datenbank nicht gefunden.")
    with _get_lock(session_id):
        conn = duckdb.connect(str(path), read_only=True)
        try:
            conn.execute("SET enable_external_access = false")
            yield conn
        finally:
            conn.close()
