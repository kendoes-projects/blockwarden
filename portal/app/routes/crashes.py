"""Routes: crashes."""
import asyncio
import json
import time

from fastapi import APIRouter, Depends, HTTPException

from .. import crash, db, mcfiles
from ..auth import require

router = APIRouter()


# =====================================================================
# Crashes
# =====================================================================
@router.get("/api/crashes")
async def crashes(user=Depends(require("tab_crashes"))):
    rows = db.q("SELECT id, ts, source, file, summary, seen FROM crashes ORDER BY ts DESC LIMIT 100")
    out = []
    for r in rows:
        s = json.loads(r["summary"])
        out.append({"id": r["id"], "ts": r["ts"], "source": r["source"], "file": r["file"], "seen": bool(r["seen"]),
                    "title": s.get("title"), "suspects": [m["name"] for m in s.get("suspected_mods", [])][:3], "hint": (s.get("hints") or [""])[0]})
    return {"crashes": out}


@router.get("/api/crashes/{cid}")
async def crash_detail(cid: int, user=Depends(require("tab_crashes"))):
    r = db.one("SELECT * FROM crashes WHERE id=?", (cid,))
    if not r:
        raise HTTPException(404, "No such crash.")
    s = json.loads(r["summary"])
    if "console" not in user["perms"]:
        s["excerpt"] = mcfiles.redact_ips(s.get("excerpt", ""))
    return {**s, "id": r["id"], "ts": r["ts"], "source": r["source"], "file": r["file"]}


@router.post("/api/crashes/{cid}/seen")
async def crash_seen(cid: int, user=Depends(require("tab_crashes"))):
    db.run("UPDATE crashes SET seen=1 WHERE id=?", (cid,))
    return {"ok": True}


@router.post("/api/crashes/analyze")
async def crash_analyze_now(user=Depends(require("crash"))):
    text = mcfiles.tail_file(mcfiles.latest_log(), 1500)
    if not text:
        raise HTTPException(404, "No server log found yet.")
    a = await asyncio.to_thread(crash.analyze, text, "manual", f"manual-{int(time.time())}")
    a["id"] = crash.record(a, "manual", a["file"])
    # A manual check the user is looking at right now shouldn't raise the red "problems detected" banner
    if a.get("id"):
        db.run("UPDATE crashes SET seen=1 WHERE id=?", (a["id"],))
    return a


