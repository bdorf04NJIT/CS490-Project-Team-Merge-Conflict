"""S3-020: one deployed service serves the built frontend and the API from the same origin."""

import pytest

from app import create_app
from app.models import Base

INDEX = "<!doctype html><title>ReviewLens</title><div id=root></div>"


@pytest.fixture
def dist(tmp_path):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX)
    (root / "assets" / "index-abc123.js").write_text("console.log('app')")
    (root / "favicon.svg").write_text("<svg/>")
    (tmp_path / "secret.txt").write_text("do not serve")
    return root


def make_client(tmp_path, monkeypatch, frontend_dist):
    monkeypatch.setenv("SERPAPI_API_KEY", "")
    monkeypatch.setenv("SERPAPI_API_KEYS", "")
    monkeypatch.delenv("FRONTEND_DIST", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "JWT_SECRET": "test-secret-at-least-32-bytes-long!!",
            "SUPABASE_URL": "https://test.supabase.co",
            "DATABASE_URL": f"sqlite:///{tmp_path / 'test.db'}",
            "FRONTEND_DIST": frontend_dist,
        }
    )
    Base.metadata.create_all(app.extensions["database"])
    return app.test_client()


@pytest.fixture
def client(tmp_path, monkeypatch, dist):
    return make_client(tmp_path, monkeypatch, str(dist))


def test_root_serves_app_shell(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"<div id=root>" in response.data
    assert response.headers["Cache-Control"] == "no-cache"


def test_client_side_route_serves_app_shell(client):
    response = client.get("/targets/123")
    assert response.status_code == 200
    assert b"<div id=root>" in response.data


def test_static_files_are_served(client):
    assert client.get("/favicon.svg").data == b"<svg/>"
    asset = client.get("/assets/index-abc123.js")
    assert asset.status_code == 200
    assert "immutable" in asset.headers["Cache-Control"]


def test_missing_file_is_404_not_app_shell(client):
    assert client.get("/assets/missing.js").status_code == 404


def test_api_still_requires_auth(client):
    response = client.get("/api/targets")
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "UNAUTHENTICATED"


def test_api_works_with_frontend_enabled(client, auth_header):
    response = client.get("/api/targets", headers=auth_header())
    assert response.status_code == 200


def test_unknown_api_path_is_json_404(client):
    for path in ("/api", "/api/does-not-exist"):
        response = client.get(path)
        assert response.status_code == 404
        assert response.get_json()["error"]["code"] == "HTTP_ERROR"


def test_files_outside_dist_are_not_served(client):
    response = client.get("/../secret.txt")
    assert b"do not serve" not in response.data
    response = client.get("/%2e%2e/secret.txt")
    assert b"do not serve" not in response.data


def test_frontend_is_off_by_default(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch, "")
    assert client.get("/").status_code == 404
    assert client.get("/targets/1").status_code == 404


def test_missing_build_fails_fast(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match="no index.html"):
        make_client(tmp_path, monkeypatch, str(tmp_path / "nope"))
