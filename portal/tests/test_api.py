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


def test_first_run_owner_setup(client):
    """With no accounts, the browser can make the owner account, but only with the code from the log, and only once."""
    saved = db.q("SELECT username, role FROM users")
    db.run("DELETE FROM sessions")
    db.run("DELETE FROM users")
    try:
        c = TestClient(app)
        assert c.get("/api/auth").json() == {"authenticated": False, "setup": True}
        code = auth.setup_code()
        body = {"code": "ZZZZ-ZZZZ", "username": "firstowner", "password": "a-long-password"}
        assert c.post("/api/setup", json=body, headers=HDR).status_code == 403
        assert c.post("/api/setup", json={**body, "code": code.lower().replace("-", " ")}, headers=HDR).status_code == 200
        me = c.get("/api/me").json()
        assert me["username"] == "firstowner" and me["role"] == "owner"
        assert c.post("/api/setup", json={**body, "code": code, "username": "second"}, headers=HDR).status_code == 409
        assert auth.setup_code() is None and TestClient(app).get("/api/auth").json()["setup"] is False
    finally:
        db.run("DELETE FROM sessions")
        db.run("DELETE FROM users")
        db.run("DELETE FROM login_attempts")
        for name in [r["username"] for r in saved] or ["owner1", "viewer1"]:
            role = next((r["role"] for r in saved if r["username"] == name), "owner")
            auth.create_user(name, "a-long-password", role)


def test_setup_needs_the_custom_header(client):
    r = TestClient(app).post("/api/setup", json={"code": "x"})
    assert r.status_code == 403 and "header" in r.text


async def test_console_link_status(monkeypatch):
    import time as _t

    from app import rcon
    from app.routes import system

    def fails(kind):
        async def check():
            return rcon.RconError("boom", kind)
        return check
    old = _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime(_t.time() - 3600))
    new = _t.strftime("%Y-%m-%dT%H:%M:%S.123456789Z", _t.gmtime(_t.time() - 20))
    assert await system.rcon_status({"running": False}) == {"state": "stopped"}

    monkeypatch.setattr(rcon, "check", fails("off"))
    r = await system.rcon_status({"running": True, "started_at": old, "env_keys": ["EULA", "TYPE"]})
    assert r["state"] == "problem" and "ENABLE_RCON" in r["fix"]
    r = await system.rcon_status({"running": True, "started_at": old, "env_keys": []})
    assert "enable-rcon=true" in r["fix"]

    monkeypatch.setattr(rcon, "check", fails("unreachable"))
    assert (await system.rcon_status({"running": True, "started_at": new}))["state"] == "starting"
    assert (await system.rcon_status({"running": True, "started_at": old}))["state"] == "problem"

    async def ok():
        return None
    monkeypatch.setattr(rcon, "check", ok)
    assert (await system.rcon_status({"running": True, "started_at": old}))["state"] == "ok"
