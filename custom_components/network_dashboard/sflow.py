"""sFlow-v5-Empfänger: lokaler Datenverkehr je MAC-Adresse.

Der Switch schickt Stichproben der Paketköpfe. Hochgerechnet ergibt das den
Verkehr jedes Geräts, auch hinter einem Access Point. Gezählt wird nur, was durch
den Switch läuft und nicht vom oder zum Router geht.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Iterator
import logging
import struct
import time
from typing import Any

from .models import norm_mac

_LOGGER = logging.getLogger(__name__)
MAX_MACS = 4096
MAX_RATE = 1 << 24
SMOOTH = 60  # Sekunden, über die die Anzeige mittelt
SILENT = 300


class _Reader:
    """Liest XDR-Werte; ein zu kurzes Paket endet in struct.error."""

    def __init__(self, data: bytes) -> None:
        self.data, self.at = data, 0

    def ints(self, count: int = 1) -> tuple[int, ...]:
        values = struct.unpack_from(f"!{count}I", self.data, self.at)
        self.at += 4 * count
        return values

    def opaque(self) -> bytes:
        (size,) = self.ints()
        if self.at + size > len(self.data):
            raise struct.error("Länge überschreitet das Paket")
        value = self.data[self.at : self.at + size]
        self.at += (size + 3) & ~3
        return value


def parse(datagram: bytes) -> Iterator[tuple[bool | None, bytes, bytes, int]]:
    """(eingehend?, Quelle, Ziel, hochgerechnete Bytes) je Stichprobe."""
    r = _Reader(datagram)
    version, kind = r.ints(2)
    if version != 5 or kind not in (1, 2):
        return
    r.at += 4 if kind == 1 else 16
    _, _, _, samples = r.ints(4)
    for _ in range(min(samples, 512)):
        (tag,) = r.ints()
        s = _Reader(r.opaque())
        if tag == 1:
            _, source, rate, _, _, inp, out, records = s.ints(8)
            source_type, source = source >> 24, source & 0xFFFFFF
            inp_known, inp = inp >> 30 == 0, inp & 0x3FFFFFFF
            out_known, out = out >> 30 == 0, out & 0x3FFFFFFF
        elif tag == 3:
            _, source_type, source, rate, _, _, in_f, inp, out_f, out, records = s.ints(11)
            inp_known, out_known = in_f == 0, out_f == 0
        else:
            continue
        ingress: bool | None = None
        if source_type == 0:
            if inp_known and inp == source:
                ingress = True
            elif out_known and out == source:
                ingress = False
        for _ in range(min(records, 64)):
            (record,) = s.ints()
            f = _Reader(s.opaque())
            if record != 1:
                continue
            protocol, length, _ = f.ints(3)
            header = f.opaque()
            if protocol == 1 and len(header) >= 14:
                size = min(length, 65535) * min(max(rate, 1), MAX_RATE)
                yield ingress, header[6:12], header[:6], size
            break


class Collector(asyncio.DatagramProtocol):
    """Sammelt Stichproben und liefert je Abfrage die Mengen."""

    def __init__(self) -> None:
        self.allowed: set[str] = set()
        self.router: set[str] = set()  # MACs des Routers: dieser Verkehr ist Internet
        self.last = 0.0
        self.error: str | None = None
        self._transport: asyncio.DatagramTransport | None = None
        # Switch -> Richtung -> MAC -> [down, up]
        self._sums: dict[str, dict[bool, dict[str, list[int]]]] = {}
        self._ingress: set[str] = set()
        self._recent: deque[tuple[float, float, dict[str, tuple[int, int]]]] = deque()
        self._drained = time.monotonic()

    async def start(self, port: int) -> None:
        """Port öffnen; ein belegter Port stört den Rest nicht."""
        try:
            self._transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
                lambda: self, local_addr=("0.0.0.0", port)
            )
        except OSError as err:
            self.error = str(err)
            _LOGGER.error("sFlow-Port %s lässt sich nicht öffnen: %s", port, err)

    def stop(self) -> None:
        """Port schließen."""
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    @property
    def active(self) -> bool:
        """Kommen Stichproben an?"""
        return bool(self.last) and time.monotonic() - self.last < SILENT

    def datagram_received(self, data: bytes, addr: tuple[Any, ...]) -> None:
        """Nur eingerichtete Geräte dürfen Werte liefern."""
        if addr[0] not in self.allowed:
            return
        try:
            for sample in parse(data):
                self._count(addr[0], *sample)
        except struct.error:
            pass  # abgeschnittenes Paket: Rest verwerfen
        self.last = time.monotonic()

    def _count(self, agent: str, ingress: bool | None, src: bytes, dst: bytes, size: int) -> None:
        # Manche Switches ziehen dasselbe Paket am Ein- und Ausgang.
        direction = ingress is not False
        if direction:
            self._ingress.add(agent)
        source, target = norm_mac(src), norm_mac(dst)
        if source in self.router or target in self.router:
            return
        table = self._sums.setdefault(agent, {}).setdefault(direction, {})
        for mac, index in ((target, 0), (source, 1)):
            if mac is None or (mac not in table and len(table) >= MAX_MACS):
                continue
            table.setdefault(mac, [0, 0])[index] += size

    def drain(self) -> tuple[dict[str, tuple[int, int]], float]:
        """Mengen seit dem letzten Aufruf je MAC und die Dauer in Sekunden."""
        now = time.monotonic()
        elapsed, self._drained = max(1.0, now - self._drained), now
        result: dict[str, tuple[int, int]] = {}
        for agent, tables in self._sums.items():
            for mac, (down, up) in tables.get(agent in self._ingress, {}).items():
                old = result.get(mac, (0, 0))
                # Mehrere Switches sehen dasselbe Paket: größter Wert statt Summe
                result[mac] = (max(old[0], down), max(old[1], up))
        self._sums.clear()
        self._recent.append((now, elapsed, result))
        while len(self._recent) > 1 and now - self._recent[0][0] >= SMOOTH:
            self._recent.popleft()
        return result, elapsed

    def rate(self, mac: str) -> tuple[int, int]:
        """Geglättete Rate in bit/s."""
        seconds = sum(e for _, e, _ in self._recent) or 1
        sums = [sum(r.get(mac, (0, 0))[i] for _, _, r in self._recent) for i in (0, 1)]
        return int(sums[0] * 8 / seconds), int(sums[1] * 8 / seconds)
