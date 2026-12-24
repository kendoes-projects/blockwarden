"""The web API end to end: signing in, the CSRF guard, permissions and the public join page."""
import pytest
from app import auth, db, joinreq
from app.main import app
from fastapi.testclient import TestClient

HDR = {"X-Blockwarden": "1"}


@pytest.fixture(scope="module")
def client():
    db.conn()
    for name, role in (("owner1", "owner"), ("viewer1", "viewer")):
        if not db.one("SELECT id FROM users WHERE username=?", (name,)):
            auth.create_user(name, "a-long-password", role)
    return TestClient(app)


def login(client, name):
    c = TestClient(app)
    r = c.post("/api/login", json={"username": name, "password": "a-long-password"}, headers=HDR)
    assert r.status_code == 200, r.text
    return c


def test_needs_sign_in(client):
    assert client.get("/api/me").status_code == 401


def test_wrong_password(client):
    r = client.post("/api/login", json={"username": "owner1", "password": "nope-nope-nope"}, headers=HDR)
    assert r.status_code in (401, 403)


def test_me_reports_server_type(client):
    c = login(client, "owner1")
    me = c.get("/api/me").json()
    assert me["server_name"] == "Test server" and me["app"]["name"] == "Blockwarden"
    assert me["server"]["loader"] in ("vanilla", "forge", "paper", "fabric", "neoforge", "quilt", "spigot", "purpur", "folia")


def test_changes_need_the_custom_header(client):
    c = login(client, "owner1")
    r = c.post("/api/me/password", json={"current": "a-long-password", "new": "another-long-one"})
    assert r.status_code == 403 and "header" in r.text


def test_viewer_cannot_control_the_server(client):
    c = login(client, "viewer1")
    assert c.post("/api/server/stop", json={}, headers=HDR).status_code == 403
    assert c.get("/api/users").status_code == 403


def test_security_headers(client):
    r = client.get("/healthz")
    assert r.headers["x-frame-options"] == "DENY" and "default-src 'self'" in r.headers["content-security-policy"]


def test_join_page_closed_by_default(client):
    assert client.get("/api/join/info").json()["enabled"] is False
    r = client.post("/api/join", json={"name": "Steve"})
    assert r.status_code == 403


def test_join_rejects_bad_names_and_codes(client):
    joinreq.save_settings({"enabled": True, "code": "secret-code"})
    try:
        assert client.post("/api/join", json={"name": "no spaces!", "code": "secret-code"}).status_code == 400
        assert client.post("/api/join", json={"name": "Steve", "code": "wrong"}).status_code == 403
        assert client.post("/api/join", content="name=Steve", headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 415
    finally:
        joinreq.save_settings({"enabled": False, "code": ""})


def test_leaderboard_with_no_world(client):
    c = login(client, "owner1")
    r = c.get("/api/stats/leaderboard")
    assert r.status_code == 200 and r.json()["rows"] == []


def test_no_page_crashes(client):
    """Every GET endpoint without path parameters answers without a server error (no helper, no world)."""
    from fastapi.routing import APIRoute
    c = login(client, "owner1")
    for r in app.routes:
        if isinstance(r, APIRoute) and "GET" in r.methods and "{" not in r.path and r.path.startswith("/api/"):
            params = {"dim": "overworld", "x": 0, "z": 0, "q": "stone", "path": "server.properties", "player": "Alex", "start": 0, "end": 1}
            try:
                resp = c.get(r.path, params=params)
            except Exception as exc:
                raise AssertionError(f"{r.path} raised {exc!r}") from exc
            assert resp.status_code < 500, f"{r.path} -> {resp.status_code}: {resp.text[:200]}"


def test_skin_for_the_3d_viewer(client, monkeypatch):
    import io

    from app import skins
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (64, 64), (200, 0, 0, 255)).save(buf, "PNG")
    monkeypatch.setattr(skins, "uuid_for", lambda name: "a" * 32 if name == "Steve" else None)
    monkeypatch.setattr(skins, "_fetch", lambda uuid: (buf.getvalue(), True))
    c = login(client, "owner1")
    r = c.get("/api/skin/Steve.png")
    assert r.status_code == 200 and r.content == buf.getvalue() and r.headers["X-Skin-Model"] == "slim"
    assert c.get("/api/skin/Nobody.png").status_code == 404
    assert c.get("/api/head/Steve.png").status_code == 200
