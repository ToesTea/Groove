FROM node:24-alpine AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci --no-fund --no-audit
COPY frontend/tsconfig.json frontend/index.html ./
COPY frontend/src/ src/
COPY frontend/public/ public/
RUN npm run build
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 GROOVE_DATA=/data
WORKDIR /app
COPY backend/requirements.txt backend/constraints.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt -c constraints.txt && useradd --system --uid 10001 groove && mkdir /data && chown groove /data
COPY backend/ backend/
COPY migrations/ migrations/
COPY alembic.ini .
COPY --from=web /web/dist frontend/dist
USER groove
CMD ["python","-m","uvicorn","backend.main:app","--host","0.0.0.0","--port","8000","--proxy-headers","--forwarded-allow-ips=*","--no-access-log","--ws-max-size","1024"]
