# Netzwerk-Dashboard für Home Assistant

Zeigt Router, Repeater, Switches und alle Endgeräte in einer interaktiven Karte: Netzplan, Durchsatz (Internet und lokal), Auslastung, Strom, Roaming und Datenverlauf.
Die Integration liest nur. Sie ändert nichts an deinen Netzwerkgeräten.

Es stehen keine Gerätemodelle im Code. Modell, Firmware und Portanzahl kommen vom Gerät. Unterstützt werden:

| Zugang | Geräte |
| --- | --- |
| TR-064 | FRITZ!Box, FRITZ!Repeater |
| SNMP v1, v2c, v3 | Switches von HP, HPE, Aruba und anderen Herstellern, die die Standard-MIBs liefern |

## Installation über HACS (empfohlen)

1. In Home Assistant **HACS** öffnen, oben rechts **⋮ → Benutzerdefinierte Repositories**.
2. Die GitHub-Adresse dieses Repositories eintragen, Typ **Integration** wählen und hinzufügen.
3. „Netzwerk-Dashboard“ in HACS öffnen und **Herunterladen** wählen.
4. Home Assistant neu starten, dann wie unten beschrieben einrichten.

Neue Versionen zeigt HACS als Update an. Benötigt wird Home Assistant 2026.3 oder neuer.

## Installation von Hand

`custom_components/network_dashboard` nach `/config/custom_components/` kopieren und Home Assistant neu starten.

## Einrichten

1. **Einstellungen → Geräte & Dienste → Integration hinzufügen → Netzwerk-Dashboard**
2. Dort **Gerät hinzufügen** für jeden Router, Repeater und Switch. Der Zugang wird sofort geprüft.
3. Im Dashboard eine Ansicht vom Typ **Panel (eine Karte)** anlegen und die Karte **Netzwerk-Dashboard** einfügen. Die Karte ist in der Integration enthalten, eine Ressource ist nicht nötig. Fehlt sie, den Browser neu laden.

```yaml
type: custom:network-dashboard-card
title: Netzwerk          # optional
show_clients: true       # optional, Endgeräte im Netzplan
default_tab: map         # optional: map, list, roam, logs, history, storage
```

## Geräte vorbereiten

### FRITZ!Box

- **Heimnetz → Netzwerk → Netzwerkeinstellungen:** „Zugriff für Anwendungen zulassen“ und „Statusinformationen über UPnP übertragen“ einschalten.
- Einen Benutzer mit dem Recht „FRITZ!Box-Einstellungen“ verwenden.
- Ist die Integration **FRITZ!Box Tools** schon eingerichtet, übernimmt „Zugang aus FRITZ!Box Tools übernehmen“ deren Zugangsdaten. Es wird nichts kopiert, Passwortänderungen gelten automatisch.

**Internet-Durchsatz je Gerät, auch für WLAN (ab FRITZ!OS 8):** Die FRITZ!Box zeichnet ihn nur für Geräte auf, bei denen das eingeschaltet ist: **Heimnetz → Netzwerk → Gerät bearbeiten → „Internet-Datenraten (Downstream & Upstream) für dieses Gerät speichern“**. Die Karte weist bei jedem Gerät darauf hin, das fehlt. In der Integration ist „Online-Monitor“ ab Werk eingeschaltet. Der Port der Weboberfläche wird automatisch bestimmt und lässt sich im Gerätedialog festlegen.

**CPU, RAM, Temperatur, Energiebedarf** liest die Integration aus der Weboberfläche. Der Energiebedarf ist ein Anteil vom Höchstwert, keine Watt-Angabe.

**DNS-Filter (ab FRITZ!OS 8.50):** Ist er eingeschaltet, zeigt die Karte den Anteil geblockter Anfragen, die Anzahl und die Filterlisten. Nötig sind dieselbe Anmeldung und das Recht „FRITZ!Box-Einstellungen“ wie beim Online-Monitor.

**Protokoll:** Die Ereignisse von FRITZ!Box und FRITZ!Repeater holt die Integration jede Minute selbst ab.

### FRITZ!Repeater

Im Mesh erscheint der Repeater auch ohne eigenen Eintrag, samt seinen WLAN-Geräten. Ein eigener Eintrag ergänzt Betriebszeit, Seriennummer und LAN-Durchsatz. Hat der Repeater nur ein Passwort, bleibt der Benutzername leer.

### Aruba-Switch (mit ArubaOS-Switch)

Variante mit Benutzername und Passwort (SNMPv3), nur lesend:

```
configure terminal
snmpv3 enable
snmpv3 user homeassistant auth sha PASSWORT1 priv aes PASSWORT2
snmpv3 group operatorauth user homeassistant sec-model ver3
write memory
```

Im Dialog **SNMPv3**, Authentifizierung `SHA`, Verschlüsselung `AES-128` wählen.
Die Verfahren im Dialog müssen zu denen des Benutzers auf dem Switch passen. Anzeigen lassen sie sich dort mit `show snmpv3 user`.
Ab Werk ist oft die Community `public` mit Schreibrecht eingerichtet (prüfen mit `show snmp-server`). Wird sie nicht gebraucht: `no snmp-server community public`.

**Lokale Datenrate je Gerät, auch für WLAN (sFlow):** Der Switch schickt Stichproben der Pakete an Home Assistant, die Integration rechnet sie je MAC-Adresse hoch.

1. **Integration → Konfigurieren → sFlow-Empfang:** `6343` eintragen.
2. Auf dem Switch (HOME-ASSISTANT-IP und PORTS ersetzen, z. B. `1-16`):

```
configure terminal
sflow 1 destination HOME-ASSISTANT-IP 6343
sflow 1 sampling PORTS 512
write memory
```

Kleinere Werte als 512 messen genauer und belasten den Switch stärker. Läuft Home Assistant in einem Container ohne Host-Netzwerk, den UDP-Port freigeben. Angenommen werden nur Pakete von eingerichteten Geräten.

### HP-Switch (einfache, webverwaltete Modelle)

Diese Switches können nur SNMP v1/v2c mit Lese-Community, keinen Benutzernamen. Im Dialog **SNMP v1/v2c** wählen und die Community aus der Weboberfläche des Switches eintragen. Das Web-Passwort wird nicht gebraucht.
Antwortet der Switch nicht, Version `1` probieren.

### Protokolle der Switches (Syslog)

1. In den Optionen der Integration **Syslog-Empfang, UDP-Port** auf `514` setzen. Ist der Port belegt, einen anderen wählen; der Switch muss ihn dann ebenfalls einstellen können.
2. Dem Switch die Adresse von Home Assistant als Syslog-Server nennen.

Aruba-Switch (mit ArubaOS-Switch):

```
configure
logging <IP-von-Home-Assistant>
logging severity info
write memory
```

`info` meldet auch Portwechsel. Wer nur Auffälliges sehen will, nimmt `warning`.

HP-Switch: in der Weboberfläche bei den Protokoll-Einstellungen (oft **Diagnostics → Log Configuration**) Syslog einschalten und die Adresse eintragen.

Angenommen werden nur Meldungen von Adressen eingerichteter Geräte, höchstens 300 je Minute und Gerät. Syslog ist unverschlüsselt und nicht gegen gefälschte Absender geschützt. Port 514 gehört deshalb nur ins Heimnetz.

### Weitere Messwerte und Strom

Jedem Gerät lassen sich Sensoren aus Home Assistant zuordnen: Gerät anklicken, Stiftsymbol, **Messwerte aus Home Assistant**. So kommen etwa CPU und RAM eines NAS oder die Leistung einer Messsteckdose am Switch in die Karte. Kennt Home Assistant das Gerät über seine MAC-Adresse, werden passende Sensoren von selbst übernommen.

## Was die Karte zeigt

| Bereich | Inhalt |
| --- | --- |
| Netzplan | Internet, Router, Switches, Repeater, Endgeräte; umschaltbar zwischen Durchsatz, Lokal, Auslastung und Strom |
| Geräte | Durchsuchbare, sortierbare Liste, auch offline |
| Roaming | Zeitleiste je WLAN-Gerät und Protokoll der Wechsel |
| Protokoll | Meldungen aller Geräte; Filter nach Gerät, Auffälligem, Sicherheit und Text (nur Administratoren) |
| Datenverlauf | Tag, Woche, Monat, Jahr, Gesamt; als Durchsatz, Menge oder Tabelle; bei WLAN-Geräten auch die Verbindungsrate |
| Speicher | Belegung und Löschen nach Komponente, Datenart und Alter |

Ein Klick auf eine Komponente öffnet ihre Messwerte als Kacheln. Ein Klick auf eine Kachel zeigt deren Verlauf. Über das Stiftsymbol (nur Administratoren) lassen sich Name, Symbol, Portnamen und jede Feldbezeichnung ändern und die Verbindung von Hand zuordnen.

## Grenzen

- **Zwei verschiedene WLAN-Werte:** Die Datenrate aus der Mesh-Übersicht ist die Verbindungsrate, also wie schnell die Funkverbindung gerade wäre. Die Karte zeigt sie als „WLAN-Verbindungsrate“ mit eigenem Verlauf. Was ein Gerät wirklich überträgt, kommt aus dem Online-Monitor und heißt „Internet-Durchsatz“.
- **Online-Monitor:** Er umfasst nach AVMs Beschreibung die Internetnutzung, also keinen Verkehr innerhalb des Heimnetzes. Die Schnittstelle ist nicht dokumentiert und kann sich mit einem FRITZ!OS-Update ändern; dann fehlt nur dieser Wert. Die Einheit (Byte/s) ist nicht amtlich bestätigt: nach der Einrichtung einmal mit dem Online-Monitor der FRITZ!Box vergleichen.
- **Lokale Rate:** sFlow sieht nur Verkehr, der durch den Switch läuft. Reden zwei WLAN-Geräte am selben Access Point miteinander, sieht das niemand. Verkehr mit der FRITZ!Box selbst (etwa deren Netzwerkspeicher) zählt nicht als lokal. Es ist eine Hochrechnung: kleine Datenmengen sind ungenau. Ohne sFlow gibt es die lokale Rate nur für Kabelgeräte mit eigenem Switch-Port und aufgezeichnetem Internet-Durchsatz, als Differenz beider Werte.
- **Auslastung und Strom:** Was ein Gerät nicht meldet, fehlt. Einfache Switches liefern oft weder CPU noch RAM. Die eigene Leistungsaufnahme von Router und Switch misst nur eine Steckdose; vom Switch kommt allein die PoE-Leistung je Port.
- **Kabelgeräte:** Der gesamte Durchsatz ist der Portzähler des Switches. Er wird einem Gerät nur zugeordnet, wenn es allein am Port hängt. Geräte direkt an der FRITZ!Box haben keinen eigenen Zähler, für sie gibt es nur den Internet-Durchsatz.
- **DNS-Filter:** Die Schnittstelle ist nicht dokumentiert. Die FRITZ!Box nennt nur Summen seit ihrem Neustart, nicht welche Adressen oder Geräte betroffen waren.
- **Sicherheit im Protokoll:** Hervorgehoben werden gescheiterte Anmeldungen, Verstöße gegen Port-Sicherheit und neue Geräte im Netz, erkannt am Text der Meldung. Das ersetzt keine Angriffserkennung. Abgewehrte Zugriffe der Firewall meldet die FRITZ!Box nicht. Handys mit wechselnder MAC-Adresse erscheinen als neue Geräte.
- **Verlauf und Anmeldungen** beginnen mit der Einrichtung. Während Home Assistant aus ist, wird nichts erfasst.
- **Roaming** wird bei jeder Abfrage erkannt (Standard: 30 Sekunden). Kürzere Wechsel dazwischen fehlen.
- **32-Bit-Zähler:** Einfache Switches und der LAN-Zähler der FRITZ!-Geräte laufen bei 1 Gbit/s nach rund 34 Sekunden über. Das Abfrageintervall dafür bei höchstens 30 Sekunden lassen.
- **Netzplan:** Er entsteht aus Mesh-Daten, MAC-Tabellen und LLDP. Liefert ein Switch keine MAC-Tabelle, Geräte von Hand zuordnen.

## Speicher

Der Verlauf liegt in `/config/network_dashboard.db`. Aufbewahrung und Größengrenze stehen in den Optionen der Integration (Standard: 5-Minuten-Werte 14 Tage, Stundenwerte 400 Tage, Tageswerte unbegrenzt, Protokolle 30 Tage, höchstens 250 MB). Beim Erreichen der Grenze fallen zuerst die ältesten Feinwerte weg.
Löschen geht auch per Aktion `network_dashboard.purge_history`.

Zugangsdaten speichert Home Assistant wie bei jeder Integration unverschlüsselt in `/config/.storage`. Die Karte bekommt sie nie zu sehen.

## Entwicklung

`tests/sim.py` simuliert ein Heimnetz mit Router, Repeater und zwei Switches auf 127.0.0.1.

```bash
pip install pytest fritzconnection pysnmp && pytest tests
```
