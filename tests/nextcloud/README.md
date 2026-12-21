# Tests für den Nextcloud-Filter der Rolle `cloud`

`run` testet [`filter_plugins/nextcloud.py`](../../ansible/roles/cloud/filter_plugins/nextcloud.py):
Aus der Ausgabe von `occ app:list` und `occ config:list` und dem Sollzustand
der Rolle entstehen die nötigen occ-Befehle. Die CI startet `run` im Job
„Konfiguration prüfen“ ([ci-cd.md](../../docs/ci-cd.md)).

```bash
tests/nextcloud/run
```

## Herkunft der Testdaten

Echte Ausgabe am Pi (Nextcloud 35.0.4, 21.12.2026, vor dem ersten Lauf der
Rolle mit Ticket #27):

| Datei | Befehl |
|---|---|
| `app-list.json` | `occ app:list --output=json` |
| `config-list.json` | `occ config:list --output=json` |

Ohne `--private` stehen Passwörter und Salts als
`***REMOVED SENSITIVE VALUE***` darin. Ersetzt ist zusätzlich der öffentliche
Schlüssel `notifications.webpush_vapid_pubkey`.

Was die Tests daraus nutzen:

- Nicht installierte Apps (z. B. `spreed`) stehen weder unter `enabled` noch
  unter `disabled`.
- Werte der Apps kommen teils als Zahl (`core.lastupdatedat`), teils als Text.
- Nicht gesetzte Werte fehlen ganz, etwa `core.backgroundjobs_mode` (Standard
  ajax) und `maintenance_window_start`.

Neu mitschneiden:

```bash
ssh raspberrypi sudo docker exec -u www-data nextcloud php occ app:list --output=json
ssh raspberrypi sudo docker exec -u www-data nextcloud php occ config:list --output=json
```
