#!/usr/bin/env sh
# DataChat mit einem Befehl starten (macOS, Linux):  ./start.sh
# Braucht uv (https://docs.astral.sh/uv/) und Node.js 22. Python 3.12 holt uv bei Bedarf selbst.
set -e
cd "$(dirname "$0")"
PORT="${PORT:-8090}"

for tool in uv npm; do
  command -v "$tool" >/dev/null 2>&1 || { echo "$tool fehlt. Siehe README, Abschnitt Schnellstart." >&2; exit 1; }
done

[ -d .venv ] || { echo "Lege Python-Umgebung an ..."; uv venv --python 3.12 .venv; }
echo "Prüfe Python-Pakete ..."
uv pip install --quiet --python .venv/bin/python -r backend/requirements.txt

# Oberfläche nur neu bauen, wenn sie fehlt oder der Quellcode neuer ist.
if [ ! -f frontend/dist/index.html ] || [ -n "$(find frontend/src frontend/package-lock.json frontend/index.html -newer frontend/dist/index.html -print -quit)" ]; then
  echo "Baue Oberfläche ..."
  npm --prefix frontend ci --no-audit --no-fund
  npm --prefix frontend run build
fi

echo "DataChat läuft auf http://127.0.0.1:$PORT (Beenden mit Strg+C)"
cd backend
exec ../.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port "$PORT"
