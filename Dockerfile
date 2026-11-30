# Public deployment image for ReviewLens (S3-020).
# One service: gunicorn runs the Flask API and also serves the built React app, so the
# browser uses a single origin and the frontend's relative /api calls work unchanged.
# No secrets are baked in. Server secrets are runtime env vars set on the hosting platform.

# ---- Build the frontend ----
FROM node:22-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# Public, browser-safe values only (they are bundled into the JS). Supplied as build args
# by the platform; Render passes service env vars as Docker build args automatically.
ARG VITE_SUPABASE_URL
ARG VITE_SUPABASE_PUBLISHABLE_KEY
RUN test -n "$VITE_SUPABASE_URL" && test -n "$VITE_SUPABASE_PUBLISHABLE_KEY" \
    || (echo "Set VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY for the build" && exit 1)
RUN npm run build

# ---- Run the backend ----
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FRONTEND_DIST=/app/frontend_dist
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY --from=frontend /frontend/dist ./frontend_dist
RUN useradd --create-home reviewlens
USER reviewlens
# The platform sets PORT. Long timeout because ingestion and Q&A call external APIs.
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --threads 4 --timeout 180 --access-logfile - 'app:create_app()'"]
