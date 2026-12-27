"""sFlow: Paketformat, Zuordnung, Schutz vor Doppelzählung."""

import time

from nd.sflow import Collector, parse
import pytest
import sim

A, B, C = sim.mac(1), sim.mac(20), sim.mac(21)
SWITCH = ("192.0.2.4", 5000)


def collector(*hosts):
    c = Collector()
    c.allowed = set(hosts or [SWITCH[0]])
    c.router = {sim.BOX}
    return c


def feed(c, flows, addr=SWITCH, **kwargs):
    c.datagram_received(sim.sflow_datagram(flows, rate=100, **kwargs), addr)


def test_local_traffic_without_double_counting():
    c = collector()
    feed(c, [(A, B, 150_000), (sim.BOX, A, 9_000_000)])  # Ein- und Ausgang gemeldet, Router zählt nicht
    assert c.drain()[0] == {A: (0, 150_000), B: (150_000, 0)}
    assert c.drain()[0] == {}


def test_two_switches_see_the_same_packet():
    c = collector(SWITCH[0], "192.0.2.5")
    feed(c, [(A, B, 150_000)])
    feed(c, [(A, B, 300_000)], addr=("192.0.2.5", 1))
    assert c.drain()[0][A] == (0, 300_000)


def test_broadcast_counts_only_for_sender():
    c = collector()
    feed(c, [(A, "ff:ff:ff:ff:ff:ff", 150_000)])
    assert c.drain()[0] == {A: (0, 150_000)}


def test_foreign_and_broken_packets():
    c = collector()
    feed(c, [(A, B, 150_000)], addr=("192.0.2.99", 1))
    assert not c.active and not c.drain()[0]
    good = sim.sflow_datagram([(A, B, 150_000)])
    for size in range(0, len(good), 3):  # abgeschnitten: nie ein Absturz
        c.datagram_received(good[:size], SWITCH)
    c.datagram_received(b"\xff" * 400, SWITCH)
    c.datagram_received(b"\0\0\0\5\0\0\0\1" + b"\xff" * 400, SWITCH)
    assert list(parse(b"\0\0\0\4" + good[4:])) == []


def test_smoothed_rate():
    c = collector()
    feed(c, [(C, B, 1_500_000)])
    c._drained = time.monotonic() - 10
    c.drain()
    assert c.rate(C) == (0, pytest.approx(1_200_000, rel=0.01))
    assert c.rate(A) == (0, 0)
