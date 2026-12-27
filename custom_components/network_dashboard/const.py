"""Konstanten."""

DOMAIN = "network_dashboard"
VERSION = "1.3.0"
CARD_URL = f"/{DOMAIN}/network-dashboard-card.js"
DB_FILE = f"{DOMAIN}.db"
SUBENTRY_DEVICE = "device"

DRIVER_FRITZ = "fritz"
DRIVER_SNMP = "snmp"

CONF_DRIVER = "driver"
CONF_FRITZ_ENTRY = "fritz_entry"
CONF_ROLE = "role"
CONF_COMMUNITY = "community"
CONF_VERSION = "version"
CONF_AUTH_PROTO = "auth_protocol"
CONF_PRIV_PROTO = "priv_protocol"
CONF_PRIV_PASSWORD = "priv_password"
CONF_MONITOR = "online_monitor"
CONF_WEB_PORT = "web_port"

CONF_INTERVAL = "interval"
CONF_KEEP_5M = "keep_5m_days"
CONF_KEEP_1H = "keep_1h_days"
CONF_KEEP_1D = "keep_1d_days"
CONF_KEEP_EVENTS = "keep_events_days"
CONF_MAX_MB = "max_mb"
CONF_SFLOW = "sflow_port"
CONF_KEEP_LOGS = "keep_logs_days"
CONF_SYSLOG = "syslog_port"

DEFAULTS = {
    CONF_INTERVAL: 30,
    CONF_KEEP_5M: 14,
    CONF_KEEP_1H: 400,
    CONF_KEEP_1D: 0,
    CONF_KEEP_EVENTS: 365,
    CONF_MAX_MB: 250,
    CONF_SFLOW: 0,
    CONF_KEEP_LOGS: 30,
    CONF_SYSLOG: 0,
}

# Messwerte neben dem Durchsatz: %, %, %, °C, W, % vom Höchstbedarf
METRICS = ("cpu", "ram", "disk", "temp", "power", "energy")
ROLES = ["auto", "gateway", "switch", "ap"]
AUTH_PROTOCOLS = ["SHA", "SHA256", "SHA512", "MD5"]
PRIV_PROTOCOLS = ["aes", "aes256", "des", "none"]
