# Build the web UI, then run API + UI from one small Python image. Local tool: it has no login, so do not expose it.
FROM node:22-slim AS ui
RUN corepack enable && corepack prepare pnpm@10 --activate
WORKDIR /ui
COPY frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm run build

FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 APIWATCH_DB_PATH=/data/apiwatch.db APIWATCH_STATIC_DIR=/app/ui
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY --from=ui /ui/dist ./ui
RUN useradd --system --uid 10001 apiwatch && mkdir /data && chown apiwatch /data
USER apiwatch
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
