# CI/CD

Jede Änderung am Repo wird automatisch geprüft. Ist sie auf `main` und die
Prüfung grün, holt sich der Raspberry Pi den neuen Stand selbst und rollt ihn
aus. Schlägt das Ausrollen fehl, setzt er sich auf den vorherigen Stand zurück
und meldet das per Telegram.

```text
 git push ──► GitHub Actions (CI)                       Raspberry Pi
              ├─ Lint: ShellCheck, Ruff, Hadolint,        homepage-deploy.timer (alle 2 min)
              │  PSScriptAnalyzer                           │
              ├─ Konfiguration: Compose, promtool,          │
              │  Alarm-Unit-Tests, amtool, blackbox,        ├─ git fetch: neuer Commit auf main?
              │  nginx -t                                   ├─ CI für diesen Commit grün? (GitHub-API)
              └─ Image bauen (ARM64), Smoke-Test,           ├─ Image sha-<commit> aus GHCR ziehen
                 nach GHCR pushen ─────────────────────────►├─ Code umstellen, Container/Configs neu laden
                                                            ├─ Health-Check
                                                            └─ Fehler? Rollback + Alarm
```

## Warum pull-basiert?

Der Pi nimmt bewusst keine eingehenden Verbindungen an: Die Website läuft über
den Cloudflare Tunnel, SSH ist nur im Heimnetz offen. GitHub kann den Pi also
nicht erreichen, und das soll so bleiben.

| Variante | Bewertung |
|---|---|
| GitHub Actions per SSH auf den Pi | Bräuchte einen offenen SSH-Port ins Internet und einen SSH-Schlüssel in GitHub. Abgelehnt. |
| Self-hosted Runner auf dem Pi | Keine offenen Ports, aber das Repo ist öffentlich: Ein Pull Request aus einem Fork könnte eigenen Code auf dem Pi ausführen. GitHub rät davon ab. Abgelehnt. |
| **Pull-basiert (GitOps)** | Der Pi fragt selbst nach, führt nur Code von `main` aus und nur, wenn die CI ihn geprüft hat. GitHub braucht keinerlei Zugang zum Pi. **Gewählt.** |

Das ist dasselbe Prinzip wie bei Argo CD oder Flux in Kubernetes, nur mit einem
Shell-Skript und einem systemd-Timer.

## CI: [`.github/workflows/ci.yml`](../.github/workflows/ci.yml)

Läuft bei jedem Push, jedem Pull Request, manuell und einmal pro Woche
(montags früh).

| Job | Prüft |
|---|---|
| **Lint** | Workflows samt `run:`-Blöcken (actionlint), Shell-Skripte und ihre Tests (ShellCheck), Python-API (Ruff, Regeln in [`api/ruff.toml`](../api/ruff.toml)), Dockerfiles (Hadolint), PowerShell-Skript des [Backup-Ziels](backup-ziel.md) (PSScriptAnalyzer, alle Regeln), Grafana-Dashboards (gültiges JSON), Zeilenlänge der Doku (markdownlint, Regeln in [`.markdownlint-cli2.jsonc`](../.markdownlint-cli2.jsonc)) |
| **Konfiguration prüfen** | alle drei Compose-Dateien, Prometheus-Konfiguration und Regeln (`promtool check`), [Unit-Tests der Alarme](../monitoring/prometheus/tests/alerts_test.yml) (`promtool test rules`), Alertmanager (`amtool`), Blackbox-Exporter, nginx (`nginx -t`), [Tests von `scripts/smart`](../tests/smart/README.md) und [`scripts/backup-lib`](../tests/backup/run) samt Format der Metriken (`promtool check metrics`), [Tests von `scripts/update-status`](../tests/status/run), [gleiche Container- und Secret-Namen](../tests/namen.py) in Compose, Alarm und Ansible, vollständige Liste der Dateien mit `/mnt/data` |
| **Image bauen (arm64)** | baut die Dashboard-API auf einem nativen ARM64-Runner, startet sie über `docker-compose.yml`, fragt `/api/health` und `/api/status` ab und prüft die [Einschränkungen des Containers](server-setup.md#öffentliche-dashboard-api). Nur auf `main`: Push nach GHCR als `sha-<commit>` und `main`. |
| **Caddy-Image bauen (arm64)** | baut Caddy mit DNS-Plugin für den [Cloud-Speicher](cloud-speicher.md#caddy-image), prüft das Plugin und den Caddyfile. Nur auf `main`: Push nach GHCR als `tree-<hash>` (Tree-Hash von `cloud/caddy-image`). |
| **Ansible (Lint + Testlauf)** | Lint und ein Testlauf des Playbooks in einem Container, siehe [ansible.md](ansible.md#tests). Läuft nur, wenn sich `ansible/`, `deploy/systemd/` oder `ci.yml` ändert, außerdem beim wöchentlichen und beim manuellen Lauf. |

Lokal startet [`tests/run-all`](../tests/run-all) alle Prüfungen, die ohne
Docker gehen.

Die Prüfwerkzeuge laufen in genau den Image-Versionen, die in den
Compose-Dateien stehen. Ein Versionssprung in Compose wird also automatisch mit
der neuen Version getestet.

Ein zweiter Workflow, [`tailscale-acl.yml`](../.github/workflows/tailscale-acl.yml),
prüft die Zugriffsregeln des Tailnets bei PRs und spielt sie auf `main` ein
([`tailscale.md`](tailscale.md#gitops)). Er läuft nur, wenn sich die Policy
oder der Workflow ändert. Deshalb ist er kein Pflicht-Check für `main`, und
`scripts/deploy` wartet nicht auf ihn.

[Dependabot](../.github/dependabot.yml) prüft wöchentlich GitHub Actions, das
Python-Basisimage, die Python-Pakete und die Images in den Compose-Dateien
von Homepage und Monitoring (den Cloud-Stack übernimmt #28)
und öffnet dafür Pull Requests. Deshalb sind alle Versionen fest gepinnt
(kein `latest`): Jedes Update ist ein sichtbarer, geprüfter Commit und lässt
sich per `git revert` zurücknehmen.

## CD: [`scripts/deploy`](../scripts/deploy)

Läuft als `homepage-deploy.service` alle 2 Minuten
([Timer](../deploy/systemd/homepage-deploy.timer)).

1. `git fetch`. Ist `origin/main` schon ausgerollt: fertig (keine Anfrage an
   die GitHub-API). Der ausgerollte Commit steht in
   `~/.local/state/homepage-deploy/deployed_commit`, nicht in `HEAD`, damit auch
   direkt auf dem Pi committete und gepushte Änderungen ausgerollt werden.
2. Sicherheitsprüfungen: Der lokale Stand muss in `origin/main` enthalten sein
   und darf keine lokalen Änderungen haben, sonst bricht das Skript ab, statt
   etwas zu überschreiben.
3. CI-Status des Commits über die GitHub-API. Läuft die CI noch, wird beim
   nächsten Lauf erneut gefragt. Ist sie rot, wird der Commit nicht ausgerollt.
4. Das Image `sha-<commit>` wird **vorher** gezogen. Fehlt es, bleibt alles
   beim Alten.
5. `git reset --hard <commit>`, dann wird nur neu geladen, was sich geändert hat:
   - `docker compose up -d` für die Homepage (startet nur geänderte Container neu)
   - `nginx/`: `nginx -t` und `nginx -s reload`, ohne Neustart
   - `monitoring/`: Compose, Prometheus und Alertmanager per Reload-API,
     Blackbox-Exporter bzw. Grafana-Provisioning per Neustart
   - `cloud/`: `systemctl reload cloud-speicher` (Compose), Caddyfile per
     `caddy reload`. Nur, wenn die Unit läuft
     ([cloud-speicher.md](cloud-speicher.md#ausrollen))
   - HTML-Dateien sind sofort live (Verzeichnis-Mount)
6. Health-Check: Startseite und `/api/health` über nginx, bis zu 60 Sekunden.
7. Schlägt Schritt 5 oder 6 fehl: Rollback auf den vorherigen Commit und das
   vorherige Image. Der fehlgeschlagene Commit wird gemerkt und nicht in einer
   Schleife erneut versucht, sondern erst wieder, wenn ein neuer Commit kommt
   (oder mit `scripts/deploy --force`).

Jedes Image ist an einen Commit gebunden. Welche Version läuft, steht damit
immer eindeutig fest, und ein Rollback ist einfach der vorherige Commit.

### Deploy-Timer und Ansible: wer was ausrollt

Ein Merge auf `main` kommt auf zwei Wegen auf den Pi, zu verschiedenen Zeiten:

| Weg | Bringt | Wann |
|---|---|---|
| Deploy-Timer | Checkout, Container, nginx, Alarmregeln, Dashboards, Skripte in `scripts/` | wenige Minuten nach grüner CI |
| Ansible ([ansible.md](ansible.md)) | Pakete, `/etc`, systemd-Units und Timer, Secrets | erst beim nächsten Lauf vom Controller |

Bringt ein PR beides, sieht jede Seite eine Weile den alten Stand der anderen.
Das fällt in beide Richtungen aus:

- Der Deploy ist zuerst da: Eine neue Alarmregel mit `absent()` auf eine Metrik
  neuer Units schlägt an, solange Ansible die Units noch nicht installiert hat.
- Ansible ist zuerst da: Die Rolle benennt Dateien um, die das alte Skript noch
  liest (so bei #25 mit `/etc/restic/env`). Ein Lauf des Skripts scheitert.
- Der Controller ist nicht gepullt: Ansible rollt die Rolle von vor dem Merge
  aus, neue Units und Dateien fehlen (so bei #29).

Deshalb:

- Nach dem Merge warten, bis der Deploy durch ist, dann sofort Ansible mit dem
  Tag der Rolle. Ob der Deploy durch ist, zeigt
  `ssh raspberrypi git -C ~/homepage rev-parse --short HEAD`.
- `site.yml` erzwingt diese Reihenfolge in beide Richtungen. Ein echter Lauf
  bricht ab, solange der Checkout auf dem Pi den Commit des Controllers nicht
  enthält (Deploy noch nicht durch), und ebenso, wenn der Controller den
  ausgerollten Commit des Pi nicht enthält (vor dem Lauf `git pull`
  vergessen). Im zweiten Fall würde Ansible still die alte Rolle ausrollen
  und `changed=0` melden. `--check` warnt dann nur. Bewusst übergehen (neuer
  Pi, Test vom Branch) mit `-e check_deployed=false`.
- Im PR unter „Merge Danger“ schreiben, welcher Ansible-Lauf nötig ist und was
  in der Lücke ausfällt.

Nach dem Merge nimmt [`tests/abnahme`](../tests/abnahme) den Stand am Pi ab
(`tests/abnahme <PR>` vom Controller). Es wartet auf den Deploy des
Merge-Commits und prüft Container, aktive Alarme und Ansible (`--check` mit
changed=0). Braucht der PR einen Ansible-Lauf, erst diesen, dann die Abnahme.

Skripte in `scripts/`, die eine Unit startet, kommen dagegen mit dem
Deploy-Timer: Eine Änderung nur am Skript braucht kein Ansible.

### Überwachung des Deployments

Das Skript schreibt Metriken für den Textfile-Collector des node_exporters
(`/run/pi-metrics/deploy.prom`):

| Metrik | Bedeutung |
|---|---|
| `homepage_deploy_success{commit}` | 1 = letzter Lauf erfolgreich, 0 = fehlgeschlagen |
| `homepage_deploy_info{commit}` | gerade ausgerollter Commit |
| `homepage_deploy_last_run_timestamp_seconds` | letzter Lauf des Timers |
| `homepage_deploy_last_success_timestamp_seconds` | letztes erfolgreiches Deployment |

Daraus entstehen zwei Alarme (Telegram):

- **DeploymentFehlgeschlagen**: Ein Commit konnte nicht ausgerollt werden.
- **DeploymentVeraltet**: Der Timer hat seit 15 Minuten nicht geprüft.

### Sicherheit

- GitHub hat keinen Zugang zum Pi; es werden keine Zugangsdaten für den Pi in
  GitHub gespeichert.
- Ausgeführt wird nur, was auf `main` liegt **und** die CI bestanden hat. Code
  aus Pull Requests läuft nur auf den GitHub-Runnern, nie auf dem Pi.
- Der CI-Job hat nur Leserechte; Schreibrecht auf Pakete bekommt nur der
  Image-Job, und gepusht wird nur von `main`.
- Wer auf `main` pushen kann, kann Code auf dem Pi ausführen. Deshalb ist
  `main` per Ruleset geschützt, siehe [Branch-Schutz](#branch-schutz-für-main).
- Das GHCR-Image ist öffentlich, so braucht der Pi kein Registry-Passwort. Es
  enthält nur den öffentlichen Code dieses Repos.

## Ersteinrichtung

Einmalig auf dem Pi:

```bash
# Einmalig auf die CI-Images umstellen (danach übernimmt das der Timer)
cd ~/homepage
TAG=sha-$(git rev-parse HEAD)
mkdir -p ~/.local/state/homepage-deploy && cd ~/.local/state/homepage-deploy
echo "$TAG" > api_tag && git -C ~/homepage rev-parse HEAD > deployed_commit
cd ~/homepage
sudo env API_TAG=$TAG docker compose up -d --no-build

# Timer installieren und starten
sudo cp ~/homepage/deploy/systemd/homepage-deploy.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now homepage-deploy.timer
```

Einmalig auf GitHub:

1. Prüfen, ob das Image öffentlich ist: `docker pull ghcr.io/spartan00ne/raspberry-pi-home-server/dashboard-api:main`
   ohne Login. Bei diesem Repo war es das automatisch; sonst unter
   *Profil → Packages → dashboard-api → Package settings* auf **Public** stellen.
2. `main` per Ruleset absichern, siehe [Branch-Schutz](#branch-schutz-für-main).

## Branch-Schutz für `main`

*Settings → Rules → Rulesets → New branch ruleset*:

| Einstellung | Wert | Warum |
|---|---|---|
| Enforcement status | Active | |
| Target branches | Default branch (`main`) | |
| Bypass list | Deploy keys, Repository admin | Der Pi pusht direkt auf `main` (siehe unten); Admin für Notfälle |
| Restrict deletions | an | `main` kann nicht gelöscht werden |
| Block force pushes | an | Historie bleibt linear; das Deploy-Skript lehnt nicht lineare Stände ab |
| Require a pull request before merging | an, 0 Approvals | Alle Änderungen außer vom Pi laufen über einen PR mit CI. 0 Approvals, weil eigene PRs nicht freigegeben werden können |
| Require status checks to pass | `Lint`, `Konfiguration prüfen`, `Image bauen (arm64)` | Nur geprüfte Änderungen kommen auf `main` |
| Require branches to be up to date | an | Jeder PR wird gegen den aktuellen Stand von `main` getestet |

**Warum der Deploy-Key eine Ausnahme hat:** Der Pi committet und pusht direkt.
Ein Commit, der gerade gepusht wird, hat noch keine CI-Ergebnisse; mit
verpflichtenden Checks würde GitHub den Push ablehnen. Die Ausnahme schwächt
den Schutz nicht wesentlich: `scripts/deploy` rollt trotzdem nur Commits mit
grüner CI aus, und der Deploy-Key gilt nur für dieses eine Repo.

Folgen für den Alltag:

- Dependabot-PRs lassen sich erst mergen, wenn alle drei Checks grün sind.
- Nach einem Merge müssen andere offene PRs aktualisiert werden
  (*Update branch* bzw. Kommentar `@dependabot rebase`), dann läuft ihre CI neu.
- Prüfen: Ein `git push --force` auf `main` muss abgelehnt werden.

Der Schutz ist nur so stark wie das GitHub-Konto, denn ein Admin kann das
Ruleset abschalten. Deshalb ist für das Konto Zwei-Faktor-Authentifizierung
(Passkey oder Authenticator-App) aktiv.

## Betrieb

```bash
systemctl list-timers homepage-deploy.timer     # wann läuft der nächste Lauf?
journalctl -u homepage-deploy -n 50             # was hat das Deployment gemacht?
cat /run/pi-metrics/deploy.prom                 # aktueller Status als Metrik
~/homepage/scripts/deploy                       # sofort ausrollen
~/homepage/scripts/deploy --force               # fehlgeschlagenen Commit erneut versuchen
sudo systemctl stop homepage-deploy.timer       # automatische Deployments pausieren
```

Zurück auf eine ältere Version: `git revert <commit>` und pushen. Der Pi rollt
den Revert wie jede andere Änderung aus.

Änderungen an systemd-Units (`deploy/systemd/`, `monitoring/systemd/`) werden
nicht automatisch installiert, weil das Root-Rechte auf Systemebene braucht.
Das Skript weist im Log darauf hin. Installiert werden sie mit Ansible, mit dem
Tag der Rolle, die die Unit kopiert. Welche das ist, steht in
`ansible/roles/*/defaults/main.yml` (Listen `*_systemd_units`), siehe auch
[oben](#deploy-timer-und-ansible-wer-was-ausrollt).
