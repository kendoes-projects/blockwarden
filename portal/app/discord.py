"""Discord webhook notifications."""
import asyncio
import re
import time

import httpx

from . import db
from .config import SERVER_NAME, USER_AGENT

DEFAULTS = {
    "webhook_url": "",
    "events": {"crash": True, "start": True, "stop": True, "restart": True, "join": False, "leave": False,
               "ram": True, "tps": True, "backup_ok": False, "backup_fail": True, "schedule": False,
               "storage": True, "watchdog": True, "join_request": True, "mod_updates": True},
    "ram_threshold_pct": 90,
    "tps_threshold": 15,
}
COLORS = {"crash": 0xE03131, "stop": 0xF08C00, "start": 0x2F9E44, "restart": 0x1C7ED6, "join": 0x37B24D, "leave": 0x868E96,
          "ram": 0xF59F00, "tps": 0xF59F00, "backup_ok": 0x2F9E44, "backup_fail": 0xE03131, "schedule": 0x7048E8, "test": 0xFF9F0A,
          "storage": 0xE03131, "watchdog": 0xF08C00, "join_request": 0x1C7ED6, "mod_updates": 0x2F9E44}
WEBHOOK_RE = re.compile(r"^https://(?:canary\.|ptb\.)?(?:discord|discordapp)\.com/api/webhooks/\d+/[\w-]+$")

_last_sent = {}


def settings():
    s = dict(DEFAULTS)
    s.update(db.get_setting("discord", {}) or {})
    ev = dict(DEFAULTS["events"])
    ev.update(s.get("events") or {})
    s["events"] = ev
    return s


def valid_webhook(url):
    return not url or bool(WEBHOOK_RE.match(url))


async def send(event, title, description="", fields=None, force=False, cooldown=0):
    s = settings()
    url = s.get("webhook_url")
    if not url or not valid_webhook(url):
        return False
    if not force and not s["events"].get(event, False):
        return False
    key = (event, title)
    if cooldown and time.time() - _last_sent.get(key, 0) < cooldown:
        return False
    _last_sent[key] = time.time()
    embed = {"title": title[:250], "description": (description or "")[:3900], "color": COLORS.get(event, 0x5C7CFA),
             "footer": {"text": f"{SERVER_NAME} · Blockwarden"}, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if fields:
        embed["fields"] = [{"name": str(k)[:250], "value": str(v)[:1000] or "—", "inline": True} for k, v in fields][:20]
    try:
        async with httpx.AsyncClient(timeout=10, headers={"User-Agent": USER_AGENT}) as c:
            r = await c.post(url, json={"username": SERVER_NAME, "embeds": [embed], "allowed_mentions": {"parse": []}})
        return r.status_code in (200, 204)
    except httpx.HTTPError:
        return False


def fire(event, title, description="", fields=None, cooldown=0):
    """Fire-and-forget from sync or async code."""
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(send(event, title, description, fields, cooldown=cooldown))
    except RuntimeError:
        pass
