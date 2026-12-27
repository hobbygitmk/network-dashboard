"""Auslastung, Temperatur und Leistung aus Home-Assistant-Sensoren."""

from __future__ import annotations

import math
import re

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_conversion import PowerConverter, TemperatureConverter

PATTERNS = {
    "cpu": re.compile(r"cpu|processor|prozessor", re.I),
    "ram": re.compile(r"\bram\b|memory|arbeitsspeicher", re.I),
    "disk": re.compile(r"disk|volume|storage|festplatte|datentr", re.I),
}


def read(hass: HomeAssistant, metric: str, entity_id: str) -> float | None:
    """Zahlenwert in der Einheit der Karte (%, °C, W) oder None."""
    if (state := hass.states.get(entity_id)) is None:
        return None
    try:
        value = float(state.state)
        unit = state.attributes.get("unit_of_measurement")
        if metric == "power":
            value = PowerConverter.convert(value, unit, "W")
        elif metric == "temp":
            value = TemperatureConverter.convert(value, unit, "°C")
        elif unit != "%":
            return None
    except Exception:  # noqa: BLE001 - unbekannt, nicht verfügbar oder fremde Einheit
        return None
    return value if math.isfinite(value) else None


def suggest(hass: HomeAssistant, device_ids: set[str]) -> dict[str, str]:
    """Passende Sensoren der Geräte, die Home Assistant zur MAC kennt."""
    found: dict[str, str] = {}
    registry = er.async_get(hass)
    entries = [e for i in device_ids for e in er.async_entries_for_device(registry, i)]
    for entry in sorted(entries, key=lambda e: e.entity_id):
        if entry.domain != "sensor" or (state := hass.states.get(entry.entity_id)) is None:
            continue
        unit = state.attributes.get("unit_of_measurement")
        kind = state.attributes.get("device_class")
        text = f"{entry.entity_id.replace('_', ' ')} {state.name}"
        if kind == "power":
            found.setdefault("power", entry.entity_id)
        elif kind == "temperature" and PATTERNS["cpu"].search(text):
            found.setdefault("temp", entry.entity_id)
        elif unit == "%" and kind is None:
            for metric, pattern in PATTERNS.items():
                if pattern.search(text):
                    found.setdefault(metric, entry.entity_id)
                    break
    return found
