"""Fügt die Daten aller Geräte zu einem Netzplan zusammen (reine Rechenlogik)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .models import DeviceData

Node = dict[str, Any]


def _kind(role: str, driver: str, data: DeviceData | None, mesh_role: str | None) -> str:
    if role != "auto":
        return role
    if driver == "snmp":
        return "switch"
    if mesh_role == "slave":
        return "ap"
    if mesh_role == "master":
        return "gateway"
    return "gateway" if data and data.wan and data.wan.get("connected") else "ap"


def build(
    devices: dict[str, dict[str, Any]], parents: dict[str, str] | None = None
) -> dict[str, Any]:
    """Netzplan berechnen.

    devices: id -> {name, host, driver, role, data: DeviceData | None, macs}
    parents: von Hand gesetzte Verbindungen, Knoten -> übergeordneter Knoten
    """
    parents = parents or {}
    meshes = [d["data"].mesh for d in devices.values() if d["data"] and d["data"].mesh]
    mesh = max(meshes, key=lambda m: len(m["infra"]), default={"infra": {}, "clients": {}, "links": []})
    hosts: dict[str, dict[str, Any]] = {}
    for dev in devices.values():
        for host in (dev["data"].hosts if dev["data"] else None) or []:
            known = hosts.get(host["mac"])
            # Auch ein Repeater führt eine Liste; aktive und benannte Einträge gewinnen.
            if known is None or (host["active"], bool(host["name"])) > (
                known["active"],
                bool(known["name"]),
            ):
                hosts[host["mac"]] = host
    ip_of = {m: h["ip"] for m, h in hosts.items() if h.get("ip")}
    mac_by_ip = {h["ip"]: m for m, h in hosts.items() if h.get("ip") and h["active"]}

    # ------------------------------------------------ Infrastruktur
    nodes: dict[str, Node] = {}
    owner: dict[str, str] = {}  # MAC -> Infrastrukturknoten
    mesh_owner: dict[str, str] = {}  # Haupt-MAC im Mesh -> Knoten
    for dev_id, dev in devices.items():
        data: DeviceData | None = dev["data"]
        # Bei einem Ausfall gelten die zuletzt bekannten Adressen weiter.
        macs = set(data.macs) if data else set(dev.get("macs", ()))
        if (by_ip := mac_by_ip.get(dev["host"])) is not None:
            macs.add(by_ip)
        member = next((m for m in mesh["infra"].values() if m["macs"] & macs), None)
        if member and member["mac"] not in mesh_owner:
            macs |= member["macs"]
            mesh_owner[member["mac"]] = dev_id
        else:
            member = None
        for mac in macs:
            owner.setdefault(mac, dev_id)
        main = member["mac"] if member else by_ip or next(iter(sorted(macs)), None)
        nodes[dev_id] = {
            "id": dev_id,
            "kind": _kind(dev["role"], dev["driver"], data, member and member["role"]),
            "configured": True,
            "auto_name": dev["name"],
            "model": (data.model if data else "") or (member["model"] if member else ""),
            "manufacturer": data.manufacturer if data else "",
            "firmware": (data.firmware if data else "") or (member["firmware"] if member else ""),
            "serial": data.serial if data else "",
            "uptime": data.uptime if data else None,
            "ip": ip_of.get(main or "") or dev["host"],
            "mac": main,
            "radios": member["radios"] if member else [],
        }
    for mac, member in mesh["infra"].items():
        if mac in mesh_owner:
            continue
        node_id = f"mac:{mac}"
        mesh_owner[mac] = node_id
        for item in member["macs"]:
            owner.setdefault(item, node_id)
        nodes[node_id] = {
            "id": node_id,
            "kind": "gateway" if member["role"] == "master" else "ap",
            "configured": False,
            "auto_name": member["name"] or member["model"],
            "model": member["model"],
            "manufacturer": member["manufacturer"],
            "firmware": member["firmware"],
            "serial": "",
            "uptime": None,
            "ip": next((ip_of[m] for m in sorted(member["macs"]) if m in ip_of), None),
            "mac": mac,
            "radios": member["radios"],
        }

    gateway = next((i for i, n in nodes.items() if n["kind"] == "gateway"), None)
    root = gateway or next(iter(nodes), None)
    if gateway:  # nur ein Übergang ins Internet
        for node in nodes.values():
            if node["kind"] == "gateway" and node["id"] != gateway:
                node["kind"] = "ap"

    # ------------------------------------------------ Verkabelung der Switches
    # seen[switch][port] = Infrastruktur, die der Switch dort sieht
    seen: dict[str, dict[str, set[str]]] = {}
    adjacent: dict[str, dict[str, str]] = defaultdict(dict)  # switch -> port -> Nachbar
    tables: dict[str, DeviceData] = {
        i: d["data"] for i, d in devices.items() if d["data"] and d["data"].ports and d["driver"] == "snmp"
    }
    names = {n["auto_name"].lower(): i for i, n in nodes.items() if n["auto_name"]}
    for dev_id, dev in devices.items():
        if dev["data"] and dev["data"].name:
            names.setdefault(dev["data"].name.lower(), dev_id)
    for dev_id, data in tables.items():
        ports: dict[str, set[str]] = defaultdict(set)
        for mac, port in data.fdb.items():
            if (other := owner.get(mac)) and other != dev_id:
                ports[port].add(other)
        for entry in data.lldp:
            other = owner.get(entry["mac"] or "")
            if other is None and entry["name"]:
                other = names.get(entry["name"].lower())
            if other and other != dev_id:
                ports[entry["port"]].add(other)
                adjacent[dev_id][entry["port"]] = other
        seen[dev_id] = ports

    uplink: dict[str, str | None] = {}
    for dev_id, ports in seen.items():
        uplink[dev_id] = next((p for p, s in ports.items() if root in s), None)

    def candidates(target: str) -> list[tuple[str, str]]:
        """Switches (mit Port), hinter denen target hängt."""
        return [
            (switch, port)
            for switch, ports in seen.items()
            if switch != target
            for port, found in ports.items()
            if target in found and port != uplink[switch]
        ]

    depth = {s: len(candidates(s)) for s in seen}

    links: dict[str, dict[str, Any]] = {}
    mesh_links: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for link in mesh["links"]:
        a, b = mesh_owner[link["a"]], mesh_owner[link["b"]]
        mesh_links[b].append((a, link["a_parent"]))
        mesh_links[a].append((b, link["b_parent"]))

    # Mesh-Tiefe ab dem Router, damit Verbindungen von ihm weg zeigen
    mesh_depth = {root: 0} if root else {}
    queue = [root] if root else []
    while queue:
        current = queue.pop(0)
        for other, _ in mesh_links[current]:
            if other not in mesh_depth:
                mesh_depth[other] = mesh_depth[current] + 1
                queue.append(other)

    for node_id, node in nodes.items():
        if node_id == root:
            node["parent"] = None
            continue
        parent, link = root, {"type": "lan"}
        upstream = [
            (p, i) for p, i in mesh_links[node_id]
            if mesh_depth.get(p, 99) < mesh_depth.get(node_id, 99)
        ]
        wireless = next(((p, i) for p, i in upstream if i["type"] == "wlan"), None)
        wired = next(((p, i) for p, i in upstream if i["type"] == "lan"), None)
        behind = candidates(node_id)
        direct = [
            (s, p) for s, p in behind if adjacent[s].get(p) == node_id
        ]
        if wireless and not wired:
            parent, link = wireless[0], dict(wireless[1])
        elif behind:
            switch, port = max(direct or behind, key=lambda c: depth[c[0]])
            parent, link = switch, {"type": "lan", "port": port}
        elif wired:
            parent, link = wired[0], dict(wired[1])
        elif member := mesh["clients"].get(node["mac"] or ""):
            # Switch, den das Mesh nur als Teilnehmer kennt
            if member["links"]:
                best = max(member["links"], key=lambda x: x["last_connected"] or 0)
                parent, link = mesh_owner[best["ap"]], dict(best)
        node["parent"], links[node_id] = parent, link

    for node_id, parent in parents.items():
        if node_id in nodes and parent in nodes and node_id != parent and node_id != root:
            nodes[node_id]["parent"] = parent
            port = next((p for s, p in candidates(node_id) if s == parent), None)
            links[node_id] = {"type": links[node_id]["type"], "manual": True}
            if port:
                links[node_id]["port"] = port

    # Schleifen auflösen
    for node_id in nodes:
        path, current = {node_id}, nodes[node_id]["parent"]
        while current is not None:
            if current in path:
                nodes[node_id]["parent"] = root
                links[node_id] = {"type": "lan"}
                break
            path.add(current)
            current = nodes[current]["parent"]

    # Zwischengeräte am selben Port: z. B. Repeater hinter Switch-Port 5
    behind_port: dict[tuple[str, str], str] = {}
    for node_id, node in nodes.items():
        port = links.get(node_id, {}).get("port")
        if node["parent"] and port:
            behind_port.setdefault((node["parent"], port), node_id)
        if node_id in uplink:
            links.setdefault(node_id, {"type": "lan"})["uplink_port"] = uplink[node_id]
        node["link"] = links.get(node_id)

    # ------------------------------------------------ Teilnehmer
    clients: dict[str, Node] = {}
    fdb_at: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for switch, data in tables.items():
        for mac, port in data.fdb.items():
            if mac not in owner and port != uplink[switch]:
                fdb_at[mac].append((switch, port))
    active = {m for m, h in hosts.items() if h["active"]}
    linked = {m for m, c in mesh["clients"].items() if c["links"]}
    fdb_all = {m for d in tables.values() for m in d.fdb}
    for mac in (active | linked | fdb_all) - set(owner):
        host = hosts.get(mac, {})
        member = mesh["clients"].get(mac, {"links": [], "name": ""})
        best = max(
            member["links"],
            key=lambda x: (x["last_connected"] or 0, x["rate_down"] or 0),
            default=None,
        )
        parent, link = root, {"type": "wlan" if "802.11" in host.get("type", "") else "lan"}
        if best and best["type"] == "wlan":
            parent, link = mesh_owner[best["ap"]], {k: v for k, v in best.items() if k != "ap"}
        elif fdb_at[mac]:
            switch, port = max(fdb_at[mac], key=lambda c: depth[c[0]])
            parent, link = switch, {"type": "lan", "port": port}
            if between := behind_port.get((switch, port)):
                parent, link = between, {"type": "lan"}
        elif best:
            parent, link = mesh_owner[best["ap"]], {k: v for k, v in best.items() if k != "ap"}
        if link["type"] == "lan" and host.get("speed"):
            link["speed"] = host["speed"]
        node_id = f"mac:{mac}"
        if parents.get(node_id) in nodes:
            parent, link = parents[node_id], {"type": link["type"], "manual": True}
        clients[node_id] = {
            "id": node_id,
            "kind": "client",
            "configured": False,
            "auto_name": host.get("name") or member["name"] or mac.upper(),
            "ip": host.get("ip"),
            "mac": mac,
            "guest": host.get("guest", False),
            "online": True,
            "parent": parent,
            "link": link,
        }

    # Port mit genau einem Teilnehmer: Portzähler = Durchsatz des Teilnehmers
    per_port: dict[tuple[str, str], list[str]] = defaultdict(list)
    for node_id, node in clients.items():
        if port := node["link"].get("port"):
            per_port[(node["parent"], port)].append(node_id)
    for (_, _), members in per_port.items():
        clients[members[0]]["link"]["sole"] = len(members) == 1

    return {"root": root, "gateway": gateway, "nodes": nodes, "clients": clients}
