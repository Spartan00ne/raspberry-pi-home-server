# Backup und Restore

Der Pi lässt sich jederzeit aus zwei Quellen vollständig wiederherstellen:

| Was | Woher | Werkzeug |
|---|---|---|
| Betriebssystem-Konfiguration, Härtung, Docker | Git (`ansible/`) | `ansible-playbook site.yml` |
| Code, Compose-Dateien, Dashboards, Alarmregeln | Git | Deploy-Timer ([ci-cd.md](ci-cd.md)) |
| Secrets (Tunnel-Token, Telegram, Grafana-Passwort, restic-Passwort) | Ansible Vault | `site.yml` |
| **Zustand**: Grafana-DB, Prometheus-Historie, Alertmanager-Silences | **restic-Backup** | `restore.yml` |

Gesichert wird deshalb nur der Zustand, also die drei Docker-Volumes des
Monitorings. Code und Secrets gehören nicht ins Backup: Sie liegen schon
versioniert bzw. verschlüsselt im Repo und würden im Backup nur ein weiteres
Leck öffnen.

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
  Monitoring, der Cloud-Speicher bekommt ein eigenes
  [Backup-Ziel](backup-ziel.md) außer Haus. Bewusst in Kauf genommen: Bei
  Diebstahl, Brand oder Überspannung sind Pi und Backup gleichzeitig weg.
  Verloren wäre dann nur die Monitoring-Historie, alles andere kommt aus Git
  und Vault.
- **Aufbewahrung getrennt nach Tag** (`--group-by host,paths,tags`): Reguläre
  (`auto`) und `pre-restore`-Snapshots werden getrennt ausgedünnt. Beim ersten
  Restore-Probelauf hat der `pre-restore`-Snapshot als neuester des Tages den
  regulären Snapshot verdrängt, aus dem gerade zurückgespielt worden war.
- **Kein automatisches Zurückspielen**: Ein Restore überschreibt Daten und
  wird immer bewusst ausgelöst.

## Platte

Die externe 500-GB-Platte ist mit ext4 auf einer einzigen Partition (GPT)
formatiert und unter `/mnt/data` eingehängt. Sie hat zwei Bereiche:

| Bereich | Inhalt | Rechte |
|---|---|---|
| `/mnt/data/cloud` | Daten des Cloud-Speichers ([cloud-speicher.md](cloud-speicher.md)) | root, 0750 |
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
`monitoring`, der Cloud-Speicher bekommt ein eigenes. Ein Profil besteht aus
zwei Teilen, die über den Namen zusammengehören:

| Teil | Wo | Inhalt |
|---|---|---|
| Profil | [`scripts/backup-profiles/<name>`](../scripts/backup-profiles/monitoring) | Volumes, betroffene Container, Hostname der Snapshots, Metrikpräfixe |
| Zugangsdaten | `/etc/restic/<name>.env` und `<name>.password` (Rolle `backup`, `backup_profiles`) | Repository, Passwortdatei, Cache, Mountpunkt der Platte |

Die Skripte binden [`scripts/backup-lib`](../scripts/backup-lib) ein und laden
ihr Profil mit `load_profile <name>`. Zugangsdaten aus der Umgebung werden dabei
verworfen, ein Skript arbeitet also nie versehentlich mit dem Repository eines
anderen Profils. Die Sperre gegen gleichzeitige Läufe gilt je Profil, ein
langer Lauf des einen hält die anderen nicht auf.
[`tests/backup/run`](../tests/backup/run) prüft Profil, Zugangsdaten und
Metriken (CI-Job „Konfiguration prüfen“).

Das restic-Passwort steht nur im Vault. Geht das Vault-Passwort verloren,
sind auch die Backups nicht mehr lesbar. Es gehört deshalb in den
Passwortmanager.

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
