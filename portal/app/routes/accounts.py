"""Routes: accounts."""
import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from .. import auth, config, db, mcfiles, servertype
from ..auth import COOKIE, current_user, require

router = APIRouter()


# =====================================================================
# Auth & users
# =====================================================================
@router.post("/api/login")
async def login(request: Request, response: Response):
    data = await request.json()
    username = str(data.get("username", ""))[:64].strip()
    password = str(data.get("password", ""))[:300]
    ip = auth.client_ip(request)
    keys = [f"ip:{ip}", f"user:{username.lower()}"]
    if auth.too_many_attempts(keys):
        raise HTTPException(429, "Too many sign-in attempts. Wait 15 minutes and try again.")
    user = db.one("SELECT * FROM users WHERE username=?", (username,))
    ok = auth.verify_password(password, user["pw_hash"] if user else auth._DUMMY)
    if not user or not ok or user["disabled"]:
        auth.record_failure(keys)
        await asyncio.sleep(0.4)
        raise HTTPException(401, "Wrong username or password.")
    auth.clear_failures(keys)
    token = auth.new_session(user["id"], request)
    db.run("UPDATE users SET last_login=? WHERE id=?", (time.time(), user["id"]))
    response.set_cookie(COOKIE, token, max_age=config.SESSION_DAYS * 86400, httponly=True, samesite="strict",
                        secure=auth.is_https(request), path="/")
    db.log_action(user["username"], "auth.login", detail=ip)
    return {"ok": True}


@router.post("/api/logout")
async def logout(request: Request, response: Response):
    auth.end_session(request.cookies.get(COOKIE, ""))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/api/auth")
async def auth_check(request: Request):
    try:
        u = current_user(request)
        return {"authenticated": True, "username": u["username"], "role": u["role"], "perms": u["perms"], "me": await me(u)}
    except HTTPException:
        return {"authenticated": False}


@router.get("/api/me")
async def me(user=Depends(current_user)):
    st = servertype.info()
    can_see_address = "address" in user["perms"]
    return {"username": user["username"], "role": user["role"], "perms": user["perms"], "server_name": config.SERVER_NAME,
            "app": {"name": config.APP_NAME, "version": config.APP_VERSION},
            "server": {"loader": st["loader"], "loader_label": st["label"], "mc_version": st["mc_version"],
                       "loader_version": st["loader_version"], "addons": st["folder"], "addon_noun": st["noun"]},
            "mc_version": st["mc_version"], "loader_version": st["loader_version"],
            "game_port": (config.GAME_PORT or mcfiles.read_properties().get("server-port", "25565")) if can_see_address else None,
            "public_address": config.PUBLIC_ADDRESS if can_see_address else None}


@router.post("/api/me/password")
async def change_password(request: Request, user=Depends(current_user)):
    data = await request.json()
    row = db.one("SELECT pw_hash FROM users WHERE id=?", (user["id"],))
    if not auth.verify_password(str(data.get("current", "")), row["pw_hash"]):
        raise HTTPException(400, "Your current password is wrong.")
    new = str(data.get("new", ""))
    auth.validate_new_password(new)
    db.run("UPDATE users SET pw_hash=? WHERE id=?", (auth.hash_password(new), user["id"]))
    token = request.cookies.get(COOKIE, "")
    db.run("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (user["id"], auth._hash_token(token)))
    db.log_action(user["username"], "auth.password_changed")
    return {"ok": True}


@router.get("/api/users")
async def list_users(user=Depends(require("users"))):
    rows = db.q("SELECT id, username, role, created, last_login, disabled FROM users ORDER BY username")
    for r in rows:
        r["custom_access"] = auth.user_override(r["id"]) is not None and r["role"] != "owner"
        r["manageable"] = r["id"] != user["id"] and auth.can_manage(user, r["role"])
    roles = [r for r in auth.ROLES if user["role"] == "owner" or auth.RANK[r] < auth.RANK[user["role"]]]
    return {"users": rows, "roles": auth.ROLES, "assignable_roles": roles}


@router.post("/api/users")
async def add_user(request: Request, user=Depends(require("users"))):
    d = await request.json()
    if not auth.can_manage(user, d.get("role", "viewer")):
        raise HTTPException(403, "You can only create accounts with a lower role than your own.")
    uid = auth.create_user(str(d.get("username", "")).strip(), str(d.get("password", "")), d.get("role", "viewer"))
    db.log_action(user["username"], "user.created", target=d.get("username"), detail=d.get("role"))
    return {"id": uid}


@router.patch("/api/users/{uid}")
async def edit_user(uid: int, request: Request, user=Depends(require("users"))):
    d = await request.json()
    target = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not target:
        raise HTTPException(404, "No such user.")
    if target["id"] != user["id"] and not auth.can_manage(user, target["role"]):
        raise HTTPException(403, "You can only change accounts with a lower role than your own.")
    if "role" in d and not auth.can_manage(user, d["role"]):
        raise HTTPException(403, "You can't give a role equal to or higher than your own.")
    if target["id"] == user["id"] and ("role" in d or "disabled" in d):
        raise HTTPException(400, "You can't change your own role or disable yourself.")
    owners = db.one("SELECT COUNT(*) n FROM users WHERE role='owner' AND disabled=0")["n"]
    if "role" in d:
        if d["role"] not in auth.ROLES:
            raise HTTPException(400, "Unknown role.")
        if target["role"] == "owner" and d["role"] != "owner" and owners <= 1:
            raise HTTPException(400, "There must always be at least one owner.")
        db.run("UPDATE users SET role=? WHERE id=?", (d["role"], uid))
    if "disabled" in d:
        if target["role"] == "owner" and d["disabled"] and owners <= 1:
            raise HTTPException(400, "You can't disable the last owner.")
        db.run("UPDATE users SET disabled=? WHERE id=?", (1 if d["disabled"] else 0, uid))
        if d["disabled"]:
            auth.end_user_sessions(uid)
    if d.get("password"):
        auth.validate_new_password(str(d["password"]))
        db.run("UPDATE users SET pw_hash=? WHERE id=?", (auth.hash_password(str(d["password"])), uid))
        auth.end_user_sessions(uid)
    db.log_action(user["username"], "user.updated", target=target["username"],
                  detail={k: v for k, v in d.items() if k != "password"} | ({"password": "reset"} if d.get("password") else {}))
    return {"ok": True}


@router.delete("/api/users/{uid}")
async def delete_user(uid: int, user=Depends(require("users"))):
    target = db.one("SELECT * FROM users WHERE id=?", (uid,))
    if not target:
        raise HTTPException(404, "No such user.")
    if target["id"] == user["id"]:
        raise HTTPException(400, "You can't delete your own account.")
    if not auth.can_manage(user, target["role"]):
        raise HTTPException(403, "You can only remove accounts with a lower role than your own.")
    if target["role"] == "owner" and db.one("SELECT COUNT(*) n FROM users WHERE role='owner'")["n"] <= 1:
        raise HTTPException(400, "You can't delete the last owner.")
    db.run("DELETE FROM users WHERE id=?", (uid,))
    up = db.get_setting("user_perms") or {}
    if up.pop(str(uid), None) is not None:
        db.set_setting("user_perms", up)
    auth.end_user_sessions(uid)
    db.log_action(user["username"], "user.deleted", target=target["username"])
    return {"ok": True}


# =====================================================================
# Access control: what each role / user can see and do
# =====================================================================
def _grantable(user):
    return set(auth.ALL_PERMS) if user["role"] == "owner" else set(user["perms"])


@router.get("/api/access")
async def access_get(user=Depends(require("access"))):
    roles = {r: sorted(auth.role_perms(r)) for r in auth.ROLES}
    return {"features": [{"key": k, "group": g, "label": lbl, "help": h, "needs": auth.NEEDS_TAB.get(k)} for k, g, lbl, h in auth.FEATURES],
            "roles": roles, "defaults": {r: sorted(p) for r, p in auth.DEFAULT_PERMS.items()},
            "editable_roles": [r for r in auth.ROLES if r != "owner" and auth.can_manage(user, r)],
            "grantable": sorted(_grantable(user)),
            "customized": sorted((db.get_setting("role_perms") or {}).keys())}


def _check_grant(user, perms, before):
    if not isinstance(perms, list) or len(perms) > 100:
        raise HTTPException(400, "Send a list of features.")
    want, have = set(perms) & auth.ALL_PERMS, _grantable(user)
    # You may only turn on (or off) features you have yourself.
    for p in (want ^ set(before)) - {"view"}:
        if p not in have:
            raise HTTPException(403, f"You can't change “{dict((f[0], f[2]) for f in auth.FEATURES).get(p, p)}” because your account doesn't have it.")
    return sorted(auth._clean(want))


@router.put("/api/access/roles/{role}")
async def access_role(role: str, request: Request, user=Depends(require("access"))):
    if role not in auth.ROLES or role == "owner":
        raise HTTPException(400, "Owners always have every feature.")
    if not auth.can_manage(user, role):
        raise HTTPException(403, "You can only change roles below your own.")
    d = await request.json()
    rp = db.get_setting("role_perms") or {}
    if d.get("reset"):
        rp.pop(role, None)
        perms = sorted(auth.DEFAULT_PERMS[role])
        _check_grant(user, perms, auth.role_perms(role))
    else:
        perms = _check_grant(user, d.get("perms"), auth.role_perms(role))
        rp[role] = perms
    db.set_setting("role_perms", rp)
    db.log_action(user["username"], "access.role", target=role, detail="reset to defaults" if d.get("reset") else ", ".join(perms)[:300])
    return {"role": role, "perms": sorted(auth.role_perms(role))}


@router.get("/api/users/{uid}/access")
async def user_access_get(uid: int, user=Depends(require("access"))):
    t = db.one("SELECT id, username, role FROM users WHERE id=?", (uid,))
    if not t:
        raise HTTPException(404, "No such user.")
    o = auth.user_override(uid)
    return {"user": t, "mode": "custom" if o and t["role"] != "owner" else "role",
            "perms": sorted(auth.effective_perms(uid, t["role"])), "role_perms": sorted(auth.role_perms(t["role"])),
            "editable": t["id"] != user["id"] and auth.can_manage(user, t["role"]), "grantable": sorted(_grantable(user))}


@router.put("/api/users/{uid}/access")
async def user_access_put(uid: int, request: Request, user=Depends(require("access"))):
    t = db.one("SELECT id, username, role FROM users WHERE id=?", (uid,))
    if not t:
        raise HTTPException(404, "No such user.")
    if t["id"] == user["id"]:
        raise HTTPException(400, "You can't change your own access.")
    if not auth.can_manage(user, t["role"]):
        raise HTTPException(403, "You can only change accounts with a lower role than your own.")
    d = await request.json()
    up = db.get_setting("user_perms") or {}
    if d.get("mode") == "role":
        up.pop(str(uid), None)
        detail = "uses role defaults"
    else:
        perms = _check_grant(user, d.get("perms"), auth.effective_perms(uid, t["role"]))
        up[str(uid)] = {"perms": perms, "by": user["username"]}
        detail = ", ".join(perms)[:300]
    db.set_setting("user_perms", up)
    db.log_action(user["username"], "access.user", target=t["username"], detail=detail)
    return await user_access_get(uid, user)


