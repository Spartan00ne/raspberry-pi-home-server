# Tests für den Nextcloud-Filter der Rolle `cloud`

`run` testet [`filter_plugins/nextcloud.py`](../../ansible/roles/cloud/filter_plugins/nextcloud.py):
Aus der Ausgabe von `occ app:list` und `occ config:list` und dem Sollzustand
der Rolle entstehen die nötigen occ-Befehle. Die CI startet `run` im Job
„Konfiguration prüfen“ ([ci-cd.md](../../docs/ci-cd.md)).

```bash
tests/nextcloud/run
```

## Herkunft der Testdaten

| Datei | Befehl | Herkunft |
|---|---|---|
| `app-list.json` | `occ app:list --output=json` | abgeleitet |
| `config-list.json` | `occ config:list --output=json` | abgeleitet |

Abgeleitet heißt: nicht am Pi mitgeschnitten, sondern nach dem Format von
occ geschrieben (der Pi war beim Schreiben nicht erreichbar). Annahmen darin:

- `app:list` liefert `enabled` und `disabled` als Objekte App → Version. Nicht
  installierte Apps stehen in keinem der beiden.
- `config:list` liefert `system` mit Werten in ihrem Typ (Zahl als Zahl) und
  `apps` mit einem Objekt je App. Werte der Apps kommen als Text.
- Ohne `--private` stehen Passwörter als `***REMOVED SENSITIVE VALUE***` darin.

Durch echte Ausgabe ersetzen, sobald möglich (Passwörter und Salts dabei
nicht übernehmen):

```bash
ssh raspberrypi sudo docker exec -u www-data nextcloud php occ app:list --output=json
ssh raspberrypi sudo docker exec -u www-data nextcloud php occ config:list --output=json
```
