"""Simuliertes Heimnetz: FRITZ!Box samt Repeater (TR-064) und zwei Switches (SNMP).

Start: python tests/sim.py   (Ports siehe unten, alles auf 127.0.0.1)
Nur für Tests. Zugangsdaten sind Beispielwerte.
"""

from __future__ import annotations

import asyncio
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import re
import secrets
import socket
import struct
import threading
import time
from urllib.parse import parse_qs

from pysnmp.carrier.asyncio.dgram import udp
from pysnmp.entity import config, engine
from pysnmp.entity.rfc3413 import cmdrsp, context
from pysnmp.proto.api import v2c
from pysnmp.proto.rfc1905 import endOfMibView, noSuchInstance
from pysnmp.smi.instrum import AbstractMibInstrumController

FRITZ_PORT, REPEATER_PORT = 49500, 49501
SMALL_PORT, POE_PORT = 16101, 16102
SFLOW_PORT = 16343  # dorthin schickt der simulierte Switch seine Stichproben
SYSLOG_PORT = 16514
USER, PASSWORD = "test-user", "test-pass"
V3_USER, V3_AUTH, V3_PRIV = "monitor", "test-auth-1", "test-priv-1"
V3_DES = "monitor-des"  # gleiche Passwörter, aber DES
START = time.time()

BOX = "02:00:00:00:00:01"
REP = "02:00:00:00:01:01"
SMALL = "02:00:00:00:02:01"
POE = "02:00:00:00:03:01"


def mac(n: int) -> str:
    return f"02:00:00:00:10:{n:02x}"


# Nummer: (Name, Anbindung, Ort)
WIFI = {
    1: ("Handy-Anna", "roam"), 2: ("Handy-Ben", "box5"), 3: ("Tablet-Kueche", "rep5"),
    4: ("Laptop-Arbeit", "box6"), 5: ("Saugroboter", "box2"), 6: ("Waschmaschine", "rep2"),
    7: ("Steckdose-Flur", "rep2"),
}  # fmt: skip
SMALL_WIRED = {20: ("NAS", 2), 21: ("Fernseher", 3), 22: ("Spielkonsole", 4)}
POE_WIRED = {30: ("Kamera-Einfahrt", 2), 31: ("Kamera-Garten", 3), 32: ("Homeassistant", 5),
             33: ("Drucker", 7), 34: ("PC-Buero", 9), 35: ("VM-Test", 9)}  # fmt: skip
state = {"roam_to": None, "offline": set(), "dead": set(), "monitor": "ok", "dns": "ok", "log": "xml"}
# Online-Monitor: Nummer -> mittlere Rate (Byte/s). Saugroboter (5) wird nicht aufgezeichnet.
MONITORED = {1: 900_000, 2: 2_500_000, 3: 400_000, 4: 6_000_000, 6: 0, 7: 200, 20: 1_500_000, 21: 3_000_000}
SAMPLE, WINDOW = 5, 60
SIDS: set[str] = set()
CHALLENGE = "2$1000$" + "ab" * 16 + "$100$" + "cd" * 16


def wave(seed: float, low: float, high: float) -> float:
    """Gleichmäßig wachsender Zähler (Byte) mit schwankender Rate low..high (bit/s)."""
    t = time.time() - START
    mid, amp = (low + high) / 16, (high - low) / 16
    return mid * t + amp * 40 * (1 - math.cos(t / 40 + seed))


# --------------------------------------------------------------------- FRITZ


def anna_ap() -> str:
    if state["roam_to"]:
        return state["roam_to"]
    return "box5" if int((time.time() - START) / 90) % 2 == 0 else "rep5"


def mesh() -> dict:
    nodes, uid = [], iter(range(1, 9999))

    def node(name, address, meshed, role="unknown", model=""):
        n = {"uid": f"n-{next(uid)}", "device_name": name, "device_model": model,
             "device_manufacturer": "AVM" if meshed else "", "device_mac_address": address,
             "device_firmware_version": "8.25" if meshed else "", "is_meshed": meshed,
             "mesh_role": role, "node_interfaces": []}  # fmt: skip
        nodes.append(n)
        return n

    def iface(n, name, kind, address, **extra):
        i = {"uid": f"ni-{next(uid)}", "name": name, "type": kind, "mac_address": address,
             "node_links": []} | extra  # fmt: skip
        n["node_interfaces"].append(i)
        return i

    now = int(time.time())

    def link(n1, i1, n2, i2, kind, rx, tx, rcpi=255, state_="CONNECTED"):
        entry = {"uid": f"nl-{next(uid)}", "type": kind, "state": state_, "last_connected": now,
                 "node_1_uid": n1["uid"], "node_2_uid": n2["uid"],
                 "node_interface_1_uid": i1["uid"], "node_interface_2_uid": i2["uid"],
                 "cur_data_rate_rx": rx, "cur_data_rate_tx": tx, "max_data_rate_rx": 2401000,
                 "max_data_rate_tx": 2401000, "rx_rcpi": rcpi, "tx_rcpi": 255}  # fmt: skip
        i1["node_links"].append(entry)
        i2["node_links"].append(entry)

    box = node("fritz.box", BOX, True, "master", "Simulierte Box")
    rep = node("Repeater", REP, True, "slave", "Simulierter Repeater")
    radios = {}
    for n, key, base in ((box, "box", "02:00:00:00:00:1"), (rep, "rep", "02:00:00:00:01:1")):
        bands = (("2", 6, 2437000), ("5", 44, 5220000)) + ((("6", 5, 5975000),) if key == "box" else ())
        for band, channel, freq in bands:
            radios[key + band] = (n, iface(n, f"AP:{band}G:0", "WLAN", base + band, ssid="Zuhause", opmode="AP",
                                           current_channel=channel, current_channel_info={"primary_freq": freq}))  # fmt: skip
    box_lan = iface(box, "LAN:1", "LAN", BOX)
    rep_lan = iface(rep, "LAN:1", "LAN", REP)
    link(box, box_lan, rep, rep_lan, "LAN", 1000000, 1000000)
    for num, (name, place) in WIFI.items():
        c = node(name, mac(num), False)
        ci = iface(c, "UNKNOWN", "WLAN", mac(num))
        if num in state["offline"]:
            continue
        n, i = radios[anna_ap() if place == "roam" else place]
        rate = 144000 if place.endswith("2") else 1201000
        link(n, i, c, ci, "WLAN", rate, rate * 2, -50 - num * 3)
        other = radios["rep5" if n is box else "box5"]
        if place == "roam":
            link(other[0], other[1], c, ci, "WLAN", 0, 0, state_="DISCONNECTED")
    for num, (name, _) in {**SMALL_WIRED, **POE_WIRED}.items():
        c = node(name, mac(num), False)
        link(box, box_lan, c, iface(c, "eth", "LAN", mac(num)), "LAN", 1000000, 1000000)
    c = node("switch-poe", POE, False)
    link(box, box_lan, c, iface(c, "eth", "LAN", POE), "LAN", 1000000, 1000000)
    return {"schema_version": "8.7", "nodes": nodes}


def online_monitor() -> dict:
    last = int(time.time()) // SAMPLE * SAMPLE
    points = [last - SAMPLE * i for i in reversed(range(WINDOW))]
    rows = [
        {"UID": "mac" + mac(n).replace(":", ""), "landeviceUid": f"landevice{n}",
         "downstream": [int(base * (1 + 0.6 * math.sin(p / 60 + n))) for p in points],
         "upstream": [int(base / 9 * (1 + 0.6 * math.sin(p / 45 + n))) for p in points]}
        for n, base in MONITORED.items()
    ]  # fmt: skip
    return {"lastSampleTime": last, "categories": [], "devices": rows}


def system_page(page: str) -> dict:
    if state["monitor"] == "missing":
        return {}
    t = time.time()
    if page == "energy":
        return {"drain": [{"name": "Gesamtsystem", "actPerc": 41, "cumPerc": 39}, {"name": "Prozessor", "actPerc": 60}]}
    series = lambda mid, amp: [round(mid + amp * math.sin((t - 60 * i) / 200)) for i in reversed(range(20))]  # noqa: E731
    return {"cputemp": {"series": [series(62, 3)]}, "cpuutil": {"series": [series(24, 15)]},
            "ramusage": {"series": [[46] * 20, [21] * 20, [33] * 20]}}  # fmt: skip


# Lokale Verbindungen über den Switch: Quelle, Ziel, Byte/s
FLOWS = [(mac(20), mac(21), 3_000_000), (mac(20), mac(1), 1_200_000), (mac(1), mac(20), 90_000), (mac(34), mac(20), 500_000),
         (BOX, mac(1), 5_000_000)]  # fmt: skip


def sflow_datagram(flows, rate=256, seconds=1.0, egress=True) -> bytes:
    """sFlow v5; jede Stichprobe zusätzlich am Ausgang (darf nicht doppelt zählen)."""
    frame, samples = 1500, []
    for number, (src, dst, speed) in enumerate(flows, 1):
        header = raw(dst) + raw(src) + b"\x08\x00" + b"\0" * 46
        data = struct.pack("!4I", 1, frame, 4, len(header)) + header + b"\0" * (-len(header) % 4)
        record = struct.pack("!2I", 1, len(data)) + data
        for _ in range(max(1, round(speed * seconds / frame / rate))):
            for source in (number, 99) if egress else (number,):
                body = struct.pack("!8I", 1, source, rate, 0, 0, number, 99, 1) + record
                samples.append(struct.pack("!2I", 1, len(body)) + body)
    return struct.pack("!2I4s4I", 5, 1, bytes([192, 168, 178, 4]), 0, 1, 1, len(samples)) + b"".join(samples)


def send_sflow() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        while True:
            for flow in FLOWS:
                sock.sendto(sflow_datagram([flow]), ("127.0.0.1", SFLOW_PORT))
            time.sleep(1)


SYSLOG = [
    b"<190> Dec 27 19:00:01 192.168.178.4 00076 ports:  port 9 is now on-line",
    b"<190> Dec 27 19:00:02 192.168.178.4 00077 ports:  port 7 is now off-line",
    b"<188> Dec 27 19:00:03 192.168.178.4 00329 FFI:  port 3-Excessive CRC/alignment errors. See help.",
    b"<188> Dec 27 19:00:04 192.168.178.4 00419 auth:  Invalid user name/password on SSH session User 'gast' is trying to login from 192.168.178.134",
    b"<13> Jan  1 00:12:09 192.168.178.3-1 TRAPMGR[104]: traputil.c(638) 45 %% Link Up: Unit: 0 Slot: 0 Port: 4",
]


def send_syslog() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for number in range(10**9):
            sock.sendto(SYSLOG[number % len(SYSLOG)], ("127.0.0.1", SYSLOG_PORT))
            time.sleep(7)


def device_log(kind: str) -> list[tuple[str, int, str]]:
    """Gruppe, Alter in s, Text; neueste zuerst."""
    if kind != "box":
        return [("wlan", 900, "WLAN-Autokanal: Die WLAN-Kanalbelegung wird auf Basis der aktuellen Umgebung neu bewertet.")]
    since = time.strftime("%d.%m.%y %H:%M:%S", time.localtime(START - 7200))
    return [
        ("sys", 600, "Anmeldung des Benutzers test-user an der FRITZ!Box-Benutzeroberfläche von IP-Adresse 192.168.178.134."),
        ("sys", 1500, f"Anmeldung des Benutzers admin an der FRITZ!Box-Benutzeroberfläche von IP-Adresse 192.168.178.104 gescheitert (falsches Kennwort). [3 Meldungen seit {since}]"),
        ("wlan", 1800, f"WLAN-Gerät angemeldet (5 GHz), 1201 Mbit/s, Handy-Anna, IP 192.168.178.101, MAC {mac(1).upper()}."),
        ("wlan", 2400, "WLAN-Anmeldung ist gescheitert (2,4 GHz): ungültiger WLAN-Schlüssel. MAC-Adresse 02:00:00:00:99:99."),
        ("net", 40000, "Internetverbindung wurde erfolgreich hergestellt. IP-Adresse: 203.0.113.7."),
        ("net", 40060, "Internetverbindung wurde getrennt."),
        ("fon", 90000, "Anmeldung der Internetrufnummer 0000000 war nicht erfolgreich. Ursache: Gegenstelle antwortet nicht."),
        ("sys", 90100, "<img src=x onerror=alert(1)>"),
    ]  # fmt: skip


def log_text(kind: str, xml: bool) -> str:
    rows = [(g, time.strftime("%d.%m.%y", time.localtime(START - a)), time.strftime("%H:%M:%S", time.localtime(START - a)), t)
            for g, a, t in device_log(kind)]  # fmt: skip
    if not xml:
        return "\n".join(f"{d} {c} {t}" for _, d, c, t in rows)
    return "<DeviceLog><!-- filter :all-->" + "".join(
        f"<Event><id>1</id><group>{g}</group><date>{d}</date><time>{c}</time><msg>{t.replace('<', '&lt;')}</msg></Event>" for g, d, c, t in rows
    ) + "</DeviceLog>"


def dns_filter() -> dict:
    total = 471_979 + int((time.time() - START) * 3)
    lists = [("Werbung und Tracking", 241370), ("Schadsoftware", 867805)]
    return {"enabled": 1, "statistics": {"dnsQueryCount": {"blocked": 25_269 + int((time.time() - START) / 5), "total": total}},
            "filterlists": [{"UID": f"l{i}", "name": n, "url": "https://example.invalid/l.txt", "enabled": 1,
                             "status": {"isReady": 1, "entryCount": c, "lastSuccessfulUpdateTimestamp": int(START) - 82800}}
                            for i, (n, c) in enumerate(lists)], "domains": [], "clients": [], "profiles": []}  # fmt: skip


def host_xml() -> str:
    rows = [("fritz.repeater", REP, "192.168.178.2", "Ethernet"),
            ("switch-poe", POE, "192.168.178.4", "Ethernet")]  # fmt: skip
    rows += [(n, mac(i), f"192.168.178.{100 + i}", "802.11") for i, (n, _) in WIFI.items()]
    rows += [(n, mac(i), f"192.168.178.{100 + i}", "Ethernet") for i, (n, _) in {**SMALL_WIRED, **POE_WIRED}.items()]
    rows.append(("<img src=x onerror=alert(1)>", mac(60), "192.168.178.160", "Ethernet"))
    rows.append(("Altes-Handy", mac(61), "192.168.178.161", "802.11"))
    items = "".join(
        f"<Item><Index>{k}</Index><IPAddress>{ip}</IPAddress><MACAddress>{m.upper()}</MACAddress>"
        f"<Active>{int(m != mac(61) and int(m[-2:], 16) not in state['offline'])}</Active>"
        f"<HostName>{n.replace('<', '&lt;')}</HostName><InterfaceType>{t}</InterfaceType>"
        f"<X_AVM-DE_Port>0</X_AVM-DE_Port><X_AVM-DE_Speed>{1000 if t == 'Ethernet' else 0}</X_AVM-DE_Speed>"
        f"<X_AVM-DE_Guest>0</X_AVM-DE_Guest><X_AVM-DE_FriendlyName></X_AVM-DE_FriendlyName></Item>"
        for k, (n, m, ip, t) in enumerate(rows, 1)
    )
    return f"<List>{items}</List>"


def fritz_api(kind: str) -> dict:
    down, up = wave(0, 5e6, 220e6), wave(2, 1e6, 38e6)
    api = {
        ("dslforum-org", "DeviceInfo", 1): {"GetInfo": {
            "NewManufacturerName": "AVM", "NewModelName": "Simulierte Box" if kind == "box" else "Simulierter Repeater",
            "NewSoftwareVersion": "8.25", "NewSerialNumber": (BOX if kind == "box" else REP).replace(":", "").upper(),
            "NewUpTime": int(time.time() - START) + 500000},
            "GetDeviceLog": {"NewDeviceLog": log_text(kind, False).replace("<", "&lt;")},
            **({"X_AVM-DE_GetDeviceLogPath": {"NewDeviceLogPath": "/devicelog.lua?sid=1"}} if state["log"] == "xml" else {})},
        ("dslforum-org", "LANEthernetInterfaceConfig", 1): {
            "GetInfo": {"NewStatus": "Up", "NewMACAddress": BOX if kind == "box" else REP},
            "GetStatistics": {"NewBytesSent": int(wave(1, 5e6, 90e6)) % 2**32, "NewBytesReceived": int(wave(3, 1e6, 30e6)) % 2**32}},
        ("dslforum-org", "Hosts", 1): {
            "X_AVM-DE_GetHostListPath": {"NewX_AVM-DE_HostListPath": "/devicehostlist.lua?sid=1"},
            "GetHostNumberOfEntries": {"NewHostNumberOfEntries": 0},
            **({"X_AVM-DE_GetMeshListPath": {"NewX_AVM-DE_MeshListPath": "/meshlist.lua?sid=1"}} if kind == "box" else {})},
    }  # fmt: skip
    if kind == "box":
        api |= {
            ("dslforum-org", "WANCommonInterfaceConfig", 1): {"GetCommonLinkProperties": {
                "NewWANAccessType": "DSL", "NewLayer1UpstreamMaxBitRate": 46720000,
                "NewLayer1DownstreamMaxBitRate": 292032000, "NewPhysicalLinkStatus": "Up"}},
            ("dslforum-org", "WANDSLInterfaceConfig", 1): {"GetInfo": {
                "NewUpstreamNoiseMargin": 90, "NewDownstreamNoiseMargin": 110,
                "NewUpstreamAttenuation": 80, "NewDownstreamAttenuation": 140}},
            ("schemas-upnp-org", "WANCommonIFC", 1): {"GetAddonInfos": {
                "NewByteSendRate": 200000, "NewByteReceiveRate": 4000000,
                "NewX_AVM_DE_TotalBytesSent64": int(up + 9e11), "NewX_AVM_DE_TotalBytesReceived64": int(down + 7e12)}},
            ("schemas-upnp-org", "WANIPConn", 1): {
                "GetStatusInfo": {"NewConnectionStatus": "Connected", "NewUptime": int(time.time() - START) + 40000},
                "GetExternalIPAddress": {"NewExternalIPAddress": "203.0.113.7"}},
        }  # fmt: skip
    return api


def make_fritz(kind: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def reply(self, body: str, code=200, ctype="text/xml", **headers):
            raw = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            for key, value in headers.items():
                self.send_header(key.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if kind in state["dead"]:
                return self.reply("", 503)
            path = self.path.split("?")[0]
            if path == "/login_sid.lua" and kind == "box":
                return self.session("0" * 16)
            if path.startswith("/api/v0/monitor/online/") and kind == "box":
                if state["monitor"] == "missing":
                    return self.reply("", 404)
                if self.headers.get("Authorization", "").removeprefix("AVM-SID ") not in SIDS or state["monitor"] == "forbidden":
                    return self.reply("", 403)
                body = [{"id": "0", "sampleInterval": SAMPLE * 1000}] if path.endswith("subsets") else online_monitor()
                return self.reply(json.dumps(body), ctype="application/json")
            if path in ("/api/v0/beta/dnsfilter", "/api/v0/generic/dnsfilter") and kind == "box":
                if self.headers.get("Authorization", "").removeprefix("AVM-SID ") not in SIDS:
                    return self.reply('[{"code": 3001, "message": "permission denied"}]', 400, ctype="application/json")
                if state["dns"] != "ok" and "beta" in path or state["dns"] == "missing":
                    return self.reply('[{"code": 3002, "message": "permission denied"}]', 400, ctype="application/json")
                return self.reply(json.dumps(dns_filter()), ctype="application/json")
            if path == "/devicelog.lua":
                return self.reply(log_text(kind, True))
            api = fritz_api(kind)
            for file, vendor in (("/tr64desc.xml", "dslforum-org"), ("/igddesc.xml", "schemas-upnp-org")):
                if path == file:
                    services = "".join(
                        f"<service><serviceType>urn:{v}:service:{n}:{i}</serviceType><serviceId>urn:x:serviceId:{n}{i}</serviceId>"
                        f"<controlURL>/ctl/{v}/{n}/{i}</controlURL><eventSubURL>/e</eventSubURL><SCPDURL>/scpd/{v}/{n}/{i}</SCPDURL></service>"
                        for v, n, i in api if v == vendor
                    )
                    return self.reply(
                        f'<?xml version="1.0"?><root xmlns="urn:{vendor}:device-1-0"><specVersion><major>1</major><minor>0</minor></specVersion>'
                        f"<device><deviceType>x</deviceType><friendlyName>x</friendlyName><modelName>Sim</modelName><serviceList>{services}</serviceList></device></root>"
                    )
            if path.startswith("/scpd/"):
                _, _, v, n, i = path.split("/")
                actions = api[(v, n, int(i))]
                kinds = {a: ("ui8" if isinstance(x, int) else "string") for d in actions.values() for a, x in d.items()}
                return self.reply(
                    f'<?xml version="1.0"?><scpd xmlns="urn:{v}:service-1-0"><specVersion><major>1</major><minor>0</minor></specVersion><actionList>'
                    + "".join(f"<action><name>{a}</name><argumentList>" + "".join(
                        f"<argument><name>{k}</name><direction>out</direction><relatedStateVariable>V{k}</relatedStateVariable></argument>" for k in d
                    ) + "</argumentList></action>" for a, d in actions.items())
                    + "</actionList><serviceStateTable>"
                    + "".join(f"<stateVariable><name>V{k}</name><dataType>{t}</dataType></stateVariable>" for k, t in kinds.items())
                    + "</serviceStateTable></scpd>"
                )
            if path == "/devicehostlist.lua":
                return self.reply(host_xml())
            if path == "/meshlist.lua" and kind == "box":
                return self.reply(json.dumps(mesh()), ctype="application/json")
            return self.reply("", 404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
            if self.path.startswith("/login_sid.lua") and kind == "box":
                form = {k: v[0] for k, v in parse_qs(body).items()}
                if form.get("logout"):
                    SIDS.discard(form.get("sid"))
                    return self.session("0" * 16)
                _, r1, s1, r2, s2 = CHALLENGE.split("$")
                key = hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), bytes.fromhex(s1), int(r1))
                good = f"{s2}${hashlib.pbkdf2_hmac('sha256', key, bytes.fromhex(s2), int(r2)).hex()}"
                sid = "0" * 16
                if form.get("username") == USER and form.get("response") == good:
                    SIDS.add(sid := secrets.token_hex(8))
                return self.session(sid)
            if self.path == "/data.lua" and kind == "box":
                form = {k: v[0] for k, v in parse_qs(body).items()}
                if form.get("sid") not in SIDS:
                    return self.reply("<html>Anmeldung</html>", ctype="text/html")
                return self.reply(json.dumps({"data": system_page(form["page"])}), ctype="application/json")
            if self.path.endswith(".lua") or "?" in self.path:
                return self.reply("", 404)
            _, _, vendor, name, index = self.path.split("/")
            if vendor == "dslforum-org" and not self.authorized():
                return self.reply("<HTML><BODY><H1>401 Unauthorized</H1></BODY></HTML>", 401, ctype="text/html", WWW_Authenticate='Digest realm="HTTPS Access", nonce="abc123", algorithm=MD5, qop="auth"')
            action = re.search(r"<u:([\w-]+)", body)[1]
            values = fritz_api(kind)[(vendor, name, int(index))][action]
            self.reply(
                '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                f'<u:{action}Response xmlns:u="urn:{vendor}:service:{name}:{index}">'
                + "".join(f"<{k}>{v}</{k}>" for k, v in values.items())
                + f"</u:{action}Response></s:Body></s:Envelope>"
            )

        def session(self, sid: str):
            self.reply(f'<?xml version="1.0"?><SessionInfo><SID>{sid}</SID><Challenge>{CHALLENGE}</Challenge><BlockTime>0</BlockTime>'
                       f'<Rights></Rights><Users><User last="1">{USER}</User></Users></SessionInfo>')

        def authorized(self) -> bool:
            f = dict(re.findall(r'(\w+)="?([^",]+)"?', self.headers.get("Authorization", "")))
            if f.get("username") != USER:
                return False
            h = lambda t: hashlib.md5(t.encode()).hexdigest()  # noqa: E731
            expected = h(f"{h(f'{USER}:HTTPS Access:{PASSWORD}')}:{f['nonce']}:{f['nc']}:{f['cnonce']}:{f['qop']}:{h('POST:' + f['uri'])}")
            return f.get("response") == expected

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------------------------------------------------------------------- SNMP


def oid(text: str, *more: int) -> tuple[int, ...]:
    return (*map(int, text.split(".")), *more)


def raw(address: str) -> bytes:
    return bytes.fromhex(address.replace(":", ""))


def switch_table(small: bool) -> dict[tuple[int, ...], object]:
    """OID-Tabelle; der kleine Switch hat nur 32-Bit-Zähler und keine VLAN-Tabelle."""
    count, own = (16, SMALL) if small else (52, POE)
    s, i = v2c.OctetString, v2c.Integer32
    t: dict[tuple[int, ...], object] = {
        oid("1.3.6.1.2.1.1.1.0"): s("Simulated Switch, FW 1.0" if small else "Simulated PoE Switch, revision 1.0"),
        oid("1.3.6.1.2.1.1.3.0"): v2c.TimeTicks(int((time.time() - START) * 100) + 5000000),
        oid("1.3.6.1.2.1.1.5.0"): s("switch-klein" if small else "switch-poe"),
        oid("1.3.6.1.2.1.17.1.1.0"): s(hexValue=raw(own).hex()),
    }  # fmt: skip
    used = {1: 9, **{p: 0 for _, p in (SMALL_WIRED if small else POE_WIRED).values()}}
    used |= {8: 0} if small else {24: 0, 12: 0}
    for port in range(1, count + 1):
        idx = port if small else port + 100  # ifIndex ungleich Bridge-Port testen
        up = port in used
        low, high = (2e6, 60e6) if up else (0, 0)
        if port == 1:
            low, high = 5e6, 180e6
        out, inn = int(wave(port, low, high) * 0.8), int(wave(port + 5, low, high) * 0.3)
        if small:
            out, inn = (out + 2**32 - 2_000_000) % 2**32, inn % 2**32  # Überlauf testen
        ift = "1.3.6.1.2.1.2.2.1"
        t |= {
            oid(ift, 2, idx): s(f"Port {port}" if small else str(port)),
            oid(ift, 3, idx): i(6),
            oid(ift, 5, idx): v2c.Gauge32(1000000000),
            oid(ift, 6, idx): s(hexValue=raw(own[:-2] + f"{port + 16:02x}").hex()),
            oid(ift, 8, idx): i(1 if up else 2),
            oid(ift, 10, idx): v2c.Counter32(inn % 2**32),
            oid(ift, 14, idx): v2c.Counter32(3 if port == 4 else 0),
            oid(ift, 16, idx): v2c.Counter32(out % 2**32),
            oid("1.3.6.1.2.1.17.1.4.1.2", port): i(idx),
        }
        if not small:
            ifx = "1.3.6.1.2.1.31.1.1.1"
            t |= {
                oid(ifx, 1, idx): s(str(port)),
                oid(ifx, 6, idx): v2c.Counter64(inn),
                oid(ifx, 10, idx): v2c.Counter64(out),
                oid(ifx, 15, idx): v2c.Gauge32(1000 if up else 0),
                oid(ifx, 18, idx): s("Uplink" if port == 1 else ""),
                oid("1.0.8802.1.1.2.1.3.7.1.3", port): s(str(port)),
            }
            if port <= 48:
                t[oid("1.3.6.1.2.1.105.1.1.1.6.1", port)] = i(3 if port in (2, 3) else 2)
                t[oid("1.3.6.1.4.1.11.2.14.11.1.9.1.1.1.8.1", port)] = i({2: 6300, 3: 7450}.get(port, 0))
    load = 30 + round(20 * math.sin(time.time() / 90))
    if small:  # nur Standard-MIBs
        ram = "1.3.6.1.2.1.25.2.3.1"
        t |= {
            oid("1.3.6.1.2.1.25.3.3.1.2", 1): i(load // 2),
            oid(ram, 2, 1): v2c.ObjectIdentifier("1.3.6.1.2.1.25.2.1.2"), oid(ram, 5, 1): i(1000), oid(ram, 6, 1): i(620),
            oid(ram, 2, 2): v2c.ObjectIdentifier("1.3.6.1.2.1.25.2.1.4"), oid(ram, 5, 2): i(9000), oid(ram, 6, 2): i(1),
            oid("1.3.6.1.2.1.99.1.1.1.1", 7): i(8), oid("1.3.6.1.2.1.99.1.1.1.2", 7): i(9),
            oid("1.3.6.1.2.1.99.1.1.1.3", 7): i(1), oid("1.3.6.1.2.1.99.1.1.1.4", 7): i(415),
        }  # fmt: skip
    else:
        hp = "1.3.6.1.4.1.11.2.14.11"
        t |= {
            oid(hp + ".5.1.9.6.1", 0): i(load), oid(hp + ".5.1.1.2.1.1.1.5", 1): i(100_000_000),
            oid(hp + ".5.1.1.2.1.1.1.6", 1): i(55_000_000), oid(hp + ".1.2.8.1.1.3", 1): s("38C"),
        }  # fmt: skip
    # CPU- und VLAN-Schnittstelle dürfen nicht als Port erscheinen
    t |= {oid("1.3.6.1.2.1.2.2.1.2", 900): s("CPU"), oid("1.3.6.1.2.1.2.2.1.3", 900): i(53),
          oid("1.3.6.1.2.1.2.2.1.8", 900): i(1)}  # fmt: skip
    # Aufbau: Box – kleiner Switch (Port 1), dort an Port 8 der PoE-Switch, daran Repeater (12)
    macs: dict[str, int] = {BOX: 1}
    if small:
        macs |= {mac(n): p for n, (_, p) in SMALL_WIRED.items()}
        macs |= {mac(n): 8 for n in POE_WIRED} | {POE: 8, REP: 8}
    else:
        macs |= {mac(n): p for n, (_, p) in POE_WIRED.items()}
        macs |= {mac(n): 1 for n in SMALL_WIRED} | {SMALL: 1, REP: 12}
    for n, (_, place) in WIFI.items():
        at_rep = (anna_ap() if place == "roam" else place).startswith("rep")
        macs[mac(n)] = (8 if small else 12) if at_rep else 1
    for address, port in macs.items():
        if int(address[-2:], 16) in state["offline"] and address.startswith("02:00:00:00:10"):
            continue
        base = "1.3.6.1.2.1.17.4.3.1.2" if small else "1.3.6.1.2.1.17.7.1.2.2.1.2.1"
        t[oid(base, *raw(address))] = i(port)
    if not small:
        t |= {
            oid("1.3.6.1.2.1.47.1.1.1.1.5", 1): i(3),
            oid("1.3.6.1.2.1.47.1.1.1.1.10", 1): s("1.0.1"),
            oid("1.3.6.1.2.1.47.1.1.1.1.11", 1): s("SIM0001"),
            oid("1.3.6.1.2.1.47.1.1.1.1.13", 1): s("Simulierter PoE-Switch"),
            oid("1.3.6.1.2.1.105.1.3.1.1.2", 1): v2c.Gauge32(195),
            oid("1.3.6.1.2.1.105.1.3.1.1.4", 1): v2c.Gauge32(14),
            oid("1.0.8802.1.1.2.1.4.1.1.4", 0, 12, 1): i(4),
            oid("1.0.8802.1.1.2.1.4.1.1.5", 0, 12, 1): s(hexValue=raw(REP).hex()),
            oid("1.0.8802.1.1.2.1.4.1.1.9", 0, 12, 1): s("Repeater"),
        }
    return t


class Table(AbstractMibInstrumController):
    def __init__(self, small: bool) -> None:
        self.small, self.at, self.rows, self.keys = small, 0.0, {}, []

    def load(self) -> None:
        if time.time() - self.at > 0.2:
            self.rows, self.at = switch_table(self.small), time.time()
            self.keys = sorted(self.rows)

    def read_variables(self, *binds, **_):
        self.load()
        return [(o, self.rows.get(tuple(o), noSuchInstance)) for o, _v in binds]

    def read_next_variables(self, *binds, **_):
        self.load()
        result = []
        for o, _v in binds:
            key = next((k for k in self.keys if k > tuple(o)), None)
            result.append((o, endOfMibView) if key is None else (v2c.ObjectIdentifier(key), self.rows[key]))
        return result


def make_switch(small: bool, port: int) -> engine.SnmpEngine:
    eng = engine.SnmpEngine()
    config.add_transport(eng, udp.DOMAIN_NAME, udp.UdpAsyncioTransport().open_server_mode(("127.0.0.1", port)))
    if small:
        config.add_v1_system(eng, "area", "public")
        for model in (1, 2):
            config.add_vacm_user(eng, model, "area", "noAuthNoPriv", (1,), ())
    else:
        config.add_v3_user(eng, V3_USER, config.USM_AUTH_HMAC96_SHA, V3_AUTH, config.USM_PRIV_CFB128_AES, V3_PRIV)
        config.add_vacm_user(eng, 3, V3_USER, "authPriv", (1,), ())
        config.add_v3_user(eng, V3_DES, config.USM_AUTH_HMAC96_SHA, V3_AUTH, config.USM_PRIV_CBC56_DES, V3_PRIV)
        config.add_vacm_user(eng, 3, V3_DES, "authPriv", (1,), ())
    ctx = context.SnmpContext(eng)
    ctx.unregister_context_name(v2c.OctetString(b""))
    ctx.register_context_name(v2c.OctetString(b""), Table(small))
    cmdrsp.GetCommandResponder(eng, ctx)
    cmdrsp.NextCommandResponder(eng, ctx)
    cmdrsp.BulkCommandResponder(eng, ctx)
    return eng


def start() -> list:
    """Alles starten (innerhalb einer laufenden Ereignisschleife)."""
    return [make_fritz("box", FRITZ_PORT), make_fritz("rep", REPEATER_PORT),
            make_switch(True, SMALL_PORT), make_switch(False, POE_PORT)]  # fmt: skip


async def main() -> None:
    start()
    threading.Thread(target=send_sflow, daemon=True).start()
    threading.Thread(target=send_syslog, daemon=True).start()
    print("Simulation läuft", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
