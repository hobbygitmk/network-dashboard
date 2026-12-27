/*
 * Netzwerk-Dashboard-Karte für Home Assistant.
 * Daten kommen über WebSocket von der Integration "network_dashboard".
 * Namen aus dem Netz sind fremde Eingaben: Sie landen nur als Text im DOM.
 */
(() => {
  "use strict";
  const VERSION = "1.3.0";
  const API = "network_dashboard";
  const ADD_URL = "/config/integrations/integration/network_dashboard";

  // ------------------------------------------------------------- DOM-Helfer
  const SVG = "http://www.w3.org/2000/svg";
  const fill = (el, attrs, kids) => {
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k === "style" && typeof v === "object") for (const [p, x] of Object.entries(v)) el.style.setProperty(p, x);
      else if (k === "value") el.value = v;
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat(9)) if (kid != null && kid !== false) el.append(kid);
    return el;
  };
  const h = (tag, attrs, ...kids) => fill(document.createElement(tag), attrs, kids);
  const s = (tag, attrs, ...kids) => fill(document.createElementNS(SVG, tag), attrs, kids);

  // ---------------------------------------------------------------- Symbole
  const ICONS = {
    globe: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
    gateway: "M4 13h16v6H4zM7 16h.01M10 16h.01M8 13V5M16 13V5M11 9a2 2 0 0 1 2 0",
    ap: "M12 14a2 2 0 1 0 0 .01M8.5 10.5a5 5 0 0 1 7 0M5.5 7.5a9 9 0 0 1 13 0M12 16v4M8 20h8",
    switch: "M2 8h20v8H2zM5 11v2M8 11v2M11 11v2M14 11v2M18 12h1",
    wifi: "M12 18h.01M8.8 14.8a4.5 4.5 0 0 1 6.4 0M5.6 11.6a9 9 0 0 1 12.8 0M2.5 8.5a13.5 13.5 0 0 1 19 0",
    lan: "M9 3h6v5H9zM3 16h6v5H3zM15 16h6v5h-6zM12 8v4M6 16v-4h12v4",
    phone: "M8 2h8v20H8zM11 19h2",
    tablet: "M5 3h14v18H5zM11 18h2",
    laptop: "M5 5h14v10H5zM2 19h20",
    desktop: "M3 4h18v12H3zM9 20h6M12 16v4",
    tv: "M3 5h18v12H3zM8 20h8",
    printer: "M7 8V3h10v5M5 8h14v8H5zM8 13h8v8H8z",
    camera: "M3 7h12v10H3zM15 11l6-3v8l-6-3",
    server: "M4 4h16v6H4zM4 14h16v6H4zM7 7h.01M7 17h.01",
    console: "M7 8h10a5 5 0 0 1 1 10l-3-3H9l-3 3A5 5 0 0 1 7 8ZM8 11v3M6.500 12.500h3M16 12h.01",
    plug: "M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4",
    speaker: "M7 3h10v18H7zM12 16a2.500 2.500 0 1 0 0-.01M12 7h.01",
    home: "M4 11l8-7 8 7v9H4zM10 20v-6h4v6",
    device: "M4 6h16v12H4zM8 12h.01M12 12h.01M16 12h.01",
    down: "M12 5v14M6 13l6 6 6-6", up: "M12 19V5M6 11l6-6 6 6",
    close: "M6 6l12 12M18 6L6 18", edit: "M4 20h4L19 9l-4-4L4 16z", plus: "M12 5v14M5 12h14", minus: "M5 12h14",
    left: "M15 5l-7 7 7 7", right: "M9 5l7 7-7 7", fit: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5",
    warn: "M12 4L2 20h20zM12 10v5M12 17.500h.01", check: "M5 12l5 5L19 7", trash: "M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13",
    cpu: "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4", temp: "M10 14V5a2 2 0 0 1 4 0v9a4 4 0 1 1-4 0", bolt: "M13 3L5 14h6l-1 7 8-11h-6z",
    shield: "M12 3l8 3v6c0 5-3.500 8-8 9-4.500-1-8-4-8-9V6zM9 12l2 2 4-4", alarm: "M12 3l8 3v6c0 5-3.500 8-8 9-4.500-1-8-4-8-9V6ZM12 8v4M12 15.500h.01", info: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM12 11v5M12 8h.01",
    roam: "M4 8h13l-3-3M20 16H7l3 3", table: "M4 5h16v14H4zM4 10h16M4 15h16M10 5v14",
  };
  const icon = (name, size = 20) =>
    s("svg", { viewBox: "0 0 24 24", width: size, height: size, class: "ic", "aria-hidden": "true" },
      s("path", { d: ICONS[name] || ICONS.device }));
  const CLIENT_ICONS = {
    phone: "Smartphone", tablet: "Tablet", laptop: "Laptop", desktop: "PC", server: "Server/NAS", tv: "Fernseher",
    console: "Spielkonsole", printer: "Drucker", camera: "Kamera", plug: "Steckdose", speaker: "Lautsprecher",
    home: "Smart Home", wifi: "WLAN-Gerät", device: "Sonstiges Gerät",
  };
  const GUESS = [
    ["phone", /handy|phone|smartphone/i], ["tablet", /tablet|pad\b/i], ["laptop", /laptop|notebook|book\b/i],
    ["printer", /drucker|printer/i], ["camera", /kamera|camera|\bcam\b|doorbell|klingel/i], ["tv", /fernseh|\btv\b|\btv-|-tv\b/i],
    ["console", /konsole|console/i], ["server", /\bnas\b|server|\bvm\b/i], ["plug", /steckdose|plug|socket/i],
    ["speaker", /speaker|lautsprecher|audio/i], ["home", /homeassistant|home-assistant|smarthome/i], ["desktop", /\bpc\b|desktop/i],
  ];
  const iconOf = (n) => {
    if (n.custom?.icon) return n.custom.icon;
    if (n.kind !== "client") return n.kind;
    const hit = GUESS.find(([, re]) => re.test(n.name));
    return hit ? hit[0] : n.link?.type === "wlan" ? "wifi" : "device";
  };
  const KIND = { gateway: "Router", switch: "Switch", ap: "Repeater / Access Point", client: "Endgerät" };

  // ------------------------------------------------------------ Formatierung
  const LOC = "de-DE";
  const num = (v, d = 1) => v.toLocaleString(LOC, { maximumFractionDigits: d });
  const scale = (v, base, units) => {
    let i = 0;
    while (v >= base && i < units.length - 1) { v /= base; i++; }
    return `${num(v, v < 10 && i ? 1 : 0)} ${units[i]}`;
  };
  const RATE = ["bit/s", "kbit/s", "Mbit/s", "Gbit/s", "Tbit/s"], BYTES = ["B", "kB", "MB", "GB", "TB", "PB"];
  const rate = (v) => (v == null ? "–" : scale(v, 1000, RATE));
  const bytes = (v) => (v == null ? "–" : scale(v, 1000, BYTES));
  const day = (ts, o) => new Date(ts * 1000).toLocaleDateString(LOC, o);
  const clock = (ts) => new Date(ts * 1000).toLocaleTimeString(LOC, { hour: "2-digit", minute: "2-digit" });
  const stamp = (ts) => (ts ? `${day(ts, { day: "2-digit", month: "2-digit", year: "numeric" })}, ${clock(ts)}` : "–");
  const span = (sec) => {
    if (sec == null) return "–";
    const d = Math.floor(sec / 86400), hr = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
    return d ? `${d} T ${hr} Std` : hr ? `${hr} Std ${m} Min` : `${m} Min`;
  };
  const signalText = (dbm) => (dbm >= -60 ? "sehr gut" : dbm >= -67 ? "gut" : dbm >= -75 ? "mittel" : "schwach");
  const signalBars = (dbm) => (dbm >= -60 ? 4 : dbm >= -67 ? 3 : dbm >= -75 ? 2 : 1);
  // Was eine Kachel zeigt. link ist die ausgehandelte Funkrate, kein Durchsatz.
  const SOURCES = {
    wan: ["traffic", "Internet"], port: ["traffic", "Gesamter Verkehr"], lan: ["local", "Lokal"], net: ["inet", "Internet"], link: ["linkrate", "WLAN-Verbindungsrate"], dns: ["dns", "DNS-Filter"],
  };
  const share = (part, all) => `${num(all ? (part / all) * 100 : 0, 1)} %`, count = (v) => num(v, 0);
  const GROUPS = { sys: "System", net: "Internet", fon: "Telefonie", wlan: "WLAN", usb: "USB" };
  const pc = (v) => `${num(v, 0)} %`, watt = (v) => (v >= 1000 ? `${num(v / 1000, 2)} kW` : `${num(v, v < 10 ? 1 : 0)} W`), grad = (v) => `${num(v, 0)} °C`;
  const energy = (wh) => (wh >= 1000 ? `${num(wh / 1000, 2)} kWh` : `${num(wh, wh < 10 ? 1 : 0)} Wh`);
  const STATS = {
    cpu: ["CPU", pc, [70, 90]], ram: ["RAM", pc, [80, 95]], disk: ["Speicherplatz", pc, [80, 95]], temp: ["Temperatur", grad, [75, 90]],
    power: ["Leistung", watt], energy: ["Energiebedarf", pc],
  };
  // Farbe nur bei Auffälligkeit, sonst neutral
  const level = (id, v) => { const l = STATS[id][2]; return !l || v < l[0] ? "var(--down)" : v < l[1] ? "var(--warn)" : "var(--bad)"; };
  const LENSES = { traffic: "Durchsatz", local: "Lokal", load: "Auslastung", power: "Strom" };
  const PERIODS = { day: "Tag", week: "Woche", month: "Monat", year: "Jahr", total: "Gesamt" };

  const CSS = `
  :host{display:block;--down:#257de0;--up:#f47230;--good:#0aac23;--warn:#fbb315;--bad:#dc3c3d;
    --ink:var(--primary-text-color,#191919);--ink2:var(--secondary-text-color,#666);
    --surface:var(--ha-card-background,var(--card-background-color,#fff));--plane:#f4f6f9;--line:#dfe3e9;--wire:#b9c2cf;--hover:#eaf2fc;
    --c1:#257de0;--c2:#f47230;--c3:#00b894;--c4:#f2a600;--c5:#ee7fac;--c6:#008a17;--c7:#6a4ce2;--c8:#ec4647}
  :host([dark]){--down:#338ced;--up:#e76624;--plane:#101214;--line:#2f3338;--wire:#4a525c;--hover:#22303f;
    --c1:#338ced;--c2:#e76624;--c3:#00a888;--c4:#d28e05;--c5:#e24d8b;--c6:#0aac23;--c7:#9887ef;--c8:#eb6263}
  *{box-sizing:border-box}
  ha-card,.card{display:block;position:relative;overflow:hidden;background:var(--surface);color:var(--ink);
    border-radius:var(--ha-card-border-radius,12px);font-size:14px;line-height:1.4}
  button,input,select{font:inherit;color:inherit}
  button{background:none;border:0;cursor:pointer;padding:0;text-align:inherit}
  :focus-visible{outline:2px solid var(--down);outline-offset:2px}
  .ic{fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;flex:none}
  header{display:flex;flex-wrap:wrap;gap:8px 20px;align-items:center;padding:14px 18px 0}
  h2{font-size:19px;font-weight:600;margin:0;flex:1 1 auto}
  h3{font-size:15px;font-weight:600;margin:22px 0 8px}
  .tabs{display:flex;gap:2px;overflow-x:auto;padding:8px 12px 0;border-bottom:1px solid var(--line)}
  .tabs button{padding:9px 12px;color:var(--ink2);white-space:nowrap;border-bottom:2px solid transparent}
  .tabs button[aria-selected=true]{color:var(--ink);border-color:var(--down);font-weight:600}
  .btn{display:inline-flex;align-items:center;gap:6px;padding:7px 12px;border:1px solid var(--line);border-radius:8px;background:var(--surface);text-decoration:none;color:var(--ink);white-space:nowrap}
  .btn:hover{background:var(--hover)}.btn.main{background:#1f6fcb;border-color:#1f6fcb;color:#fff}.btn.main:hover{background:#1a60b1}
  .btn.danger{background:var(--bad);border-color:var(--bad);color:#fff}.btn.icon{padding:7px}.btn:disabled{opacity:.4;cursor:default}
  .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(138px,1fr));gap:0;padding:12px 18px 14px}
  .kpi{padding:4px 16px 4px 0}.kpi small{color:var(--ink2);display:flex;gap:5px;align-items:center}
  button.kpi{border-radius:8px;display:block;align-self:start}button.kpi:hover b{color:var(--down)}
  .kpi b{font-size:21px;font-weight:600;display:block;font-variant-numeric:tabular-nums}
  .meter{height:4px;border-radius:2px;background:var(--line);margin-top:5px;max-width:170px;overflow:hidden}.meter i{display:block;height:100%;border-radius:2px}
  .dot{width:9px;height:9px;border-radius:50%;background:var(--good);flex:none;display:inline-block}.dot.off{background:var(--bad)}.dot.idle{background:var(--ink2)}
  .body{background:var(--plane);min-height:300px;position:relative}
  .pad{padding:16px 18px 22px}
  .panel{background:var(--surface);border-radius:10px;padding:14px 16px}
  .map{overflow:auto;position:relative}
  .stage{position:relative;transform-origin:0 0}
  .stage svg.wires{position:absolute;inset:0;pointer-events:none;overflow:visible}
  .wire{fill:none;stroke:var(--wire);stroke-width:2}.wire.wlan{stroke-dasharray:3 5}
  .flow{fill:none;stroke:var(--down);stroke-width:2.500;stroke-linecap:round;stroke-dasharray:1 13;animation:flow var(--t) linear infinite}
  .flow.u{stroke:var(--up);animation-direction:reverse}
  @keyframes flow{to{stroke-dashoffset:-28}}
  @media (prefers-reduced-motion:reduce){.flow{animation:none}}
  .node{position:absolute;display:flex;gap:10px;align-items:center;background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:8px 10px;box-shadow:0 1px 3px #0000000f}
  .node:hover,.pill:hover{border-color:var(--down);background:var(--hover)}
  .node.sel,.pill.sel{border-color:var(--down);box-shadow:0 0 0 1px var(--down)}
  .node .art{width:42px;height:42px;border-radius:10px;background:var(--plane);display:grid;place-items:center;flex:none;position:relative}
  .node .art .dot{position:absolute;right:-3px;bottom:-3px;border:2px solid var(--surface);width:13px;height:13px}
  .t{min-width:0;flex:1}.t b,.t span{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .t b{font-weight:600}.t span{font-size:12px;color:var(--ink2);font-variant-numeric:tabular-nums}
  .group{position:absolute;border:1px solid var(--line);border-radius:12px;background:color-mix(in srgb,var(--surface) 55%,transparent)}
  .group>button.head{display:flex;gap:6px;align-items:center;font-size:12px;color:var(--ink2);padding:0 10px;height:28px;width:100%}
  .pill{position:absolute;display:flex;gap:7px;align-items:center;height:34px;padding:0 9px;background:var(--surface);border:1px solid var(--line);border-radius:8px}
  .pill .t b{font-weight:500;font-size:13px}.pill em{font-style:normal;font-size:11.500px;color:var(--ink2);white-space:nowrap;font-variant-numeric:tabular-nums}
  .port-tag{position:absolute;font-size:11px;color:var(--ink2);background:var(--plane);padding:0 4px;border-radius:4px;transform:translate(-50%,-50%);white-space:nowrap}
  .zoom{position:absolute;right:12px;bottom:12px;display:flex;gap:4px;z-index:2}
  .lens{padding:10px 18px 0;display:flex}
  .faint{opacity:.55}
  .tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(126px,1fr));gap:8px;margin-top:14px}
  .tile{border:1px solid var(--line);border-radius:10px;padding:9px 11px;min-width:0;display:block;width:100%}
  .tile:hover{background:var(--hover)}.tile[aria-pressed=true]{border-color:var(--down);box-shadow:0 0 0 1px var(--down)}
  .tile small{display:block;color:var(--ink2);font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .tile b{display:block;font-size:17px;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap}
  .tile b+b{font-size:13px;font-weight:500;color:var(--ink2)}
  .ring{position:absolute;inset:-3px;width:48px;height:48px;transform:rotate(-90deg)}.ring circle{fill:none;stroke-width:3;stroke:var(--line)}
  .legend{display:flex;flex-wrap:wrap;gap:4px 14px;color:var(--ink2);font-size:12px;align-items:center}
  .legend i{width:12px;height:12px;border-radius:3px;display:inline-block;margin-right:5px;vertical-align:-1px}
  .legend i.l{height:3px;border-radius:2px;vertical-align:3px}
  .maplegend{padding:10px 18px;border-top:1px solid var(--line)}
  .tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
  input[type=text],input[type=search],select{padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--surface);min-width:0;max-width:100%}
  .seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--surface)}
  .seg button{padding:7px 11px}.seg button+button{border-left:1px solid var(--line)}.seg button[aria-pressed=true]{background:var(--hover);font-weight:600}
  .scroll{overflow-x:auto}
  table{width:100%;border-collapse:collapse}th{font-size:12px;color:var(--ink2);font-weight:500;text-align:left;white-space:nowrap}
  th button{color:inherit;font-weight:inherit}th[aria-sort] button{color:var(--ink);font-weight:600}
  td,th{padding:8px 10px 8px 0;border-bottom:1px solid var(--line)}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
  tr.click{cursor:pointer}tr.click:hover td{background:var(--hover)}
  td .who{display:flex;gap:8px;align-items:center;font-weight:500}
  .drawer{position:absolute;top:0;right:0;bottom:0;width:min(460px,100%);background:var(--surface);border-left:1px solid var(--line);z-index:5;overflow-y:auto;padding:16px 18px 30px;box-shadow:-8px 0 24px #0000001f}
  .drawer .top{display:flex;gap:12px;align-items:center}
  .drawer .top h4{font-size:18px;font-weight:600;margin:0;overflow-wrap:anywhere}
  dl{display:grid;grid-template-columns:minmax(120px,42%) 1fr;margin:14px 0 0}
  dt,dd{margin:0;padding:6px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}dt{color:var(--ink2);padding-right:10px}
  dt input{width:100%}dl.edit dd{padding-top:14px}
  .note{display:flex;gap:9px;padding:10px 12px;border-radius:8px;background:var(--plane);margin-top:12px;color:var(--ink)}
  .note .ic{color:var(--ink2);margin-top:1px}.note.bad .ic{color:var(--bad)}
  .face{display:grid;grid-auto-flow:column;grid-template-rows:auto auto;gap:4px;overflow-x:auto;padding:10px;background:var(--plane);border-radius:10px;justify-content:start}
  .port{width:34px;height:32px;border-radius:5px;border:1px solid var(--wire);display:grid;place-items:center;font-size:11px;position:relative;background:var(--surface);color:var(--ink2)}
  .port.up{background:#0b7a1c;border-color:#0b7a1c;color:#fff}.port.slow{background:#8a5a00;border-color:#8a5a00;color:#fff}
  .port.link{box-shadow:0 0 0 2px var(--down)}.port .p{position:absolute;right:1px;top:-2px;font-size:10px}
  .face.one{grid-template-rows:auto}
  .chart{position:relative}.chart svg{display:block;width:100%;touch-action:pan-y}
  .chart text{fill:var(--ink2);font-size:11px}.grid{stroke:var(--line)}.tip{position:absolute;pointer-events:none;background:var(--surface);border:1px solid var(--line);border-radius:8px;padding:7px 10px;font-size:12px;box-shadow:0 4px 14px #0003;white-space:nowrap;z-index:3}
  .tip b{font-variant-numeric:tabular-nums}.tip i{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:6px;vertical-align:3px}
  .loading{opacity:.45}.empty{color:var(--ink2);padding:34px 12px;text-align:center}
  .sum{display:flex;flex-wrap:wrap;gap:4px 24px;margin:10px 0}.sum b{font-size:17px;font-weight:600;display:block;font-variant-numeric:tabular-nums}.sum small{color:var(--ink2)}
  .lane{display:grid;grid-template-columns:minmax(90px,170px) 1fr;gap:10px;align-items:center;padding:5px 0}
  .lane>button{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500}
  .track{position:relative;height:22px;background:var(--plane);border-radius:4px}
  .track button{position:absolute;top:0;height:22px;border-radius:4px;overflow:hidden;border-right:2px solid var(--surface)}
  .axis{display:flex;justify-content:space-between;color:var(--ink2);font-size:11px}
  .log{list-style:none;margin:0;padding:0}.log li{display:flex;gap:10px;padding:7px 0;border-bottom:1px solid var(--line);align-items:center}.log time{color:var(--ink2);white-space:nowrap;font-variant-numeric:tabular-nums}
  .msgs{list-style:none;margin:0;padding:0}.msgs li{display:grid;grid-template-columns:62px 18px minmax(90px,150px) 1fr;gap:10px;padding:8px 0;border-bottom:1px solid var(--line);align-items:start}
  .msgs li.day{display:block;padding:14px 0 6px;font-weight:600}.msgs time{color:var(--ink2);font-variant-numeric:tabular-nums}.msgs .src{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500}
  .msgs p{margin:0;overflow-wrap:anywhere}.msgs p button{color:var(--down)}.msgs small{color:var(--ink2);margin-left:6px;white-space:nowrap}.msgs .ic{margin-top:1px;color:var(--wire)}.msgs .warn .ic{color:var(--warn)}.msgs .bad .ic{color:var(--bad)}
  .msgs.slim li:not(.day){grid-template-columns:auto 18px 1fr}.msgs.slim .src{display:none}
  .sig{display:inline-flex;gap:1.500px;align-items:flex-end;height:11px}.sig i{width:3px;background:var(--wire);border-radius:1px}.sig i.on{background:var(--ink)}
  @media (max-width:720px){.kpi b{font-size:18px}.kpis{grid-template-columns:1fr 1fr}.hide-s{display:none}.lane{grid-template-columns:90px 1fr}.msgs li:not(.day){grid-template-columns:46px 18px 1fr;row-gap:2px}.msgs .src{grid-column:3}.msgs p{grid-column:3}.msgs.slim p{grid-column:auto}}
  `;

  const signal = (dbm) => {
    const n = signalBars(dbm);
    return h("span", { class: "sig", title: `${dbm} dBm, ${signalText(dbm)}` },
      [1, 2, 3, 4].map((i) => h("i", { class: i <= n ? "on" : "", style: { height: `${i * 25}%` } })));
  };

  // ------------------------------------------------------------- Diagramm
  function niceMax(v) {
    if (!(v > 0)) return 1;
    const p = 10 ** Math.floor(Math.log10(v));
    return [1, 2, 3, 4, 5, 8, 10].find((m) => m * p >= v) * p;
  }

  // Vorgaben je Messart: Reihen, Umrechnung, Format, Kennzahlen
  const TRAFFIC = [["down", "var(--down)", "Download"], ["up", "var(--up)", "Upload"]];
  function specOf(src, mode) {
    if (src.stat) {
      const [label, fmt] = STATS[src.stat], use = src.stat === "power" && mode === "amount";
      return use ? { series: [["down", "var(--down)", "Verbrauch"]], val: (r) => r.down / 360000, fmt: energy, bars: true }
        : { series: [["down", "var(--down)", label]], val: (r) => r.down / Math.max(1, r.up) / 100, fmt, top: fmt === pc ? 100 : 0, peak: (r) => fmt(r.peak_down / 100) };
    }
    if (src.kind === "dns") return mode === "amount" ? { series: [["down", "var(--down)", "Alle Anfragen"], ["up", "var(--up)", "Geblockt"]], val: (r, k) => r[k], fmt: count, bars: true }
      : { series: [["up", "var(--down)", "Geblockt"]], val: (r) => (r.down ? (r.up / r.down) * 100 : 0), fmt: (v) => `${num(v, 1)} %` };
    if (src.kind === "link") return { series: TRAFFIC, val: (r, k) => r[`peak_${k}`], fmt: rate };
    if (mode === "amount") return { series: TRAFFIC, val: (r, k) => r[k], fmt: bytes, bars: true, peak: src.minus ? null : (r) => `${rate(r.peak_down)} / ${rate(r.peak_up)}` };
    return { series: TRAFFIC, val: (r, k, sec) => (r[k] * 8) / sec, fmt: rate, peak: src.minus ? null : (r) => `${rate(r.peak_down)} / ${rate(r.peak_up)}` };
  }
  function chart(data, width, spec) {
    const W = Math.max(260, width), H = 210, L = 66, R = 8, T = 10, B = 24;
    const rows = data.rows, lines = !spec.bars && data.step > 0;
    const seconds = (r) => data.step || new Date(new Date(r.ts * 1000).getFullYear(), new Date(r.ts * 1000).getMonth() + 1, 0).getDate() * 86400;
    // Der laufende Abschnitt ist noch nicht voll: durch die bisherige Dauer teilen
    const lasted = (r) => Math.max(60, Math.min(seconds(r), Date.now() / 1000 - r.ts));
    const { series, fmt } = spec, val = (r, k) => spec.val(r, k, lasted(r));
    const top = spec.top || niceMax(Math.max(0, ...rows.flatMap((r) => series.map(([k]) => val(r, k)))));
    const x = (ts) => L + ((ts - data.start) / (data.end - data.start)) * (W - L - R);
    const y = (v) => H - B - (Math.max(0, v) / top) * (H - T - B);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, height: H, role: "img", tabindex: "0", "aria-label": "Datenverlauf, Werte mit den Pfeiltasten oder in der Tabelle" });
    for (const f of [0, 0.5, 1]) {
      svg.append(s("line", { class: "grid", x1: L, x2: W - R, y1: y(top * f), y2: y(top * f) }),
        s("text", { x: L - 7, y: y(top * f) + 4, "text-anchor": "end" }, fmt(top * f)));
    }
    // Achsenbeschriftung
    const ticks = [], d0 = new Date(data.start * 1000), days = (data.end - data.start) / 86400;
    const push = (d, text) => { const ts = d.getTime() / 1000; if (ts < data.end) ticks.push([ts, text]); };
    if (data.period === "day") for (let i = 0; i < 24; i += W < 420 ? 6 : 4) push(new Date(d0.getFullYear(), d0.getMonth(), d0.getDate(), i), `${i} Uhr`);
    else if (data.period === "week") for (let i = 0; i < 7; i++) { const d = new Date(d0.getFullYear(), d0.getMonth(), d0.getDate() + i); push(d, d.toLocaleDateString(LOC, { weekday: "short" })); }
    else if (data.step === 0) {
      const months = Math.max(1, Math.round(days / 30.4)), every = Math.ceil(months / Math.max(2, Math.floor((W - L) / 48)));
      for (let i = 0; i < months; i += every) { const d = new Date(d0.getFullYear(), d0.getMonth() + i, 1); push(d, d.toLocaleDateString(LOC, months > 12 ? { month: "short", year: "2-digit" } : { month: "short" })); }
    } else { const every = Math.max(1, Math.ceil(days / Math.max(2, Math.floor((W - L) / 52)))); for (let i = 0; i < days; i += every) { const d = new Date(d0.getFullYear(), d0.getMonth(), d0.getDate() + i); push(d, d.toLocaleDateString(LOC, { day: "numeric", month: "numeric" })); } }
    for (const [ts, text] of ticks) svg.append(s("text", { x: x(ts), y: H - 7, "text-anchor": "start" }, text));

    const mid = (r) => x(r.ts + seconds(r) / 2);
    if (lines) {
      const runs = [];
      rows.forEach((r, i) => { if (!i || r.ts - rows[i - 1].ts > data.step * 1.5) runs.push([]); runs[runs.length - 1].push(r); });
      for (const [k, color] of series) for (const run of runs) {
        const pts = run.map((r) => `${mid(r).toFixed(1)},${y(val(r, k)).toFixed(1)}`);
        if (run.length === 1) { svg.append(s("circle", { cx: mid(run[0]), cy: y(val(run[0], k)), r: 2.5, fill: color })); continue; }
        if (k === "down") svg.append(s("path", { d: `M${mid(run[0])},${y(0)}L${pts.join("L")}L${mid(run[run.length - 1])},${y(0)}Z`, fill: color, opacity: 0.1 }));
        svg.append(s("polyline", { points: pts.join(" "), fill: "none", stroke: color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
      }
    } else {
      for (const r of rows) {
        const slot = (seconds(r) / (data.end - data.start)) * (W - L - R), w = Math.max(1.5, Math.min(18, (slot - 6) / series.length));
        series.forEach(([k, color], i) => {
          const v = val(r, k), hgt = y(0) - y(v), q = Math.min(4, w / 2, hgt), x0 = mid(r) + (i - series.length / 2) * (w + 2) + 1;
          if (v > 0) svg.append(s("path", { fill: color, d: `M${x0},${y(0)}v${-(hgt - q)}q0,${-q} ${q},${-q}h${w - 2 * q}q${q},0 ${q},${q}v${hgt - q}z` }));
        });
      }
    }
    const cross = s("line", { class: "grid", y1: T, y2: H - B, style: "stroke:var(--ink2)", visibility: "hidden" });
    svg.append(cross);
    const box = h("div", { class: "chart" }, svg), tip = h("div", { class: "tip", hidden: true });
    box.append(tip);
    let at = -1;
    const title = (r) => data.step === 300 ? `${day(r.ts, { day: "numeric", month: "short" })}, ${clock(r.ts)}` : data.step === 3600 ? `${day(r.ts, { weekday: "short", day: "numeric", month: "short" })}, ${clock(r.ts)}`
      : data.step ? day(r.ts, { weekday: "short", day: "numeric", month: "long", year: "numeric" }) : day(r.ts, { month: "long", year: "numeric" });
    const show = (i) => {
      if (!rows[i]) return;
      at = i;
      const r = rows[i], px = (mid(r) / W) * svg.clientWidth;
      cross.setAttribute("x1", mid(r)); cross.setAttribute("x2", mid(r)); cross.setAttribute("visibility", "visible");
      tip.replaceChildren(h("div", {}, title(r)), ...series.map(([k, color, label]) => h("div", {}, h("i", { style: { background: color } }), h("b", {}, fmt(val(r, k))), ` ${label}`)),
        spec.peak ? h("div", { style: { color: "var(--ink2)" } }, `Spitze ${spec.peak(r)}`) : "");
      tip.hidden = false;
      tip.style.top = "8px";
      tip.style.left = `${Math.max(0, px > svg.clientWidth / 2 ? px - tip.offsetWidth - 12 : px + 12)}px`;
    };
    const hide = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); };
    svg.addEventListener("pointermove", (e) => {
      const b = svg.getBoundingClientRect(), px = ((e.clientX - b.left) / b.width) * W;
      let best = -1, dist = 1e9;
      rows.forEach((r, i) => { const d = Math.abs(mid(r) - px); if (d < dist) { dist = d; best = i; } });
      show(best);
    });
    svg.addEventListener("pointerleave", hide);
    svg.addEventListener("blur", hide);
    svg.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (step) { e.preventDefault(); show(Math.max(0, Math.min(rows.length - 1, at < 0 ? rows.length - 1 : at + step))); }
    });
    return { box, title, val, fmt };
  }

  // ----------------------------------------------------------------- Karte
  class NetworkDashboardCard extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this.tab = "map";
      this.selected = null;
      this.editing = false;
      this.zoom = null;
      this.closed = null; // zugeklappte Gruppen; null = Vorgabe nach Breite
      this.list = { q: "", filter: "all", sort: "name", dir: 1 };
      this.roam = { hours: 24, only: true };
      this.hist = {};
      this.logs = { level: "all", device: "", q: "" };
      this.lens = "traffic";
      this.width = 0;
    }

    static getStubConfig() { return { title: "Netzwerk" }; }
    static getConfigForm() {
      return {
        schema: [
          { name: "title", selector: { text: {} } },
          { name: "show_clients", default: true, selector: { boolean: {} } },
          { name: "default_tab", selector: { select: { mode: "dropdown", options: Object.entries(TABS).map(([value, label]) => ({ value, label })) } } },
        ],
        computeLabel: (f) => ({ title: "Titel", show_clients: "Endgeräte im Netzplan zeigen", default_tab: "Startansicht" })[f.name],
      };
    }
    setConfig(config) {
      if (config.default_tab && !TABS[config.default_tab]) throw new Error("default_tab: unbekannte Ansicht");
      this.config = { title: "Netzwerk", show_clients: true, ...config };
      if (!this.ready) this.tab = config.default_tab || "map";
      if (this.ready) this.render();
    }
    getCardSize() { return 12; }
    getGridOptions() { return { columns: "full", min_columns: 6 }; }

    set hass(hass) {
      const first = !this._hass;
      this._hass = hass;
      this.toggleAttribute("dark", !!hass.themes?.darkMode);
      if (first && this.isConnected) this.start();
    }
    connectedCallback() {
      if (!this.ready) this.build();
      this.onEscape = (ev) => { if (ev.key === "Escape" && this.selected) this.select(null); };
      window.addEventListener("keydown", this.onEscape);
      this.resize = new ResizeObserver(([e]) => {
        const w = Math.round(e.contentRect.width);
        if (w && Math.abs(w - this.width) > 4) { this.width = w; requestAnimationFrame(() => this.render()); }
      });
      this.resize.observe(this);
      if (this._hass) this.start();
    }
    disconnectedCallback() {
      this.resize?.disconnect();
      window.removeEventListener("keydown", this.onEscape);
      clearInterval(this.timer);
      this.timer = null;
      this.drop();
    }
    get admin() { return !!this._hass?.user?.is_admin; }
    ws(type, data = {}) { return this._hass.callWS({ type: `${API}/${type}`, ...data }); }

    drop() {
      const unsub = this.unsub;
      this.unsub = null;
      this.session = (this.session || 0) + 1;
      unsub?.then((f) => f()).catch(() => {});
    }
    start() {
      if (this.timer) return;
      this.subscribe();
      // Nach dem Neuladen der Integration kommt über das alte Abo nichts mehr.
      this.timer = setInterval(() => {
        const limit = this.data ? Math.max(90, this.data.interval * 3) * 1000 : 10000;
        if (Date.now() - (this.heard || 0) > limit) this.subscribe();
      }, 10000);
    }
    subscribe() {
      this.drop();
      const session = this.session;
      this.heard = Date.now();
      this.unsub = this._hass.connection.subscribeMessage((snap) => {
        if (session !== this.session) return;
        this.heard = Date.now();
        this.error = null;
        this.data = snap;
        this.byId = new Map(snap.nodes.map((n) => [n.id, n]));
        this.render(true);
      }, { type: `${API}/subscribe` });
      this.unsub.catch((err) => {
        if (session !== this.session) return;
        this.unsub = null;
        this.error = err;
        this.data = null;
        this.render();
      });
    }

    build() {
      this.ready = true;
      this.$ = {};
      const e = this.$;
      this.shadowRoot.append(h("style", {}, CSS),
        h("ha-card", {}, e.head = h("header"), e.kpis = h("div", { class: "kpis" }), e.tabs = h("div", { class: "tabs", role: "tablist" }),
          e.body = h("div", { class: "body" }), e.drawer = h("aside", { class: "drawer", hidden: true })));
      this.width = Math.round(this.getBoundingClientRect().width) || 900;
      this.render();
    }

    // live = neue Messwerte; dann bleiben Eingaben und geladene Verläufe stehen
    render(live = false) {
      if (!this.ready || !this.config) return;
      const e = this.$;
      e.head.replaceChildren(h("h2", {}, this.config.title),
        this.admin && h("a", { class: "btn", href: ADD_URL, onclick: (ev) => this.go(ev, ADD_URL) }, icon("plus", 16), "Gerät hinzufügen") || "");
      if (!this.data) {
        e.kpis.replaceChildren(); e.tabs.replaceChildren(); e.drawer.hidden = true;
        const missing = this.error && ["not_loaded", "unknown_command"].includes(this.error.code);
        e.body.replaceChildren(h("div", { class: "empty" }, !this.error ? "Verbindung wird aufgebaut …"
          : missing ? "Die Integration „Netzwerk-Dashboard“ ist nicht eingerichtet oder startet noch." : `Keine Daten: ${this.error.message || this.error.code}`));
        return;
      }
      this.renderKpis();
      const tabs = Object.entries(TABS).filter(([id]) => id !== "logs" || (this.admin && this.data.logs));
      if (!tabs.some(([id]) => id === this.tab)) this.tab = "map";
      e.tabs.replaceChildren(...tabs.map(([id, label]) =>
        h("button", { role: "tab", "aria-selected": String(this.tab === id), onclick: () => { this.tab = id; this.selected = null; this.render(); } }, label)));
      const typing = this.shadowRoot.activeElement?.matches("input,select");
      if (live && this.tab === "history") this.explorer?.refresh();
      if (live && this.tab === "logs") this.logView?.refresh();
      if (!live || this.tab === "map" || (this.tab === "list" && !typing)) this[`view_${this.tab}`](live);
      if (this.selected && !(live && (this.editing || typing))) this.renderDrawer(live);
      e.drawer.hidden = !this.selected;
      e.body.style.minHeight = this.selected ? "620px" : "";
    }
    go(ev, path) {
      ev.preventDefault();
      history.pushState(null, "", path);
      window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
    }

    renderKpis() {
      const nodes = this.data.nodes, gw = this.byId.get(this.data.gateway), wan = gw?.wan;
      const clients = nodes.filter((n) => n.kind === "client" && n.online), infra = nodes.filter((n) => n.kind !== "client");
      const wlan = clients.filter((n) => n.link?.type === "wlan").length, bad = infra.filter((n) => !n.online).length;
      const flow = (dir, ic, label) => {
        const v = gw?.traffic?.[dir], max = wan?.[`max_${dir}`];
        return h("div", { class: "kpi" }, h("small", {}, icon(ic, 14), label), h("b", {}, rate(v)),
          max ? h("small", { title: "Leitungskapazität" }, `von ${rate(max)}`) : null,
          max && v != null ? h("div", { class: "meter" }, h("i", { style: { width: `${Math.min(100, (v / max) * 100)}%`, background: `var(--${dir})` } })) : null);
      };
      this.$.kpis.replaceChildren(
        h("div", { class: "kpi" }, h("small", {}, icon("globe", 14), "Internet", wan?.access ? ` (${wan.access})` : ""),
          h("b", {}, wan ? (wan.connected ? "Verbunden" : "Getrennt") : "–"), wan?.uptime != null && h("small", {}, h("span", { class: `dot ${wan.connected ? "" : "off"}` }), `seit ${span(wan.uptime)}`)),
        flow("down", "down", "Download"), flow("up", "up", "Upload"),
        h("div", { class: "kpi" }, h("small", {}, icon("device", 14), "Endgeräte online"), h("b", {}, clients.length), h("small", {}, `${wlan} WLAN, ${clients.length - wlan} LAN`)),
        h("div", { class: "kpi" }, h("small", {}, icon("switch", 14), "Netzwerkgeräte"), h("b", {}, `${infra.length - bad} von ${infra.length}`),
          h("small", {}, h("span", { class: `dot ${bad ? "off" : ""}` }), bad ? `${bad} nicht erreichbar` : "alle erreichbar")), this.powerKpi(infra) || "", this.dnsKpi() || "");
    }

    dnsKpi() {
      const n = this.data.nodes.find((m) => m.dns?.enabled);
      return n ? h("button", { class: "kpi", title: "DNS-Filter öffnen", onclick: () => { this.histState("drawer").pick = "dns"; this.select(n.id); } }, h("small", {}, icon("shield", 14), "DNS geblockt"),
        h("b", {}, share(n.dns.blocked, n.dns.total)), h("small", {}, `${count(n.dns.blocked)} von ${count(n.dns.total)}`)) : null;
    }
    powerKpi(infra) {
      const seen = new Set();
      let sum = 0, known = 0;
      for (const n of infra) {
        const p = n.stats?.power;
        if (p?.value == null || seen.has(p.entity)) continue;
        if (p.entity) seen.add(p.entity);
        // PoE-Geräte stecken schon in der Messung ihres Switches
        if (p.source !== "poe" || this.byId.get(n.parent)?.stats?.power?.value == null) sum += p.value;
        known++;
      }
      return known ? h("div", { class: "kpi" }, h("small", {}, icon("bolt", 14), "Strom Netzwerk"), h("b", {}, watt(sum)), h("small", {}, `gemessen bei ${known} von ${infra.length}`)) : null;
    }
    // Ansichten, für die es überhaupt Werte gibt
    lenses() {
      const some = (f) => this.data.nodes.some(f), out = { traffic: LENSES.traffic };
      if (some((n) => n.sources?.some((q) => q.kind === "lan" && q.down != null))) out.local = LENSES.local;
      if (some((n) => ["cpu", "ram", "temp", "disk"].some((m) => n.stats?.[m]?.value != null))) out.load = LENSES.load;
      if (some((n) => n.stats?.power?.value != null)) out.power = LENSES.power;
      if (!out[this.lens]) this.lens = "traffic";
      return out;
    }
    lensBar(draw) {
      const all = this.lenses();
      return Object.keys(all).length > 1 ? this.seg(all, this.lens, (v) => { this.lens = v; draw(); }) : null;
    }
    // Kurztext eines Knotens in der gewählten Ansicht; null = kein Wert
    brief(n) {
      const v = (m) => n.stats?.[m]?.value, lan = n.sources?.find((q) => q.kind === "lan");
      if (this.lens === "local") return lan?.down + lan?.up > 1000 ? `↓ ${rate(lan.down)}  ↑ ${rate(lan.up)}` : null;
      if (this.lens === "power") return v("power") != null ? watt(v("power")) : null;
      if (this.lens === "load") return [v("cpu") != null && `CPU ${pc(v("cpu"))}`, v("ram") != null && `RAM ${pc(v("ram"))}`, v("temp") != null && grad(v("temp"))].filter(Boolean).join("  ") || null;
      return undefined;
    }

    select(id) {
      this.selected = id;
      this.editing = false;
      this.log = null;
      this.render();
      if (id) { this.$.drawer.scrollTop = 0; this.$.drawer.querySelector("button")?.focus({ preventScroll: true }); this.scrollIntoViewIfHidden(); }
    }
    scrollIntoViewIfHidden() {
      const b = this.getBoundingClientRect();
      if (b.top < -60 && this.width < 720) this.scrollIntoView({ block: "start" });
    }
    portName(node, id) {
      const p = node?.ports?.find((q) => q.id === id);
      return node?.custom?.ports?.[id] || p?.alias || (p ? (/^\d+$/.test(p.name) ? `Port ${p.name}` : p.name) : `Port ${id}`);
    }

    // -------------------------------------------------------------- Netzplan
    view_map() {
      const { nodes, root } = this.data, body = this.$.body;
      if (!root) {
        body.replaceChildren(h("div", { class: "empty" }, h("p", {}, "Noch keine Netzwerkgeräte eingerichtet."),
          this.admin && h("a", { class: "btn main", href: ADD_URL, onclick: (ev) => this.go(ev, ADD_URL) }, icon("plus", 16), "Gerät hinzufügen")));
        return;
      }
      const slim = this.width < 720, infraOf = new Map(), clientsOf = new Map();
      for (const n of nodes) {
        if (!n.parent) continue;
        const map = n.kind === "client" ? clientsOf : infraOf;
        if (!map.has(n.parent)) map.set(n.parent, []);
        map.get(n.parent).push(n);
      }
      const lensBar = this.lensBar(() => this.view_map());
      if (this.closed === null) this.closed = new Set(slim ? nodes.map((n) => n.id) : []);
      const by = (a, b) => (a.link?.type === b.link?.type ? a.name.localeCompare(b.name, LOC) : a.link?.type === "wlan" ? -1 : 1);
      const NW = 216, NH = 62, GAP = 64, PW = 208, PH = 34, V = 14, HEAD = 28;
      const items = [], groups = [], wires = [], tags = [];
      const groupSize = (id) => {
        const list = this.config.show_clients ? clientsOf.get(id) || [] : [];
        if (!list.length) return null;
        const open = !this.closed.has(id), cols = slim ? 1 : list.length > 20 ? 4 : list.length > 10 ? 3 : list.length > 4 ? 2 : 1;
        const rows = open ? Math.ceil(list.length / cols) : 0;
        return { id, list: list.sort(by), cols, open, w: (open ? cols : 1) * (PW + 6) + 10, h: HEAD + (open ? rows * (PH + 6) + 4 : 0) };
      };
      const wire = (x1, y1, x2, y2, n) => {
        const xm = slim ? x1 : x1 + GAP / 2, r = Math.min(10, Math.abs(y2 - y1) / 2), sy = Math.sign(y2 - y1);
        const d = slim ? `M${x1},${y1}V${y2 - 8}q0,8 8,8H${x2}` : Math.abs(y2 - y1) < 1 ? `M${x1},${y1}H${x2}` : `M${x1},${y1}H${xm - r}q${r},0 ${r},${r * sy}V${y2 - r * sy}q0,${r * sy} ${r},${r * sy}H${x2}`;
        wires.push({ d, n });
      };
      let W = 0, H = 0;
      const place = (n, x, y, depth) => { // liefert belegte Höhe
        const kids = (infraOf.get(n.id) || []).sort((a, b) => a.name.localeCompare(b.name, LOC)), g = groupSize(n.id);
        if (slim) {
          const w = Math.max(180, this.width - x - 12);
          items.push({ n, x, y, w: Math.min(w, 330) });
          let cy = y + NH + V;
          const inner = x + 26;
          if (g) { g.w = Math.min(330, this.width - inner - 12); groups.push({ ...g, x: inner, y: cy }); wire(x + 12, y + NH, inner, cy + HEAD / 2); cy += g.h + V; }
          for (const k of kids) { wire(x + 12, y + NH, inner, cy + NH / 2, k); cy += place(k, inner, cy, depth + 1); }
          W = this.width; H = Math.max(H, cy);
          return cy - y;
        }
        const cx = x + NW + GAP;
        let cy = y;
        const ends = [];
        for (const k of kids) { const used = place(k, cx, cy, depth + 1); ends.push([k.y + NH / 2, k]); cy += used + V; }
        if (g) { groups.push({ ...g, x: cx, y: cy }); ends.push([cy + (g.open ? Math.min(g.h, NH) / 2 : HEAD / 2), null]); cy += g.h + V; W = Math.max(W, cx + g.w); }
        const total = Math.max(NH, cy - V - y);
        n.y = kids.length ? kids[0].y : y; // Hauptstrang bleibt auf einer Linie
        items.push({ n, x, y: n.y, w: NW });
        for (const [ey, k] of ends) {
          wire(x + NW, n.y + NH / 2, cx, ey, k);
          if (k?.link?.port) tags.push([cx - GAP / 4 - 2, ey - 9, n, k.link.port]);
        }
        W = Math.max(W, x + NW); H = Math.max(H, n.y + NH, cy);
        return total;
      };
      const rootNode = this.byId.get(root), pad = slim ? 12 : 20, wan = rootNode.wan, net = slim ? 0 : 118;
      place(rootNode, pad + (net ? net + GAP : 0), slim ? pad + 54 : pad, 0);
      W += pad; H += pad;
      const strays = nodes.filter((n) => n.kind !== "client" && !items.some((i) => i.n === n));
      strays.forEach((n) => { items.push({ n, x: pad, y: H, w: NW }); H += NH + V; });

      const stage = h("div", { class: "stage", style: { width: `${W}px`, height: `${H}px` } });
      const svg = s("svg", { class: "wires", width: W, height: H });
      stage.append(svg);
      const flows = (d, t) => {
        if (this.lens !== "traffic") return;
        // Tempo wächst logarithmisch: 100 kbit/s langsam, 1 Gbit/s schnell
        for (const [k, cls] of [["down", ""], ["up", "u"]]) if (t?.[k] > 20000) {
          const sec = Math.max(0.5, 5.5 - 1.25 * (Math.log10(t[k]) - 4.3));
          svg.append(s("path", { d, class: `flow ${cls}`, style: `--t:${sec.toFixed(2)}s;transform:translateY(${cls ? 2 : -2}px)` }));
        }
      };
      const online = !wan || wan.connected;
      const netY = slim ? pad : rootNode.y ?? pad;
      const netBox = h("div", { class: "node", style: { left: `${pad}px`, top: `${netY}px`, width: slim ? "180px" : `${net}px`, height: slim ? "40px" : `${NH}px`, "justify-content": "center" } },
        icon("globe", 20), h("div", { class: "t", style: { flex: "0 1 auto" } }, h("b", {}, "Internet"), !slim && h("span", {}, wan ? (online ? "verbunden" : "getrennt") : "")));
      stage.append(netBox);
      const wanPath = slim ? `M${pad + 12},${netY + 40}V${netY + 54}` : `M${pad + net},${netY + NH / 2}H${pad + net + GAP}`;
      svg.append(s("path", { d: wanPath, class: "wire", style: online ? "" : "stroke:var(--bad)" }));
      if (wan) flows(wanPath, rootNode.traffic);
      for (const { d, n } of wires) {
        svg.append(s("path", { d, class: `wire ${n?.link?.type === "wlan" ? "wlan" : ""}`, style: n && !n.online ? "stroke:var(--bad)" : "" }));
        if (n?.online) flows(d, n.traffic);
      }
      if (!slim) for (const [x, y, parent, port] of tags) stage.append(h("span", { class: "port-tag", style: { left: `${x}px`, top: `${y}px` }, title: this.portName(parent, port) }, this.portShort(parent, port)));
      for (const { n, x, y, w } of items) stage.append(this.nodeBox(n, x, y, w, NH));
      for (const g of groups) {
        const wl = g.list.filter((n) => n.link?.type === "wlan").length;
        const text = [wl && `${wl} WLAN`, g.list.length - wl && `${g.list.length - wl} LAN`].filter(Boolean).join(", ");
        const box = h("div", { class: "group", style: { left: `${g.x}px`, top: `${g.y}px`, width: `${g.w}px`, height: `${g.h}px` } },
          h("button", { class: "head", "aria-expanded": String(g.open), onclick: () => { g.open ? this.closed.add(g.id) : this.closed.delete(g.id); this.view_map(); } },
            icon(g.open ? "minus" : "plus", 13), text));
        if (g.open) g.list.forEach((n, i) => box.append(this.pill(n, 7 + (i % g.cols) * (PW + 6), HEAD + Math.floor(i / g.cols) * (PH + 6), g.cols === 1 ? g.w - 16 : PW, PH)));
        stage.append(box);
      }
      const old = body.querySelector(".map"), pos = old ? [old.scrollLeft, old.scrollTop] : [0, 0];
      const auto = slim ? 1 : Math.min(1, Math.max(0.62, (this.width - 2) / W));
      const z = this.zoom ?? auto;
      stage.style.transform = `scale(${z})`;
      const sizer = h("div", { style: { width: `${W * z}px`, height: `${H * z}px`, overflow: "hidden" } }, stage);
      const map = h("div", { class: "map" }, sizer);
      const zoom = (v) => { this.zoom = v; this.view_map(); };
      body.replaceChildren(lensBar ? h("div", { class: "lens" }, lensBar) : "", h("div", { style: { position: "relative" } }, map,
        !slim && h("div", { class: "zoom" },
          h("button", { class: "btn icon", "aria-label": "Verkleinern", onclick: () => zoom(Math.max(0.4, z - 0.15)) }, icon("minus", 16)),
          h("button", { class: "btn icon", "aria-label": "Einpassen", onclick: () => zoom(null) }, icon("fit", 16)),
          h("button", { class: "btn icon", "aria-label": "Vergrößern", onclick: () => zoom(Math.min(1.6, z + 0.15)) }, icon("plus", 16)))),
        h("div", { class: "legend maplegend" }, this.lens === "traffic" && [h("span", {}, h("i", { class: "l", style: { background: "var(--down)" } }), "Download"), h("span", {}, h("i", { class: "l", style: { background: "var(--up)" } }), "Upload")],
          this.lens === "load" && h("span", {}, "Ring: höchster Wert aus CPU und RAM"), this.lens === "local" && h("span", {}, this.localText()),
          h("span", {}, "Durchgezogen: Kabel, gestrichelt: WLAN"), this.lens === "traffic" && h("span", {}, "Mit Pfeil: Durchsatz, ohne Pfeil: WLAN-Verbindungsrate"), h("span", {}, `Stand ${new Date(this.data.ts * 1000).toLocaleTimeString(LOC)}`)));
      [map.scrollLeft, map.scrollTop] = pos;
    }
    portShort(node, id) {
      const p = node?.ports?.find((q) => q.id === id), name = this.portName(node, id);
      return name.length <= 9 ? name : p ? `P${p.name.replace(/\D+/g, "") || "?"}` : name.slice(0, 8);
    }
    nodeBox(n, x, y, w, hgt) {
      const t = n.traffic, brief = this.brief(n), sub = !n.online ? "nicht erreichbar" : brief !== undefined ? brief || KIND[n.kind] : t && t.down != null ? `↓ ${rate(t.down)}  ↑ ${rate(t.up)}` : n.link?.rate_down ? `WLAN-Rate ${rate(n.link.rate_down)}` : n.model || KIND[n.kind];
      return h("button", { class: `node ${this.selected === n.id ? "sel" : ""} ${brief === null ? "faint" : ""}`, style: { left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${hgt}px` }, onclick: () => this.select(n.id), title: n.name },
        h("div", { class: "art" }, this.lens === "load" && brief ? this.ring(n) : null, icon(iconOf(n), 26), h("span", { class: `dot ${n.online ? "" : "off"}` })), h("div", { class: "t" }, h("b", {}, n.name), h("span", {}, sub)));
    }
    ring(n) {
      const [id, v] = ["cpu", "ram"].map((m) => [m, n.stats[m]?.value ?? -1]).sort((a, b) => b[1] - a[1])[0];
      if (v < 0) return null;
      const c = 2 * Math.PI * 21;
      return s("svg", { class: "ring", viewBox: "0 0 48 48" }, s("circle", { cx: 24, cy: 24, r: 21 }),
        s("circle", { cx: 24, cy: 24, r: 21, style: `stroke:${level(id, v)}`, "stroke-dasharray": `${(Math.min(100, v) / 100) * c} ${c}`, "stroke-linecap": "round" }));
    }
    pill(n, x, y, w, hgt) {
      const l = n.link || {}, t = n.traffic;
      const up = t && t.up > t.down;
      const brief = this.brief(n), lan = this.lens === "local" && brief ? n.sources.find((q) => q.kind === "lan") : null, most = lan && lan.up > lan.down;
      const info = brief !== undefined ? [brief && h("em", { title: brief }, lan ? `${most ? "↑" : "↓"} ${rate(most ? lan.up : lan.down)}` : brief)] : [t?.down != null ? h("em", { title: `${SOURCES[t.kind][1]}: Download ${rate(t.down)}, Upload ${rate(t.up)}` }, `${up ? "↑" : "↓"} ${rate(up ? t.up : t.down)}`)
        : l.rate_down ? h("em", { title: `WLAN-Verbindungsrate: Download ${rate(l.rate_down)}, Upload ${rate(l.rate_up)}` }, rate(l.rate_down)) : null,
        l.signal != null ? signal(l.signal) : null];
      return h("button", { class: `pill ${this.selected === n.id ? "sel" : ""} ${brief === null ? "faint" : ""}`, style: { left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${hgt}px` }, onclick: () => this.select(n.id), title: n.name },
        icon(iconOf(n), 17), h("div", { class: "t" }, h("b", {}, n.name)), ...info.filter(Boolean));
    }

    // --------------------------------------------------------------- Geräte
    view_list() {
      const o = this.list, where = (n) => this.byId.get(n.parent)?.name || "";
      const cols = {
        name: ["Name", (n) => n.name.toLowerCase()], ip: ["IP-Adresse", (n) => (n.ip || "").split(".").map((p) => p.padStart(3, "0")).join("."), "hide-s", (n) => n.ip || "–"],
        where: ["Verbunden mit", (n) => where(n).toLowerCase(), "hide-s", (n) => [where(n) || "–", n.link?.band ? `, ${n.link.band}` : n.link?.port ? `, ${this.portName(this.byId.get(n.parent), n.link.port)}` : ""]],
      };
      const lensBar = this.lensBar(() => this.view_list()), stat = (m) => [STATS[m][0], (n) => n.stats?.[m]?.value ?? -1, "n", (n) => (n.stats?.[m]?.value != null ? STATS[m][1](n.stats[m].value) : "–")];
      const lan = (n) => n.sources?.find((q) => q.kind === "lan"), flow = (label, get, dir) => [label, (n) => get(n)?.[dir] ?? -1, "n", (n) => rate(get(n)?.[dir])];
      Object.assign(cols, {
        traffic: { down: flow("Download", (n) => n.traffic, "down"), up: flow("Upload", (n) => n.traffic, "up"),
          link: ["WLAN-Rate ↓ / ↑", (n) => n.link?.rate_down || -1, "n hide-s", (n) => (n.link?.rate_down ? `${rate(n.link.rate_down)} / ${rate(n.link.rate_up)}` : "–")],
          login: ["Letzte Anmeldung", (n) => n.last_login || 0, "n hide-s", (n) => stamp(n.last_login)] },
        local: { ldown: flow("Lokal ↓", lan, "down"), lup: flow("Lokal ↑", lan, "up") },
        load: { cpu: stat("cpu"), ram: stat("ram"), temp: stat("temp"), ...(this.data.nodes.some((n) => n.stats?.disk?.value != null) ? { disk: stat("disk") } : {}) },
        power: { power: stat("power") },
      }[this.lens]);
      if (!cols[o.sort]) { o.sort = "name"; o.dir = 1; }
      const test = { all: () => true, wlan: (n) => n.online && n.link?.type === "wlan", lan: (n) => n.online && n.kind === "client" && n.link?.type === "lan", infra: (n) => n.kind !== "client", off: (n) => !n.online }[o.filter];
      const key = cols[o.sort][1], tbody = h("tbody");
      const fillRows = () => {
        const q = o.q.toLowerCase();
        const rows = this.data.nodes.filter((n) => test(n) && this.brief(n) !== null && (!q || [n.name, n.ip, n.mac, n.model, where(n)].some((v) => (v || "").toLowerCase().includes(q))))
          .sort((a, b) => (key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0) * o.dir);
        tbody.replaceChildren(...(rows.length ? rows.map((n) => h("tr", { class: "click", onclick: () => this.select(n.id) },
          h("td", {}, h("button", { class: "who" }, h("span", { class: `dot ${n.online ? "" : n.kind === "client" ? "idle" : "off"}`, title: n.online ? "online" : "offline" }), icon(iconOf(n), 18), n.name)),
          Object.values(cols).slice(1).map(([, , cls, show]) => h("td", { class: cls }, show(n)))))
          : [h("tr", {}, h("td", { colspan: 9, class: "empty" }, "Keine passenden Geräte."))]));
      };
      fillRows();
      const search = h("input", { type: "search", placeholder: "Name, IP, MAC", "aria-label": "Geräte suchen", value: o.q, oninput: (e) => { o.q = e.target.value; fillRows(); } });
      this.$.body.replaceChildren(h("div", { class: "pad" }, h("div", { class: "tools" }, search,
        this.seg({ all: "Alle", wlan: "WLAN", lan: "LAN", infra: "Netzwerk", off: "Offline" }, o.filter, (v) => { o.filter = v; this.view_list(); }), lensBar),
        h("div", { class: "panel scroll" }, h("table", {}, h("thead", {}, h("tr", {}, Object.entries(cols).map(([id, [label, , cls]]) =>
          h("th", { class: cls, "aria-sort": o.sort === id ? (o.dir > 0 ? "ascending" : "descending") : null }, h("button", { onclick: () => { o.dir = o.sort === id ? -o.dir : ["name", "ip", "where"].includes(id) ? 1 : -1; o.sort = id; this.view_list(); } },
            label, o.sort === id ? (o.dir > 0 ? " ↑" : " ↓") : ""))))), tbody)),
        h("p", { style: { color: "var(--ink2)", "font-size": "12px" } }, { local: this.localText(), load: "Werte vom Gerät oder aus einem zugeordneten Sensor (Gerät öffnen, Stiftsymbol).", power: "PoE-Leistung vom Switch oder zugeordneter Sensor, z. B. eine Messsteckdose." }[this.lens]
          || ["Durchsatz: am eigenen Switch-Port der gesamte Verkehr, sonst der Internetverkehr. WLAN-Rate: Verbindungsgeschwindigkeit, nicht die übertragene Menge.", this.data.monitor !== "ok" && ` ${this.monitorText()}`])));
    }
    localText() {
      return { ok: "Lokal: Hochrechnung aus Stichproben (sFlow) des Verkehrs, der durch den Switch läuft. Abgeblendet: kein lokaler Verkehr.", waiting: "sFlow ist eingeschaltet, aber kein Switch sendet. Kabelgeräte: Portzähler minus Internet.",
        error: "Der sFlow-Port ist belegt. Kabelgeräte: Portzähler minus Internet." }[this.data.sflow] || "Lokal: Portzähler minus Internet, nur Kabelgeräte. Für WLAN-Geräte sFlow am Switch einschalten.";
    }
    monitorText(n) {
      const why = { auth: "Die Weboberfläche der FRITZ!Box hat die Anmeldung abgelehnt.", rights: "Dem FRITZ!Box-Benutzer fehlt das Recht für den Online-Monitor.",
        unsupported: "Diese FRITZ!OS-Version liefert keinen Online-Monitor je Gerät (nötig ist FRITZ!OS 8).", unreachable: "Die Weboberfläche der FRITZ!Box ist nicht erreichbar. Port in der Integration prüfen." }[this.data.monitor];
      if (why) return `Kein Internet-Durchsatz je Gerät: ${why}`;
      if (this.data.monitor !== "ok") return "Der Online-Monitor ist für keine FRITZ!Box eingeschaltet, deshalb fehlt der Internet-Durchsatz je Gerät.";
      return n && !n.recorded ? "Die FRITZ!Box zeichnet dieses Gerät nicht auf. Einschalten: Heimnetz → Netzwerk → Gerät bearbeiten → „Internet-Datenraten speichern“." : "";
    }
    seg(options, value, pick) {
      return h("div", { class: "seg" }, Object.entries(options).map(([id, label]) => h("button", { "aria-pressed": String(String(value) === id), onclick: () => pick(id) }, label)));
    }

    // -------------------------------------------------------------- Roaming
    async view_roam() {
      const o = this.roam, body = this.$.body, token = (this.roamToken = {});
      const panel = h("div", { class: "panel" }, h("div", { class: "empty" }, "Wird geladen …"));
      body.replaceChildren(h("div", { class: "pad" }, h("div", { class: "tools" },
        this.seg({ 6: "6 Stunden", 24: "24 Stunden", 168: "7 Tage" }, o.hours, (v) => { o.hours = +v; this.view_roam(); }),
        h("label", {}, h("input", { type: "checkbox", ...(o.only ? { checked: true } : {}), onchange: (e) => { o.only = e.target.checked; this.view_roam(); } }), " Nur Geräte mit Wechsel")), panel));
      let res;
      try { res = await this.ws("events", { hours: o.hours }); } catch (err) { panel.replaceChildren(h("div", { class: "empty" }, `Keine Daten: ${err.message || err.code}`)); return; }
      if (token !== this.roamToken || this.tab !== "roam") return;
      const now = Date.now() / 1000, since = res.since, byMac = new Map();
      for (const e of [...res.events].sort((a, b) => a.ts - b.ts || a.id - b.id)) { if (!byMac.has(e.mac)) byMac.set(e.mac, []); byMac.get(e.mac).push(e); }
      const infra = this.data.nodes.filter((n) => n.kind !== "client"), nameOf = (mac) => infra.find((n) => n.mac === mac)?.name || mac?.toUpperCase() || "unbekannt";
      const client = (mac) => this.byId.get(`mac:${mac}`), clientName = (mac) => client(mac)?.name || mac.toUpperCase();
      const used = [...new Set(res.events.flatMap((e) => [e.ap, e.prev_ap]).filter(Boolean))].sort();
      const color = (ap) => (used.indexOf(ap) < 8 ? `var(--c${used.indexOf(ap) + 1})` : "var(--wire)");
      const lanes = [];
      for (const [mac, list] of byMac) {
        const moves = list.filter((e) => e.type === "roam" && e.ts >= since).length;
        if (o.only && !moves) continue;
        const segs = [];
        let cur = null;
        for (const e of list) {
          if (cur) { cur.to = e.ts; segs.push(cur); }
          cur = e.type === "leave" || !e.ap ? null : { ap: e.ap, band: e.band, from: e.ts };
        }
        if (cur) segs.push({ ...cur, to: now });
        const visible = segs.filter((g) => g.to > since).map((g) => ({ ...g, from: Math.max(g.from, since) }));
        if (visible.length) lanes.push({ mac, moves, segs: visible });
      }
      lanes.sort((a, b) => b.moves - a.moves || clientName(a.mac).localeCompare(clientName(b.mac), LOC));
      const pct = (t) => ((t - since) / (now - since)) * 100;
      const tip = h("div", { class: "tip", hidden: true });
      const show = (g) => (ev) => {
        tip.replaceChildren(h("b", {}, nameOf(g.ap)), h("div", {}, g.band || ""), h("div", {}, `${stamp(g.from)} bis ${g.to >= now - 1 ? "jetzt" : clock(g.to)} (${span(g.to - g.from)})`));
        tip.hidden = false;
        const b = panel.getBoundingClientRect(), r = ev.currentTarget.getBoundingClientRect();
        tip.style.top = `${r.bottom - b.top + 4}px`;
        tip.style.left = `${Math.max(0, Math.min(r.left - b.left, b.width - tip.offsetWidth - 8))}px`;
      };
      panel.style.position = "relative";
      const ticks = [0, 1, 2, 3, 4].map((i) => since + ((now - since) * i) / 4);
      const events = res.events.filter((e) => e.ts >= since && ["roam", "join", "leave"].includes(e.type) && (!o.only || lanes.some((l) => l.mac === e.mac))).sort((a, b) => b.ts - a.ts).slice(0, 60);
      panel.replaceChildren(...(lanes.length ? [
        h("div", { class: "legend", style: { "margin-bottom": "10px" } }, used.map((ap) => h("span", {}, h("i", { style: { background: color(ap) } }), nameOf(ap)))),
        ...lanes.map((l) => h("div", { class: "lane" }, h("button", { onclick: () => client(l.mac) && this.select(`mac:${l.mac}`), title: clientName(l.mac) }, clientName(l.mac)),
          h("div", { class: "track" }, l.segs.map((g) => h("button", { style: { left: `${pct(g.from)}%`, width: `${Math.max(0.4, pct(g.to) - pct(g.from))}%`, background: color(g.ap) },
            "aria-label": `${nameOf(g.ap)}, ${stamp(g.from)}, ${span(g.to - g.from)}`, onpointerenter: show(g), onfocus: show(g), onpointerleave: () => { tip.hidden = true; }, onblur: () => { tip.hidden = true; } }))))),
        h("div", { class: "lane" }, h("span"), h("div", { class: "axis" }, ticks.map((t) => h("span", {}, o.hours > 24 ? day(t, { weekday: "short", day: "numeric" }) : clock(t))))),
        h("h3", {}, "Letzte Ereignisse"), h("ul", { class: "log" }, events.map((e) => this.logRow(e, clientName(e.mac), nameOf))), tip,
      ] : [h("div", { class: "empty" }, o.only ? "In diesem Zeitraum hat kein Gerät den Access Point gewechselt." : "Noch keine WLAN-Daten aufgezeichnet.")]));
    }
    logRow(e, name, nameOf) {
      const at = (ap, band) => `${nameOf(ap)}${band ? ` (${band})` : ""}`;
      const text = { roam: `Wechsel von ${at(e.prev_ap, e.prev_band)} zu ${at(e.ap, e.band)}`, band: `Bandwechsel von ${e.prev_band || "?"} auf ${e.band || "?"}`,
        join: `Angemeldet${e.ap ? ` an ${at(e.ap, e.band)}` : ""}`, leave: "Abgemeldet", seen: `Erfasst${e.ap ? ` an ${at(e.ap, e.band)}` : ""}` }[e.type];
      return h("li", {}, icon({ roam: "roam", band: "wifi", join: "check", leave: "close", seen: "device" }[e.type], 16), h("div", { class: "t", style: { "white-space": "normal" } }, name && h("strong", {}, name, ": "), text), h("time", {}, stamp(e.ts)));
    }

    // ------------------------------------------------------------ Protokoll
    view_logs() {
      const o = this.logs, tiles = h("div", { class: "tiles", style: { "margin-top": 0, "margin-bottom": "12px" } }), list = h("ul", { class: "msgs" }), foot = h("div"), panel = h("div", { class: "panel" }, list, foot), notes = h("div");
      const infra = this.data.nodes.filter((n) => n.kind !== "client" && n.configured !== false).sort((a, b) => a.name.localeCompare(b.name, LOC));
      let rows = [], rev = null, token, more = false, timer;
      const draw = (day) => {
        if (day) tiles.replaceChildren(...[["all", "Meldungen", day.all, ""], ["warn", "Auffällig", day.warn, "var(--warn)"], ["security", "Sicherheit", day.security, "var(--bad)"]].map(([id, label, n, color]) =>
          h("button", { class: "tile", "data-level": id, "aria-pressed": String(o.level === id), onclick: () => { o.level = id; load(); } }, h("small", {}, `${label}, 24 Std`), h("b", { style: n && color ? { "border-left": `3px solid ${color}`, "padding-left": "7px" } : {} }, count(n)))));
        list.replaceChildren(...this.logRows(rows));
        foot.replaceChildren(!rows.length ? h("div", { class: "empty" }, o.q || o.level !== "all" || o.device ? "Keine passenden Meldungen." : "Noch keine Meldungen empfangen.")
          : more ? h("button", { class: "btn", style: { "margin-top": "12px" }, onclick: () => load(true) }, "Ältere anzeigen") : "");
        const l = this.data.logs, names = l.denied.map((id) => this.byId.get(id)?.name).filter(Boolean).join(", ");
        const text = { waiting: "Syslog ist eingeschaltet, aber noch kein Switch hat eine Meldung geschickt.", error: "Der Syslog-Port ist belegt. In den Optionen der Integration einen anderen eintragen.", none: "Meldungen der Switches kommen per Syslog. Einschalten: Optionen der Integration, „Syslog-Empfang“, und auf dem Switch diese Home-Assistant-Adresse eintragen." }[l.syslog || "none"];
        const switches = infra.some((n) => n.kind === "switch");
        notes.replaceChildren(...[names && `Keine Berechtigung für das Protokoll von ${names}. Der Benutzer braucht das Recht „FRITZ!Box-Einstellungen“.`, switches && text].filter(Boolean).map((t) => h("div", { class: "note", style: { background: "var(--surface)", "margin-bottom": "12px" } }, icon("info", 18), h("div", {}, t))));
      };
      const load = async (older = false) => {
        const mine = (token = {}), last = rows[rows.length - 1];
        rev = this.data.logs.rev;
        try {
          const res = await this.ws("logs", { level: o.level, query: o.q, limit: 100, ...(o.device ? { device: o.device } : {}), ...(older && last ? { before: [last.ts, last.id] } : {}) });
          if (mine !== token || this.tab !== "logs") return;
          rows = older ? [...rows, ...res.rows] : res.rows;
          more = res.more;
          const level = this.shadowRoot.activeElement?.dataset?.level;
          draw(res.day);
          if (level) tiles.querySelector(`[data-level="${level}"]`)?.focus({ preventScroll: true });
        } catch (err) { if (mine === token) list.replaceChildren(h("li", { class: "day" }, `Keine Daten: ${err.message || err.code}`)); }
      };
      const search = h("input", { type: "search", placeholder: "Text suchen", "aria-label": "Protokoll durchsuchen", maxlength: 100, value: o.q, oninput: (e) => { o.q = e.target.value.trim(); clearTimeout(timer); timer = setTimeout(load, 300); } });
      const device = h("select", { "aria-label": "Gerät", onchange: (e) => { o.device = e.target.value; load(); } }, h("option", { value: "" }, "Alle Geräte"), infra.map((n) => h("option", { value: n.id }, n.name)));
      device.value = o.device;
      this.$.body.replaceChildren(h("div", { class: "pad" }, tiles, h("div", { class: "tools" }, search, device), notes, panel));
      // Nachgeladene ältere Meldungen bleiben stehen, bis neu gefiltert wird
      this.logView = { refresh: () => { if (this.data.logs.rev !== rev && rows.length <= 100) load(); } };
      load();
    }
    logRows(rows, slim) {
      let last = "";
      const node = new Map(this.data.nodes.flatMap((n) => [[n.ip, n], [n.mac, n]]).filter(([k]) => k));
      const linked = (text) => text.split(/(\b(?:\d{1,3}\.){3}\d{1,3}\b|\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b)/).map((part, i) => {
        const n = i % 2 && node.get(part.toLowerCase().replaceAll("-", ":"));
        return n ? h("button", { title: `${n.name} öffnen`, onclick: () => this.select(n.id) }, text.includes(n.name) ? part : `${part} (${n.name})`) : part;
      });
      return rows.flatMap((r) => {
        const src = this.byId.get(r.device), today = day(r.ts, { weekday: "long", day: "numeric", month: "long", year: "numeric" }), out = [];
        if (!slim && today !== last) out.push(h("li", { class: "day" }, (last = today)));
        const why = r.security ? "sicherheitsrelevant" : { bad: "schwerer Fehler", warn: "auffällig", info: "Information" }[r.level];
        out.push(h("li", { class: r.level }, h("time", { title: stamp(r.ts) }, slim ? `${day(r.ts, { day: "2-digit", month: "2-digit" })} ${clock(r.ts)}` : clock(r.ts)), h("span", { title: why, role: "img", "aria-label": why }, icon(r.security ? "alarm" : r.level === "info" ? "info" : "warn", 17)),
          src ? h("button", { class: "src", title: src.name, onclick: () => this.select(src.id) }, src.name) : h("span", { class: "src" }, r.device ? "Entferntes Gerät" : "Netzwerk"),
          h("p", {}, linked(r.text), r.count > 1 && h("small", {}, `${count(r.count)}-mal`), r.grp && h("small", {}, GROUPS[r.grp] || r.grp))));
        return out;
      });
    }

    // -------------------------------------------------------------- Verlauf
    // Alle Messwerte eines Knotens als Kacheln
    tiles(n) {
      const l = n.link || {}, own = n.custom?.labels || {};
      const flows = (n.sources || []).map((q) => {
        if (q.kind === "dns") return { ...q, id: "dns", label: own.dns || "DNS geblockt", text: [share(q.up, q.down), `${count(q.up)} Anfragen`], part: null, color: "" };
        const [id, label] = SOURCES[q.kind], max = q.kind === "link" ? l.max_down : q.kind === "wan" ? n.wan?.max_down : 0;
        return { ...q, id, label: own[id] || label, text: q.down != null ? [`↓ ${rate(q.down)}`, `↑ ${rate(q.up)}`] : ["–"], part: max && q.down != null ? q.down / max : null, color: "var(--down)" };
      });
      return [...flows, ...Object.entries(STATS).filter(([m]) => n.stats?.[m]).map(([m, [label, fmt]]) => {
        const v = n.stats[m].value;
        return { id: m, stat: m, key: n.stats[m].key, label: own[m] || label, text: [v != null ? fmt(v) : "–"], part: v != null && fmt === pc ? v / 100 : null, color: v != null ? level(m, v) : "" };
      })];
    }
    histState(id) { return (this.hist[id] ||= { period: "day", offset: 0, mode: null, table: false, pick: null }); }
    // Kacheln plus Verlauf der angeklickten Kachel. refresh() zeigt neue Messwerte.
    explore(box, node, id) {
      const st = this.histState(id), grid = h("div", { class: "tiles" }), chartBox = h("div");
      let current = null;
      const pick = (q, n) => { current = q; chartBox.replaceChildren(h("h3", {}, `Verlauf: ${q.label}`)); this.history(chartBox, n, q, st); };
      const refresh = () => {
        const n = this.byId.get(node.id), list = n ? this.tiles(n) : [];
        if (!list.length) { grid.replaceChildren(); chartBox.replaceChildren(h("div", { class: "note" }, icon("warn", 18), "Für dieses Gerät gibt es keine Messwerte.")); current = null; return; }
        const focus = this.shadowRoot.activeElement?.dataset?.tile, wanted = list.find((q) => q.id === (current?.id ?? st.pick)) || list.find((q) => q.key && q.key === n.traffic?.key) || list.find((q) => q.text[0] !== "–") || list[0];
        if (!current || current.id !== wanted.id || current.key !== wanted.key || current.minus !== wanted.minus) pick(wanted, n);
        grid.replaceChildren(...list.map((q) => h("button", { class: "tile", "data-tile": q.id, "aria-pressed": String(q.id === current.id), title: q.label, onclick: () => { st.pick = q.id; st.mode = null; pick(q, n); refresh(); } },
          h("small", {}, q.label), q.text.map((x) => h("b", {}, x)), q.part != null && h("div", { class: "meter" }, h("i", { style: { width: `${Math.min(100, q.part * 100)}%`, background: q.color } })))));
        if (focus) grid.querySelector(`[data-tile="${focus}"]`)?.focus({ preventScroll: true });
      };
      box.append(grid, chartBox);
      refresh();
      return { refresh };
    }
    history(box, n, source, st) {
      const out = h("div", { class: "loading", style: { "min-height": "240px" } }), bar = h("div");
      box.append(bar, out);
      let data = null, token;
      const label = () => {
        if (!data) return "";
        const a = data.start, b = data.end - 1, f = { day: "numeric", month: "short", year: "numeric" };
        return { day: day(a, { weekday: "long", ...f }), week: `${day(a, { day: "numeric", month: "short" })} bis ${day(b, f)}`, month: day(a, { month: "long", year: "numeric" }), year: String(new Date(a * 1000).getFullYear()), total: `seit ${day(a, f)}` }[data.period];
      };
      const draw = () => {
        const link = source.kind === "link", dns = source.kind === "dns", plain = link || (source.stat && source.stat !== "power"), mode = plain ? "rate" : st.mode || (dns || ["day", "week"].includes(st.period) ? "rate" : "amount");
        bar.replaceChildren(
          h("div", { class: "tools" }, this.seg(PERIODS, st.period, (v) => { st.period = v; st.offset = 0; st.mode = null; load(); }),
          !plain && this.seg(dns ? { rate: "Anteil", amount: "Anfragen" } : source.stat ? { rate: "Leistung", amount: "Verbrauch" } : { rate: "Durchsatz", amount: "Menge" }, mode, (v) => { st.mode = v; draw(); })),
          h("div", { class: "tools" }, st.period !== "total" && h("button", { class: "btn icon", "aria-label": "Früher", onclick: () => { st.offset--; load(); } }, icon("left", 16)),
            h("strong", {}, label()), st.period !== "total" && h("button", { class: "btn icon", "aria-label": "Später", disabled: st.offset >= 0, onclick: () => { st.offset++; load(); } }, icon("right", 16)),
            h("button", { class: "btn icon", "aria-label": "Als Tabelle", "aria-pressed": String(st.table), onclick: () => { st.table = !st.table; draw(); } }, icon("table", 16))));
        if (!data) return;
        const [down, up] = source.swap ? ["up", "down"] : ["down", "up"];
        const view = { ...data, rows: data.rows.map((r) => ({ ts: r.ts, down: r[down], up: r[up], peak_down: r[`peak_${down}`], peak_up: r[`peak_${up}`] })) };
        const spec = specOf(source, mode), kpi = (label, value) => h("div", {}, h("small", {}, label), h("b", {}, value)), top = (k) => Math.max(...view.rows.map((r) => r[`peak_${k}`]));
        const hint = (text) => h("p", { style: { color: "var(--ink2)", "font-size": "12px" } }, text), fmt = source.stat && STATS[source.stat][1];
        const sums = link ? hint("Höchste Verbindungsrate je Abschnitt. Sie zeigt, wie schnell die Funkverbindung wäre, nicht was übertragen wurde.")
          : dns ? h("div", { class: "sum" }, kpi("Geblockt", share(data.total_up, data.total_down)), kpi("Geblockte Anfragen", count(data.total_up)), kpi("Alle Anfragen", count(data.total_down)))
          : source.stat ? h("div", { class: "sum" }, kpi("Durchschnitt", fmt(data.total_down / Math.max(1, data.total_up) / 100)), kpi("Höchstwert", view.rows.length ? fmt(top("down") / 100) : "–"), source.stat === "power" ? kpi("Verbrauch", energy(data.total_down / 360000)) : null)
          : h("div", { class: "sum" }, kpi("Empfangen", bytes(data[`total_${down}`])), kpi("Gesendet", bytes(data[`total_${up}`])), source.minus || !view.rows.length ? null : kpi("Spitze ↓ / ↑", `${rate(top("down"))} / ${rate(top("up"))}`));
        const note = source.minus ? hint("Portzähler minus Internetverkehr, ungefähr. Nur Zeiten, in denen beides erfasst wurde.") : source.kind === "lan" ? hint(this.localText()) : dns ? hint("Die Kachel zählt seit dem letzten Neustart der FRITZ!Box, der Verlauf seit Beginn der Aufzeichnung.") : "";
        if (!view.rows.length) { out.replaceChildren(h("div", { class: "empty" }, "Für diesen Zeitraum sind keine Werte gespeichert.", source.kind === "net" && this.monitorText(n) ? h("p", {}, this.monitorText(n)) : ""), note); return; }
        const c = chart(view, out.clientWidth || 400, spec);
        out.replaceChildren(sums, note, spec.series.length > 1 ? h("div", { class: "legend" }, spec.series.map(([, color, label]) => h("span", {}, h("i", { style: { background: color } }), label))) : "", st.table
          ? h("div", { class: "scroll", style: { "max-height": "300px", overflow: "auto" } }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Zeit"), spec.series.map(([, , label]) => h("th", { class: "n" }, label)))),
            h("tbody", {}, [...view.rows].reverse().map((r) => h("tr", {}, h("td", {}, c.title(r)), spec.series.map(([k]) => h("td", { class: "n" }, c.fmt(c.val(r, k)))))))))
          : c.box);
      };
      const load = async () => {
        const mine = (token = {});
        out.classList.add("loading");
        if (!data) draw();
        try {
          const res = await this.ws("history", { key: source.key, ...(source.minus ? { minus: source.minus } : {}), period: st.period, offset: st.offset });
          if (mine !== token) return;
          data = res;
          out.classList.remove("loading");
          draw();
        } catch (err) { if (mine === token) { out.classList.remove("loading"); out.replaceChildren(h("div", { class: "empty" }, `Kein Verlauf: ${err.message || err.code}`)); } }
      };
      load();
      return { load, draw };
    }
    view_history() {
      const nodes = this.data.nodes.filter((n) => this.tiles(n).length).sort((a, b) => (a.kind === "client") - (b.kind === "client") || a.name.localeCompare(b.name, LOC));
      if (!nodes.length) { this.$.body.replaceChildren(h("div", { class: "empty" }, "Noch keine Messwerte.")); return; }
      const current = nodes.find((n) => n.id === this.histNode) || this.byId.get(this.data.gateway) || nodes[0];
      const label = (n) => n.name;
      const pick = h("select", { "aria-label": "Komponente", onchange: (e) => { this.histNode = e.target.value; this.view_history(); } }, nodes.map((n) => h("option", { value: n.id }, label(n))));
      pick.value = current.id;
      const panel = h("div", { class: "panel" });
      this.$.body.replaceChildren(h("div", { class: "pad" }, h("div", { class: "tools" }, pick), panel));
      this.explorer = this.explore(panel, current, "main");
    }

    // -------------------------------------------------------------- Speicher
    async view_storage() {
      const body = this.$.body, panel = h("div", { class: "panel" }, h("div", { class: "empty" }, "Wird geladen …"));
      body.replaceChildren(h("div", { class: "pad" }, panel));
      let info;
      try { info = await this.ws("storage"); } catch (err) { panel.replaceChildren(h("div", { class: "empty" }, `Keine Daten: ${err.message || err.code}`)); return; }
      if (this.tab === "storage") this.storage(panel, info);
    }
    storage(panel, info, done) {
      const o = info.options, keep = (d) => (d ? `${d} Tage` : "unbegrenzt");
      const rows = [["t5m", "5-Minuten-Werte", o.keep_5m_days], ["t1h", "Stundenwerte", o.keep_1h_days], ["t1d", "Tageswerte", o.keep_1d_days], ["events", "Anmeldungen und Roaming", o.keep_events_days], ["logs", "Protokolle", o.keep_logs_days]];
      const what = h("select", { "aria-label": "Umfang" }, h("option", { value: "" }, "Alle Komponenten"), [...this.data.nodes].sort((a, b) => a.name.localeCompare(b.name, LOC)).map((n) => h("option", { value: n.id }, n.name)));
      const tier = h("select", { "aria-label": "Datenart" }, h("option", { value: "" }, "Alle Daten"), rows.map(([id, l]) => h("option", { value: id }, l)));
      const age = h("select", { "aria-label": "Alter" }, [[365, "älter als 1 Jahr"], [90, "älter als 90 Tage"], [30, "älter als 30 Tage"], [7, "älter als 7 Tage"], [0, "gesamter Zeitraum"]].map(([v, l]) => h("option", { value: v }, l)));
      const actions = h("div", { class: "tools", style: { margin: "0" } }), text = (e) => e.options[e.selectedIndex].text;
      const ask = () => actions.replaceChildren(h("button", { class: "btn", onclick: confirm }, icon("trash", 16), "Löschen …"));
      const confirm = () => actions.replaceChildren(h("span", {}, `${text(what)}, ${text(tier)}, ${text(age)}: endgültig löschen?`),
        h("button", { class: "btn danger", onclick: async (e) => {
          e.target.disabled = true;
          try {
            const res = await this.ws("purge", { older_than_days: +age.value, ...(what.value ? { node: what.value } : {}), ...(tier.value ? { tiers: [tier.value] } : {}) });
            this.storage(panel, res, `Gelöscht. Der Verlauf belegt jetzt ${bytes(res.size)}.`);
          } catch (err) { actions.replaceChildren(`Löschen fehlgeschlagen: ${err.message || err.code}`); }
        } }, "Endgültig löschen"), h("button", { class: "btn", onclick: ask }, "Abbrechen"));
      for (const el of [what, tier, age]) el.addEventListener("change", ask);
      ask();
      const cap = o.max_mb * 1024 * 1024;
      panel.replaceChildren(h("div", { class: "sum" }, h("div", {}, h("small", {}, "Verlauf belegt"), h("b", {}, bytes(info.size)), cap ? h("small", {}, `Grenze ${num(o.max_mb)} MB`) : null), h("div", {}, h("small", {}, "Frei auf dem Datenträger"), h("b", {}, bytes(info.free)))),
        info.trimmed && h("div", { class: "note" }, icon("warn", 18), "Die Größengrenze ist erreicht. Älteste Feinwerte wurden automatisch gelöscht.") || "",
        done ? h("div", { class: "note", role: "status" }, icon("check", 18), done) : "",
        h("div", { class: "scroll" }, h("table", { style: { "margin-top": "8px" } }, h("thead", {}, h("tr", {}, h("th", {}, "Datenart"), h("th", { class: "n" }, "Einträge"), h("th", { class: "n" }, "Ältester"), h("th", { class: "n" }, "Aufbewahrung"))),
          h("tbody", {}, rows.map(([id, l, d]) => h("tr", {}, h("td", {}, l), h("td", { class: "n" }, num(info.tiers[id].rows)), h("td", { class: "n" }, info.tiers[id].oldest ? day(info.tiers[id].oldest, {}) : "–"), h("td", { class: "n" }, keep(d))))))),
        this.admin ? h("div", {}, h("h3", {}, "Verlauf löschen"), h("div", { class: "tools" }, what, tier, age), actions,
          h("p", { style: { color: "var(--ink2)", "font-size": "12px" } }, "Aufbewahrung und Größengrenze stellst du in den Optionen der Integration ein.")) : "");
    }

    // ---------------------------------------------------------- Detailansicht
    fields(n) {
      const l = n.link || {}, w = n.wan, f = [];
      const add = (id, label, value) => { if (value != null && value !== "" && value !== "–") f.push([id, label, value]); };
      const parent = this.byId.get(n.parent);
      add("status", "Status", n.online ? "online" : n.kind === "client" ? "offline" : "nicht erreichbar");
      if (parent) add("parent", "Verbunden mit", h("button", { style: { color: "var(--down)" }, onclick: () => this.select(parent.id) }, parent.name));
      if (l.port && parent) add("port", "Anschluss", this.portName(parent, l.port));
      if (l.uplink_port) add("uplink", "Uplink-Anschluss", this.portName(n, l.uplink_port));
      add("link", "Verbindung", l.type === "wlan" ? ["WLAN", l.band, l.channel && `Kanal ${l.channel}`].filter(Boolean).join(", ") : n.parent ? "Kabel" : null);
      add("ssid", "WLAN-Name", l.ssid);
      if (l.signal != null) add("signal", "Signal", h("span", {}, signal(l.signal), ` ${l.signal} dBm, ${signalText(l.signal)}`));
      if (l.type === "wlan" && l.max_down) add("linkmax", "Mögliche WLAN-Rate ↓ / ↑", `${rate(l.max_down)} / ${rate(l.max_up)}`);
      if (l.speed) add("speed", "Linkgeschwindigkeit", rate(l.speed));
      if (n.kind === "client") {
        add("login", "Letzte Anmeldung", n.last_login ? stamp(n.last_login) : n.first_seen ? `vor Beginn der Aufzeichnung (${stamp(n.first_seen)})` : null);
        add("seen", "Zuletzt gesehen", n.online ? "jetzt" : stamp(n.last_seen));
        add("first", "Erstmals erfasst", stamp(n.first_seen));
        if (n.guest) add("guest", "Gastnetz", "ja");
      }
      if (w) {
        add("wan", "Internetzugang", `${w.access || "WAN"}, ${w.connected ? "verbunden" : "getrennt"}`);
        add("wan_ip", "Öffentliche IPv4", w.ip); add("wan_uptime", "Verbunden seit", w.uptime != null ? span(w.uptime) : null);
        if (w.max_down) add("wan_max", "Leitungskapazität ↓ / ↑", `${rate(w.max_down)} / ${rate(w.max_up)}`);
        if (w.noise_down != null) add("wan_noise", "Störabstand ↓ / ↑", `${num(w.noise_down)} / ${num(w.noise_up)} dB`);
        if (w.attenuation_down != null) add("wan_att", "Leitungsdämpfung ↓ / ↑", `${num(w.attenuation_down)} / ${num(w.attenuation_up)} dB`);
      }
      if (n.dns) add("dns_state", "DNS-Filter", n.dns.enabled ? `eingeschaltet, ${count(n.dns.lists.filter((l) => l.enabled).length)} Listen` : "ausgeschaltet");
      if (n.poe) add("poe", "PoE-Leistung", `${num(n.poe.used)} von ${num(n.poe.max)} W`);
      add("ip", "IP-Adresse", n.ip); add("mac", "MAC-Adresse", n.mac?.toUpperCase());
      add("model", "Modell", n.model); add("vendor", "Hersteller", n.manufacturer); add("firmware", "Firmware", n.firmware); add("serial", "Seriennummer", n.serial);
      add("uptime", "Betriebszeit", n.uptime != null ? span(n.uptime) : null);
      return f;
    }
    renderDrawer(live) {
      const n = this.byId.get(this.selected), d = this.$.drawer;
      if (!n) { this.selected = null; return; }
      const custom = n.custom || {}, top = d.scrollTop, edit = this.editing;
      const inputs = { labels: {}, ports: {}, sensors: {} };
      const text = (value, placeholder, label) => h("input", { type: "text", value: value || "", placeholder, "aria-label": label, maxlength: 80 });
      let head;
      if (edit) { inputs.name = text(custom.name, n.auto_name, "Name"); head = inputs.name; } else head = h("h4", {}, n.name);
      const save = async (ev) => {
        ev.target.disabled = true;
        const values = (o) => Object.fromEntries(Object.entries(o).map(([k, i]) => [k, i.value.trim()]));
        const changes = { name: inputs.name.value.trim(), icon: inputs.icon.value, labels: values(inputs.labels), ports: values(inputs.ports), sensors: values(inputs.sensors) };
        if (inputs.parent) changes.parent = inputs.parent.value || null;
        try { await this.ws("override", { node: n.id, changes }); this.editing = false; this.render(); }
        catch (err) { ev.target.disabled = false; ev.target.after(` Speichern fehlgeschlagen: ${err.message || err.code}`); }
      };
      const fields = this.fields(n), parts = [
        h("div", { class: "top" }, h("div", { class: "node", style: { position: "static", padding: "8px" } }, icon(iconOf(n), 28)),
          h("div", { style: { flex: 1, "min-width": 0 } }, head, h("div", { style: { color: "var(--ink2)" } }, KIND[n.kind])),
          this.admin && !edit ? h("button", { class: "btn icon", "aria-label": "Bezeichnungen bearbeiten", onclick: () => { this.editing = true; this.renderDrawer(); } }, icon("edit", 16)) : null,
          h("button", { class: "btn icon", "aria-label": "Schließen", onclick: () => this.select(null) }, icon("close", 16))),
      ];
      if (edit) {
        inputs.icon = h("select", { "aria-label": "Symbol" }, h("option", { value: "" }, "Symbol: automatisch"), Object.entries({ ...CLIENT_ICONS, gateway: "Router", switch: "Switch", ap: "Access Point" }).map(([v, l]) => h("option", { value: v }, l)));
        inputs.icon.value = custom.icon || "";
        const rows = [inputs.icon];
        if (n.id !== this.data.root) {
          inputs.parent = h("select", { "aria-label": "Verbunden mit" }, h("option", { value: "" }, "Verbindung: automatisch"), this.data.nodes.filter((m) => m.kind !== "client" && m.id !== n.id).map((m) => h("option", { value: m.id }, `Verbunden mit ${m.name}`)));
          inputs.parent.value = custom.parent || "";
          rows.push(inputs.parent);
        }
        parts.push(h("div", { class: "tools", style: { "margin-top": "14px" } }, rows), h("div", { class: "note" }, icon("edit", 18), "Name, Feldbezeichnungen und Portnamen sind frei wählbar. Leere Felder zeigen wieder die Vorgabe."));
      }
      if (n.error) parts.push(h("div", { class: "note bad" }, icon("warn", 18), h("div", {}, n.error.kind === "auth" ? "Anmeldung abgelehnt. Zugangsdaten in der Integration prüfen. Nächster Versuch nach 15 Minuten." : `Letzte Abfrage fehlgeschlagen: ${n.error.text}`)));
      if (n.warnings?.includes("no_fdb")) parts.push(h("div", { class: "note" }, icon("warn", 18), h("div", {}, "Der Switch liefert keine MAC-Tabelle. Angeschlossene Geräte lassen sich über „Bearbeiten“ von Hand zuordnen.")));
      if (!edit) {
        // Verlauf und Protokoll bleiben bei neuen Messwerten stehen
        if (live && this.extra?.id === n.id) this.extra.view?.refresh();
        else {
          const extra = (this.extra = { id: n.id, box: h("div"), log: h("div") });
          queueMicrotask(() => this.fillExtra(n, extra));
        }
        parts.push(this.extra.box, h("h3", {}, "Details"));
      } else for (const q of this.tiles(n)) fields.push([q.id, (SOURCES[q.kind] || STATS[q.stat])[q.stat ? 0 : 1], q.text.join("  ")]);
      parts.push(h("dl", { class: edit ? "edit" : "" }, fields.map(([id, label, value]) => {
        if (edit) inputs.labels[id] = text(custom.labels?.[id], label, `Bezeichnung für ${label}`);
        return [h("dt", {}, edit ? inputs.labels[id] : custom.labels?.[id] || label), h("dd", {}, value)];
      })));
      if (edit) parts.push(...this.sensorInputs(n, inputs));
      else parts.push(this.extra.log);
      if (n.radios?.length) parts.push(h("h3", {}, "WLAN-Netze"), h("ul", { class: "log" }, n.radios.map((r) => h("li", {}, icon("wifi", 16), h("div", { class: "t" }, r.ssid), h("time", {}, [r.band, r.channel && `Kanal ${r.channel}`, r.guest && "Gast"].filter(Boolean).join(", "))))));
      if (n.dns?.enabled && n.dns.lists.length) parts.push(h("h3", {}, "DNS-Filterlisten"), h("ul", { class: "log" }, n.dns.lists.map((l) => h("li", {}, h("span", { class: `dot ${!l.enabled ? "idle" : l.ready ? "" : "off"}`, title: !l.enabled ? "ausgeschaltet" : l.ready ? "aktiv" : "nicht geladen" }),
        h("div", { class: "t" }, h("b", {}, l.name || "Ohne Namen"), h("span", {}, l.entries != null ? `${count(l.entries)} Einträge` : "")), h("time", { title: "Letzte Aktualisierung" }, stamp(l.updated))))));
      if (n.ports?.length) parts.push(...this.ports(n, edit, inputs));
      if (edit) parts.push(h("div", { class: "tools", style: { "margin-top": "16px" } }, h("button", { class: "btn main", onclick: save }, "Speichern"), h("button", { class: "btn", onclick: () => { this.editing = false; this.renderDrawer(); } }, "Abbrechen")));
      d.replaceChildren(...parts.filter(Boolean));
      if (live) d.scrollTop = top;
    }
    // Messwerte aus beliebigen Home-Assistant-Sensoren, z. B. Messsteckdose oder Systemmonitor
    sensorInputs(n, inputs) {
      const units = { cpu: ["%"], ram: ["%"], disk: ["%"], temp: ["°C", "°F"], power: ["W", "kW"] };
      const out = [h("h3", {}, "Messwerte aus Home Assistant"), h("p", { style: { color: "var(--ink2)", "font-size": "12px", margin: "0 0 4px" } }, "Sensor zuordnen, etwa die Leistung einer Messsteckdose. Leer = automatisch.")];
      for (const unit of [...new Set(Object.values(units).map(String))]) {
        const fits = Object.values(this._hass.states).filter((e) => e.entity_id.startsWith("sensor.") && unit.split(",").includes(e.attributes.unit_of_measurement));
        out.push(h("datalist", { id: `dl-${unit}` }, fits.map((e) => h("option", { value: e.entity_id }, e.attributes.friendly_name || e.entity_id))));
      }
      return [...out, h("dl", {}, Object.entries(units).map(([m, unit]) => {
        const now = n.stats?.[m], from = now && !n.custom?.sensors?.[m] ? now.entity || { device: "vom Gerät", poe: "PoE-Messung" }[now.source] : "kein Wert";
        inputs.sensors[m] = h("input", { type: "text", list: `dl-${unit}`, maxlength: 255, value: n.custom?.sensors?.[m] || "", placeholder: from, "aria-label": `Sensor für ${STATS[m][0]}`, autocomplete: "off", style: { width: "100%" } });
        return [h("dt", {}, STATS[m][0]), h("dd", {}, inputs.sensors[m])];
      }))];
    }
    fillExtra(n, extra) {
      const box = extra.log, hint = n.kind === "client" && n.online && this.monitorText(n);
      extra.view = this.explore(extra.box, n, "drawer");
      if (hint) extra.box.append(h("div", { class: "note" }, icon("warn", 18), h("div", {}, hint)));
      if (n.kind !== "client" && n.configured !== false && this.admin && this.data.logs) {
        const list = h("ul", { class: "msgs slim" }), all = h("button", { class: "btn", style: { "margin-top": "10px" }, onclick: () => { this.logs = { level: "all", device: n.id, q: "" }; this.tab = "logs"; this.select(null); } }, "Alle Meldungen");
        this.ws("logs", { device: n.id, limit: 8 }).then((res) => { if (res.rows.length) { list.replaceChildren(...this.logRows(res.rows, true)); box.append(h("h3", {}, "Protokoll"), list, all); } }).catch(() => {});
      }
      if (n.kind === "client") {
        const log = h("ul", { class: "log" });
        box.append(h("h3", {}, "Anmeldungen und Roaming, 30 Tage"), log);
        this.ws("events", { hours: 720, mac: n.mac }).then((res) => {
          const name = (mac) => this.data.nodes.find((m) => m.kind !== "client" && m.mac === mac)?.name || mac?.toUpperCase() || "unbekannt";
          const rows = res.events.sort((a, b) => b.ts - a.ts).slice(0, 40);
          log.replaceChildren(...(rows.length ? rows.map((e) => this.logRow(e, null, name)) : [h("li", {}, "Noch keine Ereignisse.")]));
        }).catch(() => log.replaceChildren(h("li", {}, "Protokoll nicht verfügbar.")));
      }
    }
    ports(n, edit, inputs) {
      const on = (id) => this.data.nodes.filter((m) => m.parent === n.id && m.link?.port === id);
      const out = [h("h3", {}, "Anschlüsse")];
      if (edit) return [...out, h("dl", {}, n.ports.map((p) => {
        inputs.ports[p.id] = h("input", { type: "text", maxlength: 80, value: n.custom?.ports?.[p.id] || "", placeholder: this.portName({ ...n, custom: {} }, p.id), "aria-label": `Name für ${p.name}` });
        return [h("dt", {}, this.portName({ ...n, custom: {} }, p.id)), h("dd", {}, inputs.ports[p.id])];
      }))];
      if (n.kind === "switch") out.push(h("div", { class: `face ${n.ports.length <= 10 ? "one" : ""}` }, n.ports.map((p) => {
        const label = p.name.replace(/\D+/g, "").slice(-2) || p.name.slice(0, 3), slow = p.up && p.speed && p.speed < 1e9;
        return h("button", { class: `port ${p.up ? (slow ? "slow" : "up") : ""} ${n.link?.uplink_port === p.id ? "link" : ""}`, title: `${this.portName(n, p.id)}: ${p.up ? rate(p.speed) : "nicht verbunden"}${p.poe === "on" ? ", PoE aktiv" : ""}`,
          onclick: () => this.shadowRoot.getElementById(`p-${p.id}`)?.scrollIntoView({ block: "center" }) }, label, p.poe === "on" && h("span", { class: "p" }, "⚡"));
      })), h("div", { class: "legend", style: { margin: "8px 0" } }, h("span", {}, h("i", { style: { background: "#0b7a1c" } }), "ab 1 Gbit/s"), h("span", {}, h("i", { style: { background: "#8a5a00" } }), "langsamer"), h("span", {}, h("i", { style: { border: "2px solid var(--down)" } }), "Uplink"), n.poe && h("span", {}, "⚡ PoE aktiv")));
      const used = n.ports.filter((p) => p.up || on(p.id).length);
      out.push(h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Anschluss"), h("th", { class: "n" }, "↓ zum Gerät"), h("th", { class: "n" }, "↑ vom Gerät"))), h("tbody", {}, used.map((p) => {
        const list = on(p.id);
        return h("tr", { id: `p-${p.id}` }, h("td", {}, h("b", { style: { "font-weight": 500 } }, this.portName(n, p.id)), h("div", { style: { color: "var(--ink2)", "font-size": "12px" } },
          n.link?.uplink_port === p.id ? "Uplink" : list.length ? list.slice(0, 3).map((m, i) => [i ? ", " : "", h("button", { style: { color: "var(--down)" }, onclick: () => this.select(m.id) }, m.name)]) : "", list.length > 3 ? ` und ${list.length - 3} weitere` : "", p.power ? ` ${watt(p.power)} PoE` : "", p.errors ? ` ${num(p.errors)} Fehler` : "")),
          h("td", { class: "n" }, rate(p.traffic?.down)), h("td", { class: "n" }, rate(p.traffic?.up)));
      }))));
      return out;
    }
  }
  const TABS = { map: "Netzplan", list: "Geräte", roam: "Roaming", logs: "Protokoll", history: "Datenverlauf", storage: "Speicher" };

  if (!customElements.get("network-dashboard-card")) {
    customElements.define("network-dashboard-card", NetworkDashboardCard);
    (window.customCards ||= []).push({ type: "network-dashboard-card", name: "Netzwerk-Dashboard", description: "Netzplan, Durchsatz, Roaming und Verlauf", preview: false });
    console.info(`%c Netzwerk-Dashboard ${VERSION} `, "background:#1f6fcb;color:#fff;border-radius:3px");
  }
})();
