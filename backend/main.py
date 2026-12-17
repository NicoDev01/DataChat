"""DataChat v3 — FastAPI Hauptanwendung (DuckDB + Python Sandbox + Multi-Provider LLM)."""
from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import config
from routes.query import router as query_router
from routes.sessions import router as sessions_router

def workspace_access(user: str, password: str):
    """One protected instance per workspace, with separate storage and provider settings."""
    auth = HTTPBasic(auto_error=False)

    def check(credentials: HTTPBasicCredentials | None = Depends(auth)):
        if credentials and secrets.compare_digest(credentials.username.encode(), user.encode()) and secrets.compare_digest(
            credentials.password.encode(), password.encode()
        ):
            return
        raise HTTPException(401, "Zugangsdaten erforderlich.", headers={"WWW-Authenticate": 'Basic realm="DataChat"'})

    return check


def access_dependencies():
    user = os.getenv("DATACHAT_USER")
    password = os.getenv("DATACHAT_PASSWORD")
    if user is None and password is None:
        return []
    if not user or not password or len(password) < 16:
        raise RuntimeError("DATACHAT_USER und DATACHAT_PASSWORD mit mindestens 16 Zeichen für das Passwort erforderlich.")
    return [Depends(workspace_access(user, password))]


app = FastAPI(title="DataChat", version="3.0.0", dependencies=access_dependencies())

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(sessions_router)
app.include_router(query_router)


class SettingsUpdateRequest(BaseModel):
    provider: Literal["gemini", "ollama", "openai_compatible"] | None = None
    fast_model: str | None = None
    deep_model: str | None = None
    fallback_model: str | None = None
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    ollama_base_url: str | None = None
    openai_base_url: str | None = None


@app.get("/api/health")
def health():
    s = config.get_llm_settings()
    return {
        "status": "ok",
        "service": "DataChat",
        "version": "3.0.0",
        "provider": s["provider"],
        "api_key_configured": s["configured"],
        "models": {
            "fast": s["fast_model"],
            "deep": s["deep_model"],
        },
        "max_upload_mb": config.MAX_UPLOAD_MB,
        "features": {
            "python_sandbox": True,
            "multi_provider": True,
            "data_health": True,
        },
    }


@app.get("/api/settings")
def get_settings():
    return config.get_public_llm_settings()


@app.patch("/api/settings")
def update_settings(req: SettingsUpdateRequest):
    return config.save_llm_settings(req.model_dump(exclude_none=True))


# Production Frontend (SPA) mit sicherem Path-Traversal-Schutz ausliefern
_dist = Path(
    os.environ.get("FRONTEND_DIST", str(config.PROJECT_ROOT / "frontend" / "dist"))
).resolve()

if _dist.is_dir() and (_dist / "index.html").is_file():
    assets_dir = _dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/")
    def serve_index():
        return FileResponse(str(_dist / "index.html"))

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(404, "Not found")
        candidate = (_dist / full_path).resolve()
        if not candidate.is_relative_to(_dist):
            raise HTTPException(403, "Forbidden")
        if candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(_dist / "index.html"))
else:
    @app.get("/")
    def root():
        return {"status": "ok", "service": "DataChat", "version": "3.0.0"}
