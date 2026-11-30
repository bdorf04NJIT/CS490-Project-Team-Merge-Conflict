"""Serve the built React app from Flask in the public deployment (S3-020).

Locally, Vite serves the frontend and proxies /api to Flask. In production one web service
serves both, so the browser talks to a single origin and the frontend's relative /api calls
work unchanged. This is only turned on when FRONTEND_DIST points at a `vite build` output.
"""

from pathlib import Path

from flask import abort, send_from_directory


def register_frontend(app, dist_dir):
    dist = Path(dist_dir).resolve()
    index = dist / "index.html"
    if not index.is_file():
        raise RuntimeError(f"FRONTEND_DIST has no index.html: {dist}")

    def serve(path=""):
        # Unknown API paths stay JSON 404s instead of falling through to the app shell.
        if path == "api" or path.startswith("api/"):
            abort(404)
        if path and (dist / path).is_file():
            response = send_from_directory(dist, path)
            if path.startswith("assets/"):
                # Vite fingerprints everything in assets/, so it can be cached for good.
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return response
        # A missing file (has an extension) is a real 404, not a page.
        if "." in path.rsplit("/", 1)[-1]:
            abort(404)
        # Client-side routes (e.g. /targets/<id>) all load the app shell.
        response = send_from_directory(dist, "index.html")
        response.headers["Cache-Control"] = "no-cache"
        return response

    app.add_url_rule("/", "frontend_index", serve)
    app.add_url_rule("/<path:path>", "frontend", serve)
