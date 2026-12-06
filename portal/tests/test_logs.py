"""Reading server logs and command replies from Forge, Fabric, Paper and vanilla."""
import time

import pytest
from app import chatlog, mcfiles, monitor

FORGE = "[22Nov2026 14:02:03.123] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: "
FABRIC = "[14:02:03] [Server thread/INFO]: "
PAPER = "[14:02:03 INFO]: "


@pytest.mark.parametrize("prefix", [FORGE, FABRIC, PAPER])
def test_chat_line_on_every_server_type(prefix):
    assert chatlog.match(prefix + "<Alex> hello everyone") == ("Alex", "hello everyone")
    assert chatlog.match(prefix + "[Not Secure] <Steve_2> who took my diamonds??") == ("Steve_2", "who took my diamonds??")
    assert chatlog.match(prefix + "Alex joined the game") is None


@pytest.mark.parametrize("prefix", [FORGE, FABRIC, PAPER])
def test_join_and_leave(prefix):
    m = mcfiles.JOIN_RE.search(prefix + "Zed left the game")
    assert m and m.groups() == ("Zed", "left")


def test_log_times():
    day = (2026, 11, 22)
    want = time.mktime((2026, 11, 22, 14, 2, 3, 0, 0, -1))
    assert mcfiles.parse_log_time(FORGE + "x") == want
    assert mcfiles.parse_log_time(FABRIC + "x", day) == want
    assert mcfiles.parse_log_time(PAPER + "x", day) == want
    assert mcfiles.parse_log_time(FABRIC + "x") is None      # no date to pin it to
    assert mcfiles.parse_log_time("garbage", day) is None


def test_player_list():
    assert monitor.parse_list("There are 2 of a max of 20 players online: Alex, [AFK] Steve_2") == (2, 20, ["Alex", "Steve_2"])
    assert monitor.parse_list("There are 0 of a max of 20 players online:") == (0, 20, [])
    assert monitor.parse_list("Unknown command") is None


def test_forge_tps():
    text = ("Dim minecraft:overworld (minecraft:overworld): Mean tick time: 12.345 ms. Mean TPS: 20.000\n"
            "Dim twilightforest:twilight_forest (x): Mean tick time: 3.1 ms. Mean TPS: 20.000\n"
            "Overall: Mean tick time: 15.6 ms. Mean TPS: 19.950")
    overall, dims = monitor.parse_forge_tps(text)
    assert overall == {"mspt": 15.6, "tps": 19.95}
    assert [d["dimension"] for d in dims] == ["overworld", "twilightforest:twilight_forest"]


def test_paper_tps_with_colour_codes():
    assert monitor.parse_bukkit_tps("§6TPS from last 1m, 5m, 15m: §a*20.0, §a19.98, §a20.0") == 20.0
    assert monitor.parse_bukkit_tps("Unknown command") is None


def test_vanilla_tick_query():
    text = "The game is running normally\nTarget tick rate: 20.0 per second.\nAverage time per tick: 62.5ms (Target: 50.0ms)"
    assert monitor.parse_tick_query(text) == {"mspt": 62.5, "tps": 16.0}
    fast = monitor.parse_tick_query("Target tick rate: 20.0 per second.\nAverage time per tick: 3.2ms (Target: 50.0ms)")
    assert fast["tps"] == 20.0


def test_any_tps_dispatch():
    assert monitor.parse_any_tps("tps", "TPS from last 1m, 5m, 15m: 18.5, 19, 20")[0]["tps"] == 18.5
    assert monitor.parse_any_tps("tick query", "nope")[0] is None
