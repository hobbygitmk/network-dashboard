"""Online-Monitor: Anmeldung, Messpunkte, Fehlerfälle."""

from nd.monitor import MonitorError, OnlineMonitor, answer, parse_dns, parse_online, parse_system
from nd.traffic import Meter
import pytest
import sim

MAC = "02:00:00:00:10:01"
UID = "mac020000001001"


def raw(last, down, up=None):
    return {"lastSampleTime": last, "devices": [{"UID": UID, "downstream": down, "upstream": up or [0] * len(down)},
                                                {"UID": "guest", "downstream": [1]}, None]}  # fmt: skip


def test_only_new_samples_count_once():
    clients, cursor = parse_online(raw(1000, [1, 2, 3]), 5, None)
    assert clients == {MAC: [(0, 3.0, 0.0)]} and cursor == 1000  # erster Abruf: nur der jüngste
    clients, cursor = parse_online(raw(1010, [2, 3, 4, 5], [0, 0, 7, 8]), 5, cursor)
    assert clients[MAC] == [(5, 4.0, 7.0), (0, 5.0, 8.0)]
    assert parse_online(raw(1010, [4, 5]), 5, cursor)[0] == {MAC: []}  # nichts Neues
    assert len(parse_online(raw(9000, [4, 5]), 5, cursor)[0][MAC]) == 2  # Lücke: nur Vorhandenes
    assert len(parse_online(raw(500, [4, 5]), 5, cursor)[0][MAC]) == 1  # Uhr zurückgestellt
    assert parse_online(raw(1_700_000_000_000, [1, 2]), 5, 1_699_999_990)[1] == 1_700_000_000
    assert parse_online(raw(1000, [None, -4]), 5, None)[0][MAC] == [(0, 0.0, 0.0)]


@pytest.mark.parametrize("bad", [None, [], {}, {"lastSampleTime": "x", "devices": []}, {"lastSampleTime": 1}])
def test_unknown_format(bad):
    with pytest.raises(MonitorError) as err:
        parse_online(bad, 5, None)
    assert err.value.state == "unsupported"


@pytest.mark.parametrize("bad", ["", "1234abcd", "2$x$00$1$00", "2$999999999$00$1$00", "2$1$zz$1$00"])
def test_unknown_challenge(bad):
    with pytest.raises(MonitorError):
        answer(bad, "x")


def test_link_rate_is_no_volume():
    m = Meter()
    m.add_peak("link:a", 10, 500, 100)
    m.add_peak("link:a", 20, 300, 200)
    assert m.drain() == [("link:a", 0, 0, 0, 500, 200)]


@pytest.fixture
def box():
    server = sim.make_fritz("box", 0)
    yield server.server_address[1]
    server.shutdown()
    server.server_close()
    sim.state["monitor"] = sim.state["dns"] = "ok"
    sim.SIDS.clear()


def monitor(port, user=sim.USER, password=sim.PASSWORD, ports=()):
    return OnlineMonitor("127.0.0.1", [*ports, port], False, user, password)


def test_session(box):
    m = monitor(box, user="", ports=[1])  # erster Port tot, Benutzer aus der Anmeldeseite
    first = m.poll()
    assert first["state"] == "ok" and first["step"] == 5
    assert set(first["clients"]) == {sim.mac(n) for n in sim.MONITORED}
    sim.SIDS.clear()  # Sitzung auf der Box abgelaufen
    assert m.poll()["state"] == "ok" and len(sim.SIDS) == 1
    m.close()
    assert not sim.SIDS  # abgemeldet


def test_failures_pause_instead_of_retrying(box):
    m = monitor(box, password="falsch")
    assert m.poll() == {"state": "auth", "step": 0, "clients": {}}
    m._password = sim.PASSWORD
    assert m.poll()["state"] == "auth"  # Pause, sonst sperrt die Box den Zugang
    for mode, expected in (("missing", "unsupported"), ("forbidden", "rights")):
        sim.state["monitor"] = mode
        assert monitor(box).poll()["state"] == expected
    assert monitor(1).poll()["state"] == "unreachable"


def test_system_values(box):
    m = monitor(box)
    stats = m.system()
    assert stats["ram"] == 67 and stats["energy"] == 41
    assert 9 <= stats["cpu"] <= 39 and 59 <= stats["temp"] <= 65
    assert m.system() is stats  # Zwischenspeicher
    sim.state["monitor"] = "missing"
    assert monitor(box).system() == {}
    assert monitor(1).system() == {}
    wrong = monitor(box, password="falsch")
    assert wrong.system() == {} and wrong.poll()["state"] == "auth"


def test_system_values_unknown_format():
    assert parse_system(None, None) == {}
    assert parse_system({"cpuutil": {"series": []}, "cputemp": {"series": [[0]]}, "ramusage": 3}, {"drain": []}) == {}


def test_dns_filter(box):
    m = monitor(box)
    first = m.dns()
    assert first["enabled"] and first["total"] >= 471979 and first["blocked"] >= 25269
    assert first["lists"][0]["entries"] == 241370 and first["lists"][0]["ready"]
    assert m.dns() is first  # Zwischenspeicher
    m._dns_at = 0
    sim.SIDS.clear()  # abgelaufene Sitzung meldet dieser Pfad als HTTP 400
    assert m.dns()["total"] >= first["total"]
    sim.state["dns"] = "generic"
    assert monitor(box).dns()["enabled"]
    sim.state["dns"] = "missing"  # Box ohne DNS-Filter
    without = monitor(box)
    assert without.dns() is None and without.poll()["state"] == "ok"
    assert monitor(1).dns() is None
    wrong = monitor(box, password="falsch")
    assert wrong.dns() is None and wrong.poll()["state"] == "auth"


def test_dns_format():
    counts = {"statistics": {"dnsQueryCount": {"blocked": "5", "total": 100.0}}}
    assert parse_dns({**counts, "enabled": 0, "filterlists": [None, {"name": "x"}]}) == {
        "enabled": False, "total": 100, "blocked": 5,
        "lists": [{"name": "x", "entries": None, "updated": None, "ready": True, "enabled": True}],
    }  # fmt: skip
    for bad in (None, [], {}, {"statistics": None}, {"statistics": {"dnsQueryCount": {"blocked": None, "total": 1}}}):
        with pytest.raises(MonitorError):
            parse_dns(bad)
