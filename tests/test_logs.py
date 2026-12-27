"""Protokolle: Formate, Einstufung, Zusammenfassen, Löschen."""

import time
from zoneinfo import ZoneInfo

from nd.fritz import FritzDriver
from nd.logs import PER_MINUTE, LogBook, SyslogReceiver, classify, parse_fritz, parse_syslog
from nd.store import Store
import pytest
import sim

TZ = ZoneInfo("Europe/Berlin")


@pytest.mark.parametrize("xml", [True, False])
def test_fritz_formats(xml):
    rows = parse_fritz(sim.log_text("box", xml), TZ)
    assert len(rows) == 8 and rows[0]["group"] == ("sys" if xml else "")
    repeated = rows[1]
    assert repeated["count"] == 3 and repeated["first"] < repeated["ts"] and "Meldungen seit" not in repeated["text"]
    assert rows[7]["text"] == "<img src=x onerror=alert(1)>"


@pytest.mark.parametrize("bad", ["", "<", "<a>", "<html><b>x</b></html>", "99.99.26 10:00:00 x", "Text ohne Datum"])
def test_fritz_garbage(bad):
    assert parse_fritz(bad, TZ) == []


def test_syslog_formats():
    found = [parse_syslog(line) for line in sim.SYSLOG]
    assert found[0] == (6, "ports", "port 9 is now on-line")
    assert found[3][:2] == (4, "auth") and found[3][2].startswith("Invalid user name/password")
    assert found[4] == (5, "TRAPMGR", "Link Up: Unit: 0 Slot: 0 Port: 4")
    new = b'<165>1 2026-12-27T19:00:00Z sw1 mgr - ID47 [x@1 a="b]c\\]"] \xef\xbb\xbfSME SSH from 192.0.2.1'
    assert parse_syslog(new)[:2] == (5, "mgr")
    assert parse_syslog(b"nur Text") == (6, "", "nur Text")
    assert parse_syslog(b"<13>") is None and parse_syslog(b"") is None
    assert parse_syslog(b"<13>a\x1b[31m\nb" + b"x" * 9000)[2].isprintable()
    assert len(parse_syslog(b"<13>" + b"x" * 9000)[2]) == 500


@pytest.mark.parametrize(("text", "expected"), [
    ("Anmeldung des Benutzers x an der FRITZ!Box-Benutzeroberfläche von IP-Adresse 192.0.2.1 gescheitert (falsches Kennwort).", ("warn", True)),
    ("WLAN-Anmeldung ist gescheitert (5 GHz): ungültiger WLAN-Schlüssel.", ("warn", True)),
    ("Anmeldung einer App des Benutzers test von IP-Adresse 192.0.2.1.", ("info", False)),
    ("Anmeldung der Internetrufnummer 0 war nicht erfolgreich.", ("warn", False)),
    ("Anmeldung beim Internetanbieter ist fehlgeschlagen.", ("warn", False)),
    ("Internetverbindung wurde getrennt.", ("warn", False)),
    ("port 7 is now off-line", ("info", False)),
    ("port-security: port 4 security violation", ("warn", True)),
    ("Neues Gerät im Netz: x", ("warn", True)),
])  # fmt: skip
def test_classify(text, expected):
    assert classify(text) == expected
    assert classify(text, 2)[0] == "bad"


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "t.db"), TZ)
    s.open()
    yield s
    s.close()


def entry(ts, text, count=1, first=None):
    return {"ts": ts, "first": first or ts, "group": "sys", "text": text, "count": count}


def test_repeats_restart_and_purge(store):
    now = int(time.time())
    book = LogBook({})
    book.fritz("box", [entry(now - 100, "a"), entry(now - 200, "b"), entry(100, "ab 1970")], now)
    store.write_logs(book.drain())
    book.fritz("box", [entry(now - 100, "a"), entry(now - 200, "b")], now)
    assert book.drain() == []  # nichts Neues
    book.fritz("box", [entry(now - 50, "a", 2, now - 100)], now)  # Box fasst Wiederholung zusammen
    store.write_logs(book.drain())
    rows = store.logs()["rows"]
    assert [(r["text"], r["count"], r["ts"]) for r in rows] == [("a", 2, now - 50), ("b", 1, now - 200)]
    fresh = LogBook(store.log_marks())  # Neustart: dieselbe Liste noch einmal
    fresh.fritz("box", [entry(now - 50, "a", 2, now - 100), entry(now - 200, "b")], now)
    store.write_logs(fresh.drain())
    assert [r["count"] for r in store.logs()["rows"]] == [2, 1]
    store.purge(prefixes=["port:box"], device="box")
    fresh = LogBook(store.log_marks())
    fresh.fritz("box", [entry(now - 50, "a", 2, now - 100)], now)
    assert fresh.drain() == [] and store.logs()["rows"] == []  # Gelöschtes kommt nicht zurück
    fresh.fritz("anderes", [entry(now - 50, "a")], now)
    assert len(fresh.drain()) == 1
    assert store.info()["tiers"]["logs"]["rows"] == 0


def test_syslog_counts_and_queries(store):
    book, now = LogBook({}), time.time() // 600 * 600
    for i in range(3):
        book.message("sw", now + i, "port 1 100%_x", "ports")
    store.write_logs(book.drain())
    book.message("sw", now + 5, "port 1 100%_x", "ports")
    book.message("sw", now + 6, "Invalid password", "auth", 4)
    book.message("", now + 7, "Neues Gerät im Netz: x")
    rows = book.drain()
    book.restore(rows)
    store.write_logs(book.drain())
    result = store.logs()
    assert [r["count"] for r in result["rows"]] == [1, 1, 4]
    assert result["day"] == {"all": 6, "warn": 2, "security": 2}
    assert [r["text"] for r in store.logs(device="sw", level="security")["rows"]] == ["Invalid password"]
    assert len(store.logs(query="100%_ ports")["rows"]) == 1 and not store.logs(query="1000_")["rows"]
    first = store.logs(limit=1)
    assert first["more"]
    rest = store.logs(limit=5, before=(first["rows"][0]["ts"], first["rows"][0]["id"]))
    assert len(rest["rows"]) == 2 and not rest["more"]
    store.maintain({"logs": 1}, 0, int(now) + 3 * 86400)
    assert store.logs()["rows"] == [] and store.log_marks()["*"] <= time.time() + 1


def test_receiver_limits():
    got = []
    r = SyslogReceiver(lambda *a: got.append(a))
    r.allowed = {"192.0.2.4": "sw"}
    assert r.state == "waiting"
    r.datagram_received(sim.SYSLOG[0], ("192.0.2.99", 1))
    assert got == [] and r.state == "waiting"
    minute = int(time.monotonic() // 60)
    r._window["192.0.2.4"] = (minute, PER_MINUTE - 1)
    for _ in range(4):
        r.datagram_received(sim.SYSLOG[0], ("192.0.2.4", 1))
    assert r.state == "ok"
    if int(time.monotonic() // 60) == minute:
        assert len(got) == 2 and "Zu viele" in got[1][3]


@pytest.mark.parametrize("mode", ["xml", "text"])
def test_driver_reads_log_and_dns(mode):
    sim.state["log"] = mode
    server = sim.make_fritz("box", 0)
    web = server.server_address[1]
    driver = FritzDriver({"host": "127.0.0.1", "port": web, "web_port": web, "username": sim.USER, "password": sim.PASSWORD, "logs": True})
    try:
        data = driver.poll()
        assert len(parse_fritz(data.log, TZ)) == 8 and not data.log_denied
        assert "Benutzeroberfläche" in data.log  # Umlaute bleiben heil
        assert data.dns["total"] > 0
        assert driver.poll().log is None  # höchstens einmal je Minute
    finally:
        driver.close()
        server.shutdown()
        server.server_close()
        sim.state["log"] = "xml"
        sim.SIDS.clear()
