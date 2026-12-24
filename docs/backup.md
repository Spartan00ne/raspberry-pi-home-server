# Backup und Restore

Der Pi lässt sich jederzeit aus zwei Quellen vollständig wiederherstellen:

| Was | Woher | Werkzeug |
|---|---|---|
| Betriebssystem-Konfiguration, Härtung, Docker | Git (`ansible/`) | `ansible-playbook site.yml` |
| Code, Compose-Dateien, Dashboards, Alarmregeln | Git | Deploy-Timer ([ci-cd.md](ci-cd.md)) |
| Secrets (Tunnel-Token, Telegram, Grafana-Passwort, restic-Passwort) | Ansible Vault | `site.yml` |
| **Zustand**: Grafana-DB, Prometheus-Historie, Alertmanager-Silences | **restic-Backup** auf der Platte | `restore.yml` |
| **Cloud-Speicher**: Dateien, Datenbank, Nextcloud mit `config.php` | **Backup-Kopie** am [Backup-Ziel](backup-ziel.md) | Restore folgt mit #30 |

Gesichert wird deshalb nur der Zustand, also die drei Docker-Volumes des
Monitorings, und der Cloud-Speicher
([Backup-Kopie](#backup-kopie-des-cloud-speichers)). Code und Secrets gehören
nicht ins Backup: Sie liegen schon versioniert bzw. verschlüsselt im Repo und
würden im Backup nur ein weiteres Leck öffnen.

## Überblick

```
02:15 UTC tägl. homepage-backup.timer
                └─ scripts/backup
                   ├─ Platte eingehängt? Repository lesbar?
                   ├─ grafana, prometheus anhalten (ca. 30 s)
                   ├─ restic backup  ──────────────►  /mnt/data/restic-monitoring
                   ├─ Container wieder starten          (verschlüsselt, dedupliziert)
                   ├─ restic forget je Tag (7 täglich, 4 wöchentlich, 6 monatlich; sonntags prune)
                   └─ Metrik homepage_backup_*

So 03:15 UTC    homepage-restore-test.timer
                └─ scripts/restore-test
                   ├─ restic check --read-data
                   ├─ scripts/restore latest /var/tmp/...   ◄── derselbe Code wie im Ernstfall
                   ├─ Snapshot jünger als 26 h?
                   ├─ grafana.db: integrity_check, Benutzer vorhanden
                   ├─ Grafana + Prometheus als Wegwerf-Container (ohne Netzwerk) starten
                   │    Grafana: /api/health -> database ok
                   │    Prometheus: Messwerte von kurz vor dem Backup vorhanden
                   └─ Metrik homepage_restore_test_*
```

## Entscheidungen

- **restic** statt rsync: verschlüsselt (die Grafana-DB enthält
  Passwort-Hashes, und eine abgezogene USB-Platte ist an jedem Rechner
  lesbar), dedupliziert, mit Snapshots und eingebauter Integritätsprüfung.
- **Container kurz anhalten** statt Snapshot-APIs: Eine SQLite-DB oder TSDB im
  laufenden Betrieb zu kopieren, kann ein inkonsistentes Backup ergeben. Eine
  Lücke von etwa 30 s in der Nacht ist für einen Homeserver unkritisch, und die
  Alarme (`ContainerAusgefallen` erst nach 2 min) schlagen nicht an. Ein
  `trap` startet die Container in jedem Fall wieder.
- **Der Alertmanager läuft während des Backups weiter.** Er schreibt seine
  Dateien (`nflog`, `silences`) atomar, sie lassen sich also im laufenden
  Betrieb sichern. Ein Neustart würde dagegen die Alarme in seinem Speicher und
  noch nicht versendete Nachrichten verwerfen. Das ist beim ersten Live-Test
  passiert: Eine Fehlermeldung, die noch in `group_wait` hing, und eine
  Entwarnung kamen nie an. Läuft er weiter, verschickt er Entwarnungen auch für
  Alarme, die Prometheus nach seinem Neustart nicht mehr kennt.
- **Ein gemeinsamer Restore-Pfad**: `scripts/restore` wird vom wöchentlichen
  Test und vom Ernstfall genutzt. Ein grüner Test belegt also genau den Weg,
  der im Notfall läuft.
- **Erst vollständig zurückspielen, dann ersetzen**: Ein Restore landet immer
  zuerst in `/var/tmp`. Erst wenn restic fertig ist, werden die Volumes per
  `rsync --delete` ersetzt. Bricht restic ab, bleiben die Live-Daten unberührt.
- **Nur lokal** auf der USB-Platte, ohne Kopie außer Haus. Das gilt für das
  Monitoring, der Cloud-Speicher hat eine
  [Backup-Kopie](#backup-kopie-des-cloud-speichers) außer Haus. Bewusst in
  Kauf genommen: Bei Diebstahl, Brand oder Überspannung sind Pi und Backup
  gleichzeitig weg. Verloren wäre dann nur die Monitoring-Historie, alles
  andere kommt aus Git und Vault.
- **Aufbewahrung getrennt nach Tag** (`--group-by host,paths,tags`): Reguläre
  (`auto`) und `pre-restore`-Snapshots werden getrennt ausgedünnt. Beim ersten
  Restore-Probelauf hat der `pre-restore`-Snapshot als neuester des Tages den
  regulären Snapshot verdrängt, aus dem gerade zurückgespielt worden war.
- **Kein automatisches Zurückspielen**: Ein Restore überschreibt Daten und
  wird immer bewusst ausgelöst.

## Backup-Kopie des Cloud-Speichers

Die Originale des Cloud-Speichers liegen auf der Platte am Pi. Eine
Backup-Kopie liegt täglich außer Haus am [Backup-Ziel](backup-ziel.md), einem
rest-server im Modus append-only auf dem Windows-PC. Warum so:
[ADR 0003](adr/0003-backup-ziel-append-only-auf-windows-pc.md).

```text
stündlich :45 UTC  cloud-backup-kopie.timer
                   └─ scripts/backup-kopie
                      ├─ letzte Backup-Kopie jünger als 24 h? ──► Ende, nichts zu tun
                      ├─ PC erreichbar (Port 8000)? nein ───────► Ende ohne Fehler, nächste Stunde
                      ├─ Repository lesbar? cloud-speicher.service aktiv?
                      ├─ Wartungsmodus an
                      ├─ pg_dump ─► /mnt/data/cloud/dump/nextcloud.sql
                      ├─ Wartungsmodus aus     (ein trap beendet ihn in jedem Fall)
                      ├─ restic backup --limit-upload 1250 ──► rest:http://100.123.238.116:8000/cloud-speicher
                      │    Dump, nextcloud/ (Code, config.php, Apps), data/ ohne Vorschaubilder
                      └─ Metrik cloud_backup_kopie_*

So 13:00 (PC)      geplante Aufgabe Backup-Ziel-Ausduennen (windows/backup-ziel.ps1)
                   └─ restic forget --prune lokal auf dem PC
                      7 täglich, 4 wöchentlich, 24 monatlich, --group-by host,paths,tags
```

| Teil | Wo |
|---|---|
| Ablauf | [`scripts/backup-kopie`](../scripts/backup-kopie) |
| Was gesichert wird, Upload-Begrenzung | Profil [`scripts/backup-profiles/cloud`](../scripts/backup-profiles/cloud) |
| Repository, Passwort | Rolle `backup`, Profil `cloud` (`backup_target_ip`, `vault_restic_cloud_password`) |
| Timer | [`cloud-backup-kopie.timer`](../deploy/systemd/cloud-backup-kopie.timer) |
| Ausdünnen | geplante Aufgabe auf dem PC ([backup-ziel.md](backup-ziel.md#ausdünnen)) |
| Tests | [`tests/backup/run`](../tests/backup/run) (Ablauf mit Fakes für docker und restic) |

### Entscheidungen

- **Stündlich versuchen statt fester Uhrzeit:** Der PC ist oft aus. Das Skript
  prüft nur den Port des rest-servers, bevor es irgendetwas anfasst. restic
  selbst würde bei einem ausgeschalteten Ziel minutenlang wiederholen. Ist der
  PC aus, endet der Lauf ohne Fehler und ohne Metrik.
- **Unlesbare Einzeldateien sind kein Fehlschlag:** restic endet mit Exit 3,
  wenn es den Snapshot angelegt hat, aber einzelne Dateien nicht lesen
  konnte. Im laufenden Betrieb verschwinden Dateien (Teile eines Uploads,
  Caches). Das Skript zählt das als Backup-Kopie und schreibt eine Warnung
  ins Log.
- **Kein Alarm auf einen einzelnen Fehlschlag:** Geht der PC während des
  Uploads aus, scheitert der Lauf, und der nächste holt ihn eine Stunde später
  nach. Die schon hochgeladenen Daten nutzt restic dabei wieder. Erst wenn die
  letzte Backup-Kopie älter als 3 Tage ist, meldet sich **BackupKopieVeraltet**.
- **Wartungsmodus nur für den Dump:** Während `pg_dump` nimmt Nextcloud keine
  Änderungen an, Dump und Dateien passen also zusammen. Der Dump dauert
  Sekunden, der Upload Minuten bis Stunden und läuft im normalen Betrieb.
  Eine Datei, die nach dem Dump hochgeladen wird, landet dann zwar in der
  Backup-Kopie, aber nicht in der Datenbank. Das holt der Restore mit
  `files:scan` nach (#30). Ist der Wartungsmodus schon an (Update), lässt das
  Skript die Backup-Kopie aus und den Wartungsmodus an.
- **Dump statt Datenbankdateien:** Die Dateien von PostgreSQL im laufenden
  Betrieb zu kopieren, ergäbe eine inkonsistente Datenbank. Der Dump ist
  reines SQL, unkomprimiert: restic komprimiert selbst und erkennt so
  unveränderte Teile wieder. Er bleibt bis zum nächsten Lauf in
  `/mnt/data/cloud/dump` liegen (nur root).
- **Code mitsichern:** `nextcloud/` enthält neben `config.php` und den Apps
  auch den Code samt `version.php`. Nach einem Restore passen Code und
  Datenbank so zur selben Version, das Image aktualisiert dann wie bei einem
  normalen Update. Der Code ändert sich selten und kostet nach der ersten
  Backup-Kopie kaum Upload.
- **Ohne Vorschaubilder** (`data/appdata_*/preview`): Nextcloud erzeugt sie aus
  den Originalen neu. Die Zertifikate von Caddy holt Caddy neu.
- **Upload-Begrenzung** 1250 KiB/s (etwa 10 Mbit/s, `BACKUP_LIMIT_UPLOAD` im
  Profil): Die erste Backup-Kopie und große neue Dateien füllen sonst die
  Leitung des Pi. Bei 1250 KiB/s dauern 10 GB etwa 2,5 Stunden.
- **Ausdünnen auf dem PC:** Der Pi kann am Backup-Ziel nichts löschen. Die
  Aufbewahrung ist länger als beim Monitoring (24 statt 6 Monate), weil ein
  gelöschtes Foto oft erst spät auffällt. Wie beim Monitoring getrennt nach
  Tag (`--group-by host,paths,tags`), damit z. B. ein `pre-restore`-Snapshot
  den regulären nicht verdrängt.
- **Eigenes Repository und eigenes Passwort:** Das Passwort liegt auch auf dem
  PC (zum Ausdünnen). Wer es dort findet, kann nur die Backup-Kopie lesen,
  nicht das Monitoring-Backup.

### Betrieb

```bash
systemctl list-timers cloud-backup-kopie.timer
journalctl -u cloud-backup-kopie                      # auch "nichts zu tun" und "PC aus"
sudo systemctl start cloud-backup-kopie.service       # Versuch jetzt (nur wenn fällig)
cat /var/lib/homepage-backup/backup-kopie.prom        # letzter Erfolg, Dauer

# Backup-Kopie jetzt, auch wenn die letzte jünger als 24 h ist (z. B. vor
# einem Update). Läuft gerade der Timer, wartet es auf dessen Ende. Ist der PC
# aus, scheitert es (Exit ungleich 0).
sudo ~/homepage/scripts/backup-kopie --jetzt

# Snapshots am Backup-Ziel (PC muss an sein)
sudo sh -c 'set -a; . /etc/restic/cloud.env; restic snapshots'
```

Bleibt der Wartungsmodus doch einmal an (der Pi verliert mitten im Dump den
Strom), meldet das **CloudSpeicherNichtBereit**. Beenden:
`sudo docker exec -u www-data nextcloud php occ maintenance:mode --off`.

Wie lange die letzte Backup-Kopie zurückliegt, ob der letzte Versuch geklappt
hat und wie lange er dauerte, zeigt das Dashboard „Cloud-Speicher“.

## Platte

Die externe 500-GB-Platte ist mit ext4 auf einer einzigen Partition (GPT)
formatiert und unter `/mnt/data` eingehängt. Sie hat zwei Bereiche:

| Bereich | Inhalt | Rechte |
|---|---|---|
| `/mnt/data/cloud` | Daten des Cloud-Speichers ([cloud-speicher.md](cloud-speicher.md)), darin `dump/` für die [Backup-Kopie](#backup-kopie-des-cloud-speichers) | root, 0750 |
| `/mnt/data/restic-monitoring` | restic-Repository des Monitorings | root, 0700 |

Die Rolle `storage` ([`ansible/roles/storage`](../ansible/roles/storage))
hängt die Platte per UUID ein (`storage_uuid` in der Inventory) und legt die
Bereiche an. Sie formatiert nie selbst.

- **`nofail`**: Der Pi startet auch ohne Platte. Dann liegt unter `/mnt/data`
  nur das leere Verzeichnis auf der SD-Karte. `scripts/backup-lib` bricht in
  diesem Fall ab (`mountpoint`), und der Alarm `PlatteNichtEingehaengt` meldet sich.
- **Reservierte Blöcke bleiben** (5 %, ext4-Standard): Läuft die Platte durch
  Uploads voll, kann root (das Backup) trotzdem noch schreiben. Der Füllstand
  wird wie bei `df` ohne diese Blöcke gerechnet, 100 % heißt also: Nur root
  kann noch schreiben.
- Füllstand und eine lineare Prognose, wann die Platte voll ist, zeigt das
  Grafana-Dashboard „Cloud-Speicher“. Alarme ab 80 % und 90 %
  ([Monitoring](../monitoring/README.md#alarme)).

Bis November 2026 war die Platte NTFS (`/mnt/external_drive`). Umgezogen
wurde so, wie auch ein späterer Wechsel abläuft:

### Umzug auf eine andere Platte

```bash
# 1. Repository auf die SD-Karte kopieren und die Kopie prüfen
sudo rsync -a /mnt/data/restic-monitoring/ /var/tmp/restic-umzug/
sudo env RESTIC_REPOSITORY=/var/tmp/restic-umzug RESTIC_PASSWORD_FILE=/etc/restic/monitoring.password \
  restic check --read-data

# 2. Neue Platte anschließen, Gerät prüfen (lsblk), eine Partition, ext4
printf 'label: gpt\n,,L\n' | sudo sfdisk /dev/sdX
sudo mkfs.ext4 -L data /dev/sdX1
sudo blkid /dev/sdX1                    # UUID

# 3. UUID in ansible/inventory/group_vars/pi/vars.yml (storage_uuid) eintragen
cd ansible && ansible-playbook site.yml --tags storage,smart

# 4. Zurückkopieren, prüfen, Backup und Restore-Test auslösen
sudo rsync -a --chown=root:root /var/tmp/restic-umzug/ /mnt/data/restic-monitoring/
ansible-playbook site.yml --tags storage,backup   # Rechte und Pfad
sudo sh -c 'set -a; . /etc/restic/monitoring.env; restic check --read-data'
sudo systemctl start homepage-backup.service homepage-restore-test.service
ansible-playbook site.yml --check                 # changed=0
sudo rm -rf /var/tmp/restic-umzug                 # erst wenn alles grün ist
```

Die Prognose im Dashboard rechnet mit dem Trend der letzten 7 Tage. Nach
einem Umzug ist sie erst nach einigen Tagen aussagekräftig.

Bei einem Wechsel kommen später die Daten des Cloud-Speichers dazu (Bereich
`cloud`). Bei einem Neuformatieren derselben Platte muss vor dem Aushängen
alles gestoppt sein, was die Platte nutzt (`sudo fuser -vm /mnt/data`), z. B.
der Cloud-Speicher (`sudo systemctl stop cloud-speicher`).

### SMART

Die Platte (Seagate Momentus 5400.6, 2,5 Zoll) hängt an einer USB-SATA-Bridge
von JMicron (USB-ID `152d:1576`). Die Bridge reicht SMART über
SAT-Passthrough durch (`smartctl -d sat`, geprüft im November 2026):
Attribute, Fehler-Log und Selbsttest-Log sind lesbar, Selbsttests lassen
sich starten. Nur das Gesamturteil liefert die Bridge nicht direkt
(„SMART Status not supported: Incomplete response“). `smartctl` leitet
„PASSED“ dann aus den Attributen ab. Stand bei der Prüfung: 3074
Betriebsstunden, keine neu zugewiesenen (SMART 5) und keine schwebenden
Sektoren (SMART 197), kein Eintrag im Fehler-Log, noch kein Selbsttest.

Die Rolle `smart` ([`ansible/roles/smart`](../ansible/roles/smart))
installiert smartmontools und schaltet den Daemon `smartd` ab. Er würde per
Mail melden, die es hier nicht gibt. Werte und Alarme laufen stattdessen über
Prometheus:

- `smart-metrics.timer` startet alle 15 Minuten
  [`scripts/smart`](../scripts/smart) `metrics`. Das Skript liest die Werte
  und schreibt sie als `smart.prom` in das Textfile-Verzeichnis des
  node-exporters (`/run/pi-metrics`).
- `smart-selftest.timer` startet samstags um 03:00 UTC einen langen Selbsttest
  (ca. 2,5 Stunden). Er läuft in der Platte selbst; das Ergebnis steht danach
  im Selbsttest-Log. Ein abgebrochener Test zählt nicht als Selbsttest, ein
  laufender schon.
- Die Platte wird über die UUID ihres Dateisystems gefunden (`storage_uuid`),
  der Gerätetyp für `smartctl -d` ist `smart_device_type` (Standard `sat`).
  Beides steht in `/etc/default/homepage-smart`. Braucht eine neue Bridge
  einen anderen Typ, zeigt `sudo smartctl --scan` ihn meist an.
- Wie das Skript die smartctl-Ausgabe auswertet, prüfen
  [Tests mit echter Ausgabe vom Pi](../tests/smart/README.md).

Prometheus warnt ([Monitoring](../monitoring/README.md#alarme)):

- ab dem ersten neu zugewiesenen (SMART 5) oder schwebenden Sektor
  (SMART 197). Beim Stand oben ist das jede Verschlechterung.
- bei einem fehlgeschlagenen Selbsttest und wenn seit über 8 Tagen keiner
  bestanden, fehlgeschlagen oder gelaufen ist (abgebrochene zählen nicht).
- wenn die Werte nicht lesbar sind oder der Timer nichts mehr liefert.

Alle Alarme sind Warnungen: Ein Plattendefekt bleibt bestehen und würde als
Dauer-critical andere Warnungen des Pi unterdrücken. Die Werte zeigt das
Dashboard „Cloud-Speicher“.

Bei einem Alarm von Hand nachsehen:

```bash
. /etc/default/homepage-smart              # SMART_DISK_UUID, SMART_DEVICE_TYPE
dev=/dev/$(lsblk -no PKNAME "/dev/disk/by-uuid/$SMART_DISK_UUID")
sudo smartctl -d "$SMART_DEVICE_TYPE" -a "$dev"            # alle Werte
sudo smartctl -d "$SMART_DEVICE_TYPE" -l selftest "$dev"   # Selbsttest-Log
journalctl -u smart-metrics -u smart-selftest
```

Schwebende oder neu zugewiesene Sektoren und ein fehlgeschlagener Selbsttest
heißen: Die Platte fällt bald aus. Dann das Backup prüfen und den Umzug auf
eine neue Platte planen (siehe oben).

## Einrichtung

Die Rolle `backup` ([`ansible/roles/backup`](../ansible/roles/backup)) installiert
restic, legt je Profil Passwort und Einstellungen unter `/etc/restic/` ab (nur
root), legt die Repositorys einmalig an und aktiviert die Timer:

```bash
cd ansible
ansible-playbook site.yml --tags backup
```

### Profile

Jedes restic-Repository hat ein Profil. Das Monitoring-Backup ist das Profil
`monitoring`, die Backup-Kopie des Cloud-Speichers das Profil `cloud`. Ein
Profil besteht aus zwei Teilen, die über den Namen zusammengehören:

| Teil | Wo | Inhalt |
|---|---|---|
| Profil | [`scripts/backup-profiles/<name>`](../scripts/backup-profiles/monitoring) | Volumes, betroffene Container, Hostname der Snapshots, Metrikpräfixe |
| Zugangsdaten | `/etc/restic/<name>.env` und `<name>.password` (Rolle `backup`, `backup_profiles`) | Repository, Passwortdatei, Cache, Mountpunkt der Platte |

Ein Repository am Backup-Ziel (`rest:http://…`) legt die Rolle nur an, wenn
der PC erreichbar ist. Sonst meldet sie das und macht weiter, angelegt wird es
beim nächsten Lauf mit eingeschaltetem PC. Bis dahin scheitert die
Backup-Kopie an `restic cat config`.

Die Skripte binden [`scripts/backup-lib`](../scripts/backup-lib) ein und laden
ihr Profil mit `load_profile <name>`. Zugangsdaten aus der Umgebung werden dabei
verworfen, ein Skript arbeitet also nie versehentlich mit dem Repository eines
anderen Profils. Die Sperre gegen gleichzeitige Läufe gilt je Profil, ein
langer Lauf des einen hält die anderen nicht auf.
[`tests/backup/run`](../tests/backup/run) prüft Profil, Zugangsdaten und
Metriken (CI-Job „Konfiguration prüfen“).

Die restic-Passwörter stehen im Vault (`vault_restic_password`,
`vault_restic_cloud_password`), das zweite auch auf dem PC. Geht das
Vault-Passwort verloren, sind auch die Backups nicht mehr lesbar. Vault- und
beide Repository-Passwörter gehören deshalb in den Passwortmanager.

## Betrieb

```bash
systemctl list-timers 'homepage-*'                  # nächste Läufe
sudo systemctl start homepage-backup.service        # Backup jetzt
sudo systemctl start homepage-restore-test.service  # Restore-Test jetzt
journalctl -u homepage-backup -u homepage-restore-test

# restic direkt (Einstellungen aus /etc/restic/monitoring.env)
sudo sh -c 'set -a; . /etc/restic/monitoring.env; restic snapshots'
```

Die Metriken landen über den Textfile-Collector im node_exporter. Dauerhaft
liegen sie in `/var/lib/homepage-backup/`; nach einem Neustart kopiert
`tmpfiles.d` sie in das RAM-Verzeichnis `/run/pi-metrics/` zurück, damit der
letzte Erfolg nicht verloren geht.

| Alarm | Bedingung |
|---|---|
| BackupFehlgeschlagen | Letzter Backup-Lauf fehlgeschlagen |
| BackupVeraltet | Seit über 26 h kein erfolgreiches Backup (oder noch nie) |
| RestoreTestFehlgeschlagen | Letzter Restore-Test fehlgeschlagen |
| RestoreTestVeraltet | Seit über 8 Tagen kein erfolgreicher Restore-Test (oder noch nie) |
| BackupKopieVeraltet | Seit über 3 Tagen keine Backup-Kopie am Backup-Ziel (oder noch nie, 1 h) |
| PlatteNichtEingehaengt | Unter `/mnt/data` ist keine Platte eingehängt (5 min) |
| PlatteFuellstandHoch / -Kritisch | Platte über 80 % (10 min) / 90 % (5 min) belegt |

## Wiederherstellen

Nach einem Neuaufbau ([ansible.md](ansible.md#neuen-pi-aufsetzen)) oder wenn
Monitoring-Daten kaputt sind:

```bash
cd ansible
ansible-playbook restore.yml                        # neuester Snapshot
ansible-playbook restore.yml -e snapshot=1a2b3c4d   # bestimmter Snapshot
ansible-playbook restore.yml -e force=true          # Volumes haben schon Daten
```

`latest` ist der neueste reguläre Snapshot (Tag `auto`). Enthalten die Volumes
schon Daten, bricht das Playbook ohne `force=true` ab. Nach einem Neuaufbau ist
das immer der Fall, weil Grafana beim ersten Start eine leere DB anlegt; dann
ist `force=true` richtig. Mit `force=true` wird der aktuelle Stand vorher noch
gesichert (Tag `pre-restore`), der Restore lässt sich also rückgängig machen:

```bash
sudo sh -c 'set -a; . /etc/restic/monitoring.env; restic snapshots --tag pre-restore'
ansible-playbook restore.yml -e snapshot=<id> -e force=true
```

Ohne Controller geht es auch direkt auf dem Pi, mit demselben Skript:

```bash
sudo ~/homepage/scripts/restore latest --live --force
```
