"""Minimal async Minecraft RCON client."""
import asyncio
import re
import struct
import time

from . import mcfiles
from .agent_client import agent
from .config import RCON_HOST, RCON_PASSWORD, RCON_PORT

AUTH, CMD = 3, 2
_lock = asyncio.Lock()
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|§[0-9a-fk-orx]", re.I)


class RconError(Exception):
    def __init__(self, message, kind="other"):
        super().__init__(message)
        self.kind = kind      # off, no_password, no_address, unreachable, rejected, stopped_responding, other


def _pack(req_id, kind, body):
    payload = struct.pack("<ii", req_id, kind) + body.encode("utf-8") + b"\x00\x00"
    return struct.pack("<i", len(payload)) + payload


async def _read(reader, timeout):
    head = await asyncio.wait_for(reader.readexactly(4), timeout)
    (length,) = struct.unpack("<i", head)
    if not 10 <= length <= 1 << 20:
        raise RconError("Bad RCON packet")
    data = await asyncio.wait_for(reader.readexactly(length), timeout)
    req_id, kind = struct.unpack("<ii", data[:8])
    return req_id, kind, data[8:-2].decode("utf-8", "replace")


async def _target():
    props = mcfiles.read_properties()
    if props.get("enable-rcon", "true").lower() == "false":
        raise RconError("RCON is turned off in server.properties (enable-rcon=false).", "off")
    password = RCON_PASSWORD or props.get("rcon.password", "")
    if not password:
        raise RconError("No RCON password found in server.properties.", "no_password")
    port = int(RCON_PORT or props.get("rcon.port", "25575") or 25575)
    host = RCON_HOST
    if not host:
        st = await agent.status(max_age=60)
        ips = st.get("ips") or []
        host = ips[0] if ips else None
    if not host:
        raise RconError("Can't find the Minecraft container's address.", "no_address")
    return host, port, password


async def _command(cmd: str, timeout: float = 10.0) -> str:
    """Run one console command and return its output (colour codes removed)."""
    cmd = cmd.strip().lstrip("/")
    if not cmd or "\n" in cmd or "\r" in cmd:
        raise RconError("Invalid command.")
    async with _lock:
        host, port, password = await _target()
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 5)
        except (TimeoutError, OSError) as exc:
            raise RconError(f"Can't reach the server console (RCON {host}:{port}). Is the server fully started?", "unreachable") from exc
        try:
            writer.write(_pack(1, AUTH, password))
            await writer.drain()
            req_id, _, _ = await _read(reader, 5)
            if req_id == -1:
                raise RconError("RCON password was rejected.", "rejected")
            writer.write(_pack(2, CMD, cmd))
            await writer.drain()
            _, _, body = await _read(reader, timeout)
            parts = [body]
            # Long replies arrive in several 4 KB packets
            while len(parts[-1]) >= 4000:
                try:
                    _, _, more = await _read(reader, 0.4)
                    parts.append(more)
                except TimeoutError:
                    break
            return _ANSI.sub("", "".join(parts))
        except (TimeoutError, asyncio.IncompleteReadError, OSError) as exc:
            raise RconError("The server console stopped responding.", "stopped_responding") from exc
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass


class _Rcon:
    """Use as `await rcon.command("list")` (or `await rcon("list")`)."""
    async def command(self, cmd, timeout=10.0):
        return await _command(cmd, timeout)

    async def __call__(self, cmd, timeout=10.0):
        return await _command(cmd, timeout)


rcon = _Rcon()


async def try_cmd(cmd, timeout=10.0):
    try:
        return await _command(cmd, timeout)
    except RconError:
        return None


_checked = {"at": -1e9, "error": None}


async def check(max_age=30):
    """None when the console link works, otherwise the RconError saying why. Cached for max_age seconds."""
    if time.monotonic() - _checked["at"] >= max_age:
        try:
            await _command("list", 5)
            _checked["error"] = None
        except RconError as exc:
            _checked["error"] = exc
        _checked["at"] = time.monotonic()
    return _checked["error"]
