# Public Deployment (S3-020)

ReviewLens is deployed as **one web service** on [Render](https://render.com). The service
runs the Flask API under gunicorn and also serves the built React app. Because the browser
loads the page and calls `/api` from the same origin, the frontend code is the same as in
local development and no CORS setup is needed.

| Piece | Where it lives |
|---|---|
| Image build | [`Dockerfile`](../Dockerfile): builds `frontend/dist`, then installs the backend |
| Render service | [`render.yaml`](../render.yaml): one Docker web service, auto-deployed from `main` |
| Frontend serving | [`backend/app/frontend.py`](../backend/app/frontend.py), on when `FRONTEND_DIST` is set |
| Database and auth | The team's existing Supabase project |

Nothing in this setup changes app behavior. Sign-in, per-user ownership checks, saved
analyses, ingestion and refresh, the ingestion summary, review browsing, Q&A with scope
guards, Q&A history, and export all run through the same API routes as they do locally.

## Secrets

No secret is committed. They are entered once in the Render dashboard (the blueprint marks
them `sync: false`, so Render asks for them and stores them).

| Variable | Kind | Notes |
|---|---|---|
| `SUPABASE_URL` | runtime, server | Same project URL as local |
| `DATABASE_URL` | runtime, **secret** | Use the Supabase **Session pooler** string (`...pooler.supabase.com:5432`), with `postgresql+psycopg://` and `?sslmode=require`. Render can't reach the IPv6-only direct host |
| `GEMINI_API_KEY` | runtime, **secret** | Needed for Q&A |
| `SERPAPI_API_KEY` | runtime, **secret** | Needed for ingestion and refresh. `SERPAPI_API_KEYS` also works, see [SerpApi key management](serpapi-key-management.md) |
| `SERPAPI_MAX_PAGES` | runtime | Defaults to `3` in the blueprint |
| `VITE_SUPABASE_URL` | build, public | Bundled into browser JS |
| `VITE_SUPABASE_PUBLISHABLE_KEY` | build, public | The `sb_publishable_` key only. Never a secret key |

Render passes service env vars to the Docker build as build args, which is how the two
`VITE_` values reach `npm run build`. The build fails early if they are missing. Server
secrets are only read at runtime and are never in the image. `.dockerignore` keeps every
`.env` file out of the build context.

## First-time setup

1. **Create the service.** In Render, choose **New > Blueprint**, connect this GitHub
   repo, and select `main`. Render reads `render.yaml`. Fill in the values from the table
   above, then click **Apply**. The first build takes a few minutes.
2. **Note the URL.** Render gives the service a stable public URL such as
   `https://reviewlens.onrender.com`. This is the demo URL.
3. **Allow sign-in redirects.** In Supabase, open **Authentication > URL Configuration**.
   Set **Site URL** to the Render URL and add `https://<your-service>.onrender.com/**`
   to **Redirect URLs**. Keep `http://localhost:5173/**` so local sign-up still works.
   Without this, confirmation emails link back to localhost.
4. **Tables.** The deployment uses the team's Supabase database, which already has its
   tables. If you point it at a new database, run `flask --app app init-db` once from your
   machine with `DATABASE_URL` set to that database.

## Updating the deployment

Merging to `main` redeploys automatically. Render builds the new image and switches
traffic only after the new service responds on `/`. If a deploy breaks something, use
**Rollback** on a previous deploy in the Render dashboard.

## Before the demo

- The free plan sleeps after about 15 minutes idle, and the first request after that takes
  up to a minute. Open the URL a few minutes before presenting.
- Run through the flow once on the public URL: sign up or sign in, create a target, start
  ingestion, check the summary and reviews, ask an in-scope and an out-of-scope question,
  reopen the analysis, refresh it, and export Markdown.
- Check isolation with a second account: it must not see the first account's targets.

## Running the production image locally

From the repo root, with `frontend/.env.local` and `backend/.env` filled in:

```bash
set -a; . frontend/.env.local; set +a
docker build -t reviewlens --build-arg VITE_SUPABASE_URL --build-arg VITE_SUPABASE_PUBLISHABLE_KEY .
docker run --rm --env-file backend/.env -e PORT=8080 -p 8080:8080 reviewlens
```

Then open http://localhost:8080.
