# Die Oberfläche ist plattformunabhängig: einmal auf der Bau-Plattform bauen, auch für arm64.
FROM --platform=$BUILDPLATFORM node:22-slim AS frontend-build
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
LABEL org.opencontainers.image.source=https://github.com/NicoDev01/DataChat
LABEL org.opencontainers.image.description="Frag deine Excel- und CSV-Daten auf Deutsch"
LABEL org.opencontainers.image.licenses=MIT
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ ./
COPY --from=frontend-build /app/frontend/dist /app/frontend/dist
RUN mkdir -p /app/data/sessions
ENV FRONTEND_DIST=/app/frontend/dist
ENV DATACHAT_DATA_DIR=/app/data/sessions
EXPOSE 8080
CMD ["sh", "-c", "python3 -m uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
