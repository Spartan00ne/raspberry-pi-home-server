# Cloud-Speicher

Ein schlankes Nextcloud auf dem Pi, erreichbar unter
`https://cloud.koffler-online.de`, aber nur aus dem Tailnet. Mobilgeräte
laden ihre Dateien hoch, der Pi hält die Originale auf der externen Platte.
Spec: #20. Entscheidungen: [ADR 0002](adr/0002-nextcloud-als-cloud-speicher.md)
(Nextcloud), [ADR 0004](adr/0004-eigene-subdomain-und-caddy.md) (Subdomain,
Caddy), [ADR 0001](adr/0001-tailscale-statt-cloudflare-tunnel.md) (Tailscale).

## Architektur

```text
 Laptop / Handy (im Tailnet)
    │  DNS: cloud.koffler-online.de ──► 100.78.28.46 (Cloudflare, nur DNS, kein Proxy)
    │  WireGuard über Tailscale
    ▼
 Pi: tailscale0 100.78.28.46:443
    │
 caddy ──────────── TLS (Let's Encrypt per DNS-Challenge über die Cloudflare-API)
    │  Netz frontend 172.30.1.0/24
 nextcloud (Apache) ──── Code, config.php, Apps ─► /mnt/data/cloud/nextcloud
    │                └── Dateien der Benutzer ───► /mnt/data/cloud/data
    │  Netz backend (ohne Internet)
 nextcloud-db (PostgreSQL) ──────────────────────► /mnt/data/cloud/postgres
 nextcloud-redis (Cache, Sperren, nichts auf der Platte)
```

| Teil | Wo |
|---|---|
| Compose-Stack | [`cloud/docker-compose.yml`](../cloud/docker-compose.yml) |
| Caddy-Konfiguration | [`cloud/caddy/Caddyfile`](../cloud/caddy/Caddyfile) |
| Caddy-Image mit DNS-Plugin | [`cloud/caddy-image/Dockerfile`](../cloud/caddy-image/Dockerfile), gebaut in der CI |
| Starten, Anhalten, Befehle | [`scripts/cloud-stack`](../scripts/cloud-stack), [`cloud-speicher.service`](../deploy/systemd/cloud-speicher.service) |
| Verzeichnisse, Secrets, Benutzer | Ansible-Rolle [`cloud`](../ansible/roles/cloud/) |
| Prüfung von außen und Alarme | Job `cloud` in [`prometheus.yml`](../monitoring/prometheus/prometheus.yml), Gruppe `cloud` in [`alerts.yml`](../monitoring/prometheus/rules/alerts.yml) |

### Nur im Tailnet

- **Der öffentliche DNS-Eintrag zeigt auf die Tailscale-IP.** Aus dem
  Internet führt `100.78.28.46` nirgendwohin. Der Eintrag läuft nicht über
  den Cloudflare-Proxy, sonst zeigte er auf Cloudflare und nicht auf den Pi.
- **Caddy bindet Port 443 nur an die Tailscale-IP**, nie an alle Interfaces.
  Docker umgeht ufw, eine Bindung an `0.0.0.0` wäre im LAN offen. Die IP steht
  in `cloud_bind_ip` (Inventory). Ansible schreibt sie nach `cloud/.env` und
  prüft bei jedem Lauf, ob sie noch die Tailscale-IP ist.
- **Wer im Tailnet was erreicht**, regelt die ACL-Policy
  ([tailscale.md](tailscale.md#zugriffsregeln)). Geteilte Benutzer erreichen
  nur Port 443.
- **Getrennt von der Homepage:** eigener Proxy, eigenes Compose-Projekt,
  eigene Netze. Ein Fehler in der nginx-Konfiguration oder im Tunnel macht
  Nextcloud nicht öffentlich.

### Zertifikat

Caddy holt das Zertifikat bei Let's Encrypt per DNS-Challenge: Er legt einen
TXT-Eintrag `_acme-challenge.cloud` über die Cloudflare-API an. Eine
HTTP-Challenge ginge nicht, weil Let's Encrypt den Pi nicht erreicht. Das
offizielle Caddy-Image hat das Plugin nicht, deshalb baut die CI ein eigenes.

- Das Token ist ein Cloudflare-API-Token mit `Zone:Zone:Read` und
  `Zone:DNS:Edit`, beschränkt auf die Zone `koffler-online.de` (das Plugin
  braucht beide). Es liegt im Vault (`vault_cloudflare_api_token`) und kommt
  als Docker-Secret in den Container. Erst dort wird es zur
  Umgebungsvariablen für den Caddyfile, damit es nicht in `docker inspect` steht.
- Caddy verlängert 30 Tage vor Ablauf. Zertifikate und ACME-Konto liegen auf
  der Platte (`/mnt/data/cloud/caddy`) und überleben jeden Neustart.
- Den HSTS-Header setzt Caddy (`Strict-Transport-Security`, 180 Tage).
  Nextcloud prüft ihn in der Admin-Übersicht, indem es sich selbst unter
  seinem Namen aufruft. Die Tailscale-IP erreicht der Container nicht, deshalb
  führt `extra_hosts` den Namen dort direkt zu Caddy (feste IP
  `172.30.1.254`). `localhost` steht nicht in `trusted_domains`, sonst
  prüfte Nextcloud an Caddy vorbei und meldete fälschlich fehlendes HSTS.
- `/.well-known/caldav` und `/carddav` leitet Caddy selbst auf
  `/remote.php/dav/` um. Apache hinter dem Proxy kennt kein HTTPS und
  leitete auf `http://` um, dort lauscht nichts.
- Der Name steht in den öffentlichen Certificate-Transparency-Logs. Das ist
  in Ordnung, erreichbar ist er trotzdem nur im Tailnet.

### Nur mit Platte

Ohne eingehängte Platte liegt unter `/mnt/data` das leere Verzeichnis auf
der SD-Karte. PostgreSQL würde dort eine neue Datenbank anlegen und Nextcloud
eine neue Installation beginnen. Dreifach verhindert:

1. `cloud-speicher.service` hat `RequiresMountsFor=/mnt/data`. Fehlt die
   Platte beim Booten, startet die Unit nicht. Wird sie ausgehängt, hält
   systemd den Stack an.
2. `scripts/cloud-stack up` bricht ohne Mount ab.
3. Alle Bind-Mounts haben `create_host_path: false`. Startet Docker die
   Container nach einem Stromausfall selbst, bevor die Platte da ist, fehlen
   die Verzeichnisse, und die Container starten gar nicht. Zusätzlich prüft
   Nextcloud selbst die Datei `.ncdata` im Datenverzeichnis.

### Start nach der Tailscale-IP

Docker kann den Port nur an eine IP binden, die es gibt. Beim Booten
startet Docker vor Tailscale, ein Container mit `restart: unless-stopped`
würde mit „cannot assign requested address“ aufgeben. Deshalb startet den
Stack die Unit (nach `docker.service` und `tailscaled.service`), und
`scripts/cloud-stack up` wartet bis zu 2 Minuten auf die IP.

Nach einem Stromausfall (ohne geordnetes Herunterfahren) versucht Docker
die Container beim Booten selbst zu starten. Caddy scheitert dann mit „cannot
assign requested address“ im Log, bis die Unit ihn startet. Das ist erwartet.

Beim Herunterfahren hält die Unit die Container an. Docker startet sie dann
beim Booten nicht selbst, das macht wieder die Unit.

### Caddy-Image

Die CI baut das Image auf einem ARM64-Runner (Job „Caddy-Image bauen“) und
pusht es auf `main` nach GHCR. Der Tag ist der Tree-Hash von
`cloud/caddy-image` (`tree-<hash>`). Solange sich das Verzeichnis nicht
ändert, bleibt der Tag gleich, und ein Deploy startet Caddy nicht neu.
`scripts/cloud-stack` rechnet den Tag aus dem Checkout aus. Ein Smoke-Test
prüft, ob das Plugin drin ist und der Caddyfile gültig ist.

### Ausrollen

Den Stack bringt der Deploy-Timer ([ci-cd.md](ci-cd.md)): Ändert sich etwas
unter `cloud/`, ruft `scripts/deploy` `systemctl reload cloud-speicher`
(`docker compose up -d`, startet nur geänderte Container neu). Ändert sich
der Caddyfile, lädt Caddy ihn ohne Neustart neu. Läuft die Unit nicht (keine
Platte), lässt der Deploy den Stack aus und schreibt eine Warnung ins Log.

Secrets, `cloud/.env`, die Unit, die Verzeichnisse auf der Platte und die
Benutzer richtet Ansible ein (`--tags cloud`). Ändert sich ein Secret,
startet die Rolle den Stack neu.

### Monitoring

- Der blackbox-exporter ruft `https://cloud.koffler-online.de/status.php`
  auf, über DNS, Tailscale und Caddy, wie ein Mobilgerät. Bereit heißt:
  gültiges Zertifikat, Status 200, `installed: true` und `maintenance: false`
  (Modul `nextcloud_status` in [`blackbox.yml`](../monitoring/blackbox/blackbox.yml)).
- Alarme: **CloudSpeicherNichtBereit** (10 Minuten nicht bereit, critical) und
  **CloudZertifikatLaeuftAb** (unter 14 Tagen, warning). Die vier Container
  stehen in **ContainerAusgefallen**
  ([Monitoring](../monitoring/README.md#alarme)).

## Schlank betrieben

Nextcloud läuft nur mit dem, was der Cloud-Speicher braucht (Ticket #27).
Apps und Einstellungen stehen in der Rolle `cloud`
([`vars/main.yml`](../ansible/roles/cloud/vars/main.yml): `cloud_apps_enabled`,
`cloud_apps_disabled`, `cloud_settings`). Jeder Lauf vergleicht sie mit
`occ app:list` und `occ config:list` und führt nur die nötigen occ-Befehle
aus ([Filter](../ansible/roles/cloud/filter_plugins/nextcloud.py), Tests in
[`tests/nextcloud`](../tests/nextcloud/README.md)). Eine Änderung von Hand in
der Oberfläche setzt der nächste Lauf zurück, sofern sie dort steht.

| Thema | Umsetzung |
|---|---|
| Apps | An: Dateien, Fotos, Versionen, Papierkorb, Preview Generator. Aus: Dashboard, Talk, Office (`office`, `richdocuments`), Kalender, Kontakte, Aktivität, Empfehlungen, AppAPI, Wetter, Begrüßungsdialog |
| Caches | APCu (`memcache.local`), Redis für verteilten Cache und Sperren |
| Hintergrundjobs | System-Cron: [`nextcloud-cron.timer`](../deploy/systemd/nextcloud-cron.timer) alle 5 Minuten, schwere Jobs 22:00–02:00 UTC (`maintenance_window_start`), während des Backups setzt der Cron aus |
| Vorschaubilder | [`nextcloud-previews.timer`](../deploy/systemd/nextcloud-previews.timer) um 22:00 UTC (`preview:pre-generate`, höchstens 4 Stunden, endet vor dem Backup um 02:15 UTC), höchstens 2048 Pixel, JPEG-Qualität 60. Der eigene Hintergrundjob der App ist aus (`job_disabled`), sonst liefe er tagsüber mit dem Cron. Beim Ansehen erzeugt Nextcloud fehlende Bilder weiterhin sofort |
| Papierkorb | `trashbin_retention_obligation` `30, 30`: mindestens und höchstens 30 Tage |
| PostgreSQL | `shared_buffers` 64 MB, `maintenance_work_mem` 32 MB ([`docker-compose.yml`](../cloud/docker-compose.yml)) |
| Große Uploads | Caddy begrenzt weder Größe noch Dauer einer Anfrage. PHP nimmt bis 16 GB an einem Stück (`PHP_UPLOAD_LIMIT`), Apache begrenzt nicht (`APACHE_BODY_LIMIT`). Web und Clients laden ohnehin in Stücken |

Beide Timer überspringen ihren Lauf ohne Fehler, wenn `cloud-speicher.service`
nicht läuft (keine Platte).

Der Preview Generator erzeugt nachts nur Bilder für Dateien, die seit seiner
Installation dazugekommen sind. Für ältere einmalig (dauert auf dem Pi lange):

```bash
sudo docker exec -u www-data nextcloud nice -n 19 php occ preview:generate-all
```

Den RAM des Stacks zeigt das Dashboard Cloud-Speicher (cAdvisor, alle
Container des Compose-Projekts `cloud`). Im Leerlauf sind etwa 300–500 MB
erwartet.

## Backup-Kopie

Täglich liegt eine Backup-Kopie am Backup-Ziel außer Haus: Datenbank-Dump
(im Wartungsmodus, Sekunden), `nextcloud/` und die Dateien der Benutzer ohne
Vorschaubilder. Ablauf, Alarm und Betrieb:
[backup.md](backup.md#backup-kopie-des-cloud-speichers).

## Benutzer

| Zugang | Zweck | Angelegt von |
|---|---|---|
| `admin` | nur Verwaltung | Erstinstallation (`NEXTCLOUD_ADMIN_USER`) |
| `simeon` | Alltag, eigene Dateien | Ansible (`cloud_users` in der Inventory) |

Die Passwörter liegen im Vault (`vault_nextcloud_admin_password`,
`vault_nextcloud_user_password`), ebenso das der Datenbank
(`vault_nextcloud_db_password`). Ansehen:
`ansible-vault view inventory/group_vars/pi/vault.yml`.

Ansible legt einen Benutzer nur an, wenn es ihn noch nicht gibt. Ein neues
Passwort im Vault ändert ein vorhandenes Passwort **nicht**, auch nicht das
des Admins. Ändern von Hand, dann im Vault nachziehen:

```bash
sudo docker exec -it -u www-data nextcloud php occ user:resetpassword simeon
```

Das gilt auch für das Datenbank-Passwort: PostgreSQL liest
`vault_nextcloud_db_password` nur beim Anlegen der Datenbank, Nextcloud nur
bei der Erstinstallation. Ein neuer Wert im Vault sperrt Nextcloud nach dem
Neustart aus. Ändern nur zusammen in PostgreSQL (`ALTER USER`) und in
`config.php` (`dbpassword`).

Weitere Benutzer: Eintrag in `cloud_users` und Passwort im Vault, dann
`ansible-playbook site.yml --tags cloud`. Zugang per Tailscale Node Sharing
([tailscale.md](tailscale.md#zugriffsregeln)).

## Einrichten

Einmalig, vor dem ersten Ansible-Lauf mit der Rolle `cloud`:

1. **Cloudflare-Token:** *My Profile → API Tokens → Create Token → Custom
   token*. Berechtigungen `Zone / Zone / Read` und `Zone / DNS / Edit`,
   Zone Resources: *Include → Specific zone → koffler-online.de*. Optional
   ein Ablaufdatum, dann rechtzeitig erneuern.
2. Token in den Vault: `ansible-vault edit inventory/group_vars/pi/vault.yml`,
   Schlüssel `vault_cloudflare_api_token`.
3. **DNS-Eintrag** bei Cloudflare: Typ `A`, Name `cloud`, Inhalt
   `100.78.28.46` (= `cloud_bind_ip`, `tailscale ip -4` auf dem Pi),
   Proxy-Status **DNS only** (graue Wolke).
4. Prüfen, ob der Router die Antwort durchlässt:
   `ssh raspberrypi getent hosts cloud.koffler-online.de` muss die
   Tailscale-IP zeigen. Ein DNS-Rebind-Schutz (Fritzbox) verwirft Antworten
   mit privaten Adressen. Dann unter *Heimnetz → Netzwerk →
   Netzwerkeinstellungen → DNS-Rebind-Schutz* `cloud.koffler-online.de`
   als Ausnahme eintragen. Sonst erreicht der blackbox-exporter Nextcloud nicht.
5. PR mergen und warten, bis der Deploy durch ist.
6. Das Caddy-Image muss öffentlich sein, sonst kann der Pi es nicht ziehen:
   `docker pull ghcr.io/spartan00ne/raspberry-pi-home-server/caddy:<tag>`
   ohne Login. Sonst unter *Packages → caddy → Package settings* auf
   **Public** stellen. Der Tag ist `tree-` plus die Ausgabe von
   `git rev-parse HEAD:cloud/caddy-image`.
7. `ansible-playbook site.yml --tags cloud`. Der erste Start lädt die Images
   und installiert Nextcloud, das dauert einige Minuten.
8. `ansible-playbook site.yml --check` mit `changed=0`.

Bei einem neuen Pi (neue Tailscale-IP): `cloud_bind_ip` und den DNS-Eintrag
anpassen. Die Rolle bricht ab, solange beide nicht passen.

## Betrieb

```bash
systemctl status cloud-speicher                              # läuft der Stack?
sudo ~/homepage/scripts/cloud-stack compose ps               # Container
sudo ~/homepage/scripts/cloud-stack compose logs -f caddy    # Zertifikat, Zugriffe
sudo docker exec -u www-data nextcloud php occ status        # installiert, Wartungsmodus?
sudo systemctl restart cloud-speicher                        # alles neu starten
sudo ss -tlnp | grep ':443 '                                 # nur 100.78.28.46:443
systemctl list-timers 'nextcloud-*'                          # Cron und Vorschaubilder
sudo docker exec -u www-data nextcloud php occ setupchecks   # Warnungen der Admin-Übersicht
```

Den Stack nie direkt mit `docker compose` in `cloud/` steuern: Ohne
`scripts/cloud-stack` fehlt der Tag des Caddy-Images, und Compose bricht ab.

## Prüfen

- Vom Laptop im Tailnet: `https://cloud.koffler-online.de` öffnet ohne
  Zertifikatswarnung, Anmeldung als `simeon` klappt.
- Ohne Tailscale (Handy im Mobilfunk, VPN aus): Die Adresse lädt nicht.
- `sudo ss -tlnp | grep ':443 '` zeigt nur `100.78.28.46:443`.
- Ohne Platte startet der Stack nicht: `systemctl show -p RequiresMountsFor cloud-speicher`.
- `https://koffler-online.de` funktioniert unverändert über den Tunnel.

## Rückgängig machen

```bash
sudo systemctl disable --now cloud-speicher
sudo rm /etc/systemd/system/cloud-speicher.service && sudo systemctl daemon-reload
```

Die Daten unter `/mnt/data/cloud` bleiben liegen. Danach die Rolle aus
`site.yml` nehmen, den DNS-Eintrag löschen und das Cloudflare-Token
widerrufen.
