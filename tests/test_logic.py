"""Zähler, Sitzungen, Speicher, Netzplan."""

from datetime import datetime
from zoneinfo import ZoneInfo

from nd import topology
from nd.fritz import parse_mesh
from nd.models import DeviceData, Port, norm_mac
from nd.store import Store
from nd.traffic import Meter, Tracker
import pytest
import sim

TZ = ZoneInfo("Europe/Berlin")


def at(*parts: int) -> int:
    return int(datetime(*parts, tzinfo=TZ).timestamp())


def test_norm_mac():
    assert norm_mac("AA-BB-CC-00-11-22") == "aa:bb:cc:00:11:22"
    assert norm_mac(b"\x02\0\0\0\0\1") == "02:00:00:00:00:01"
    for bad in ("", None, "00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff", "01:00:5e:00:00:01", "12"):
        assert norm_mac(bad) is None


def test_meter_rate_wrap_restart_and_spike():
    m = Meter()
    assert m.feed("a", 100, 1000, 0) is None
    m.feed("a", 110, 11000, 5000)
    assert m.rates["a"] == (8000, 4000)
    # 32-Bit-Überlauf
    m.feed("b", 100, 2**32 - 1000, 0, bits=32)
    assert m.feed("b", 110, 1000, 0, bits=32)[0] == 2000
    # Neustart: keine Spitze, danach normal weiter
    m.feed("c", 100, 10**9, 0, bits=32, uptime=5000)
    assert m.feed("c", 110, 500, 0, bits=32, uptime=5) is None
    assert m.feed("c", 120, 1500, 0, bits=32, uptime=15)[0] == 1000
    # Mehr als die Leitung hergibt
    m.feed("d", 100, 0, 0, speed=10**6)
    assert m.feed("d", 110, 10**12, 0, speed=10**6) is None
    rows = {(k, ts): v for k, ts, *v in m.drain()}
    assert rows[("a", 0)][:2] == [10000, 5000]
    assert not m.drain()


def seen(ap="A", band="5 GHz", kind="wlan"):
    return {"name": "x", "ip": None, "kind": kind, "ap": ap, "band": band}


def test_tracker_sessions_and_roaming():
    t = Tracker({})
    t.update(1000, {"m": seen()})
    assert t.clients["m"]["last_login"] is None  # Beginn unbekannt
    t.update(1030, {"m": seen("B")})
    t.update(1060, {"m": seen(None)})  # Mesh-Angabe fehlt kurz: kein Wechsel
    t.update(1090, {"m": seen("B", "2,4 GHz")})
    t.update(1120, {})
    assert t.clients["m"]["online"]  # kurze Lücke zählt nicht
    t.update(1300, {})
    t.update(1400, {"m": seen("A"), "neu": seen(None, None, "lan")})
    assert t.clients["m"]["last_login"] == 1400
    assert t.clients["neu"]["last_login"] == 1400
    events = [(e["ts"], e["mac"], e["type"], e["prev_ap"]) for e in t.drain()[1]]
    assert events == [
        (1000, "m", "seen", None), (1030, "m", "roam", "A"), (1090, "m", "band", "B"),
        (1090, "m", "leave", None), (1400, "m", "join", None), (1400, "neu", "join", None),
    ]  # fmt: skip


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "t.db"), TZ)
    s.open()
    yield s
    s.close()


def test_store_periods_dst_and_merge(store):
    store.write([("k", at(2026, 3, 29, 0, 5), 10, 1, 5, 1)])
    store.write([("k", at(2026, 3, 29, 0, 5), 10, 1, 9, 1), ("k", at(2026, 3, 29, 23, 55), 5, 1, 1, 1)])
    store.write([("k", at(2025, 11, 3, 12), 100, 7, 1, 1)])
    now = at(2026, 3, 29, 23, 59)
    day = store.history("k", "day", now=now)
    assert (day["end"] - day["start"]) == 23 * 3600  # Zeitumstellung
    assert [r["down"] for r in day["rows"]] == [20, 5] and day["rows"][0]["peak_down"] == 9
    assert store.history("k", "day", -1, now=now)["rows"] == []
    assert store.history("k", "week", now=now)["total_down"] == 25
    assert store.history("k", "month", -4, now=now)["total_down"] == 100
    assert store.history("k", "year", -1, now=now)["rows"][0]["ts"] == at(2025, 11, 1)
    total = store.history("k", "total", now=now)
    assert total["total_down"] == 125 and total["step"] == 0 and len(total["rows"]) == 2
    assert store.history("fehlt", "total", now=now)["rows"] == []
    store.history("k", "year", -2000, now=now)  # kein Fehler am Rand


def test_store_purge_and_fallback(store):
    old, new = at(2026, 1, 1, 12), at(2026, 6, 1, 12)
    for key in ("client:aa", "client:aab", "port:x:1", "wan:x"):
        store.write([(key, old, 1, 1, 1, 1), (key, new, 2, 2, 1, 1)])
    store.write([], [], [{"ts": old, "mac": "aa", "type": "join", "ap": None, "band": None, "prev_ap": None, "prev_band": None}])
    total = lambda k: store.history(k, "total", now=new)["total_down"]  # noqa: E731
    store.purge(tiers=["t5m"])
    assert store.history("wan:x", "day", now=new)["step"] == 3600  # Stundenwerte springen ein
    store.purge(prefixes=["client:aa"], mac="aa")
    assert (total("client:aa"), total("client:aab")) == (0, 3)
    assert store.events(0) == []
    store.purge(before=at(2026, 3, 1))
    assert total("wan:x") == 2
    store.purge()
    assert all(t["rows"] == 0 for t in store.info()["tiers"].values())


def test_store_size_limit_keeps_daily_values(store):
    start = at(2026, 1, 1)
    store.write([(f"k{n}", start + i * 300, 9, 9, 9, 9) for n in range(5) for i in range(8000)])
    before = store.info()
    assert store.maintain({}, before["size"] // 3, start + 8000 * 300)
    after = store.info()
    assert after["size"] <= before["size"] // 3
    assert after["tiers"]["t5m"]["rows"] < before["tiers"]["t5m"]["rows"]
    assert after["tiers"]["t1d"] == before["tiers"]["t1d"]


def plan(parents=None, **changes):
    """Netz aus dem Simulator, ohne Netzwerkzugriff."""
    def switch(own, uplink, table):
        return DeviceData(ts=1, macs={own}, ports={str(p): Port(str(p), str(p)) for p in range(1, 13)}, fdb=table)

    m = sim.mac
    data = {
        "box": DeviceData(ts=1, macs={sim.BOX}, mesh=parse_mesh(sim.mesh()), wan={"connected": True}),
        "small": switch(sim.SMALL, 1, {sim.BOX: "1", sim.POE: "8", sim.REP: "8", m(20): "2", m(30): "8", m(3): "8", m(2): "1"}),
        "poe": switch(sim.POE, 1, {sim.BOX: "1", sim.SMALL: "1", sim.REP: "12", m(20): "1", m(30): "2", m(3): "12", m(50): "12"}),
    } | changes
    return topology.build(
        {k: {"name": k, "host": "", "driver": "fritz" if k == "box" else "snmp", "role": "auto", "data": d} for k, d in data.items()},
        parents,
    )


def test_topology_chain():
    p = plan()
    nodes, clients = p["nodes"], p["clients"]
    rep = f"mac:{sim.REP}"
    assert p["root"] == "box" and nodes["box"]["kind"] == "gateway"
    assert (nodes["small"]["parent"], nodes["poe"]["parent"], nodes[rep]["parent"]) == ("box", "small", "poe")
    assert nodes[rep]["link"]["port"] == "12" and nodes["small"]["link"]["uplink_port"] == "1"
    at_ = lambda n: (clients[f"mac:{sim.mac(n)}"]["parent"], clients[f"mac:{sim.mac(n)}"]["link"].get("port"))  # noqa: E731
    assert at_(20) == ("small", "2") and at_(30) == ("poe", "2")
    assert at_(3)[0] == rep and at_(2)[0] == "box"  # WLAN laut Mesh
    assert at_(50) == (rep, None)  # Kabelgerät hinter dem Repeater
    assert clients[f"mac:{sim.mac(30)}"]["link"]["sole"]


def test_topology_missing_data_and_manual_links():
    empty = DeviceData(ts=1, macs={sim.POE}, ports={"1": Port("1", "1")})
    assert plan(poe=empty)["nodes"]["poe"]["parent"] == "small"
    assert plan(poe=None)["nodes"]["poe"]["parent"] == "box"
    p = plan({"poe": "small", "small": "poe", f"mac:{sim.mac(20)}": "poe"})
    for start in p["nodes"]:  # von Hand erzeugte Schleife wird aufgelöst
        path, node = set(), start
        while node:
            assert node not in path
            path.add(node)
            node = p["nodes"][node]["parent"]
    assert p["clients"][f"mac:{sim.mac(20)}"]["parent"] == "poe"
    assert topology.build({})["root"] is None


def test_unreachable_device_keeps_its_place():
    data = {"small": DeviceData(ts=1, macs={sim.SMALL}, ports={"8": Port("8", "8")}, fdb={sim.POE: "8"}), "poe": None}
    devices = {k: {"name": k, "host": "", "driver": "snmp", "role": "auto", "data": d, "macs": {sim.POE} if k == "poe" else set()} for k, d in data.items()}
    p = topology.build(devices)
    assert p["nodes"]["poe"]["parent"] == "small" and not p["clients"]


def test_mesh_direction_and_units():
    raw = {"nodes": [
        {"uid": "c", "device_name": "c", "device_mac_address": "02:00:00:00:10:01", "is_meshed": False, "node_interfaces": [
            {"uid": "ci", "type": "WLAN", "mac_address": "02:00:00:00:10:01", "node_links": [
                {"uid": "l", "type": "WLAN", "state": "CONNECTED", "node_1_uid": "c", "node_2_uid": "b", "node_interface_1_uid": "ci",
                 "node_interface_2_uid": "bi", "cur_data_rate_rx": 200, "cur_data_rate_tx": 100, "tx_rcpi": -55, "rx_rcpi": 255}]}]},
        {"uid": "b", "device_name": "b", "device_mac_address": sim.BOX, "is_meshed": True, "mesh_role": "master", "node_interfaces": [
            {"uid": "bi", "type": "WLAN", "name": "AP:5G:0", "ssid": "s", "op_mode": "AP", "mac_address": sim.BOX, "node_links": []}]},
    ]}  # fmt: skip
    link = parse_mesh(raw)["clients"]["02:00:00:00:10:01"]["links"][0]
    # Endgerät ist Knoten 1: rx läuft von Knoten 2 (AP) zu ihm = Download
    assert (link["rate_down"], link["rate_up"], link["signal"], link["band"]) == (200_000, 100_000, -55, "5 GHz")


def test_stats_are_time_weighted(store):
    m = Meter()
    m.add_stat("stat:x:power", 0, 10, 100)
    m.add_stat("stat:x:power", 100, 40, 50)
    [(_, _, down, up, peak, _)] = m.drain()
    assert down / up / 100 == 20 and peak == 4000
    assert down / 100 / 3600 == pytest.approx(3000 / 3600)  # Wh


def test_history_difference(store):
    now = at(2026, 6, 1, 12)
    store.write([("p", now, 100, 50, 9, 9), ("p", now + 300, 70, 5, 9, 9), ("n", now, 30, 60, 9, 9)])
    day = store.history("p", "day", now=now, minus="n")
    assert [(r["down"], r["up"]) for r in day["rows"]] == [(70, 0)]  # ohne zweiten Wert keine Aussage
    assert day["total_down"] == 70
    store.write([("p", at(2026, 1, 5), 999, 999, 9, 9)])  # reicht viel weiter zurück
    assert store.history("p", "total", now=now, minus="n")["total_down"] == 140  # Tageswert: 170 - 30
    assert store.history("p", "total", now=now, minus="fehlt")["rows"] == []
