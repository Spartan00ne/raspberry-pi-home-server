#!/usr/bin/env python3
"""Vergleicht feste Namen und Pfade, die in mehreren Dateien stehen müssen.

- Jeder container_name aus den Compose-Dateien steht im Alarm
  ContainerAusgefallen, und der Alarm nennt keinen anderen.
- Jedes Docker-Secret aus einer Compose-Datei schreibt Ansible unter
  demselben Namen, und Ansible schreibt kein anderes.
- Jede Datei, in der der Mountpunkt der Platte fest steht, ist in der Liste
  über storage_mount genannt, und die Liste nennt keine andere. Doku und
  Website (html/) zählen nicht.
"""

import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ALERTS = "monitoring/prometheus/rules/alerts.yml"
VARS = "ansible/inventory/group_vars/pi/vars.yml"
COMPOSE = ["docker-compose.yml", "monitoring/docker-compose.yml", "cloud/docker-compose.yml"]
# Compose-Datei -> Variable in VARS mit den Secrets (Dateiname -> Inhalt)
SECRETS = {"monitoring/docker-compose.yml": "app_secrets", "cloud/docker-compose.yml": "cloud_secrets"}
STORAGE = "ansible/roles/storage/defaults/main.yml"
# Ohne cadvisor gibt es keine Container-Metriken. Seinen Ausfall meldet
# ZielNichtErreichbar, und der Alertmanager unterdrückt ContainerAusgefallen.
NOT_IN_ALERT = {"cadvisor"}


def load(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def compare(left_name, left, right_name, right):
    errors = [f"{n}: in {left_name}, fehlt in {right_name}" for n in sorted(left - right)]
    errors += [f"{n}: in {right_name}, fehlt in {left_name}" for n in sorted(right - left)]
    return errors


def mount_files():
    """Dateien mit dem Mountpunkt: laut Liste in STORAGE und laut Repo."""
    mount = load(STORAGE)["storage_mount"]
    comment = (ROOT / STORAGE).read_text(encoding="utf-8").split("\nstorage_mount:")[0].split("\n\n")[-1]
    listed = set(re.findall(r"^#   (\S+)", comment, re.MULTILINE))
    # --untracked: Eine neue Datei fällt schon vor dem ersten Commit auf.
    grep = ["git", "grep", "-lF", "--untracked", "-e", mount, "--", ":!*.md", ":!html", f":!{STORAGE}"]
    found = subprocess.run(grep, cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return listed, set(found.splitlines())


def main():
    containers = {
        service.get("container_name", name)
        for path in COMPOSE
        for name, service in load(path)["services"].items()
    }
    rules = [rule for group in load(ALERTS)["groups"] for rule in group["rules"]]
    expr = next(r["expr"] for r in rules if r.get("alert") == "ContainerAusgefallen")
    in_alert = set(re.findall(r'container_last_seen\{name="([^"]+)"\}', expr))
    errors = compare("den Compose-Dateien", containers - NOT_IN_ALERT, f"ContainerAusgefallen ({ALERTS})", in_alert)

    variables = load(VARS)
    for path, variable in SECRETS.items():
        errors += compare(path, set(load(path)["secrets"]), f"{variable} ({VARS})", set(variables[variable]))

    listed, found = mount_files()
    errors += compare(f"der Liste über storage_mount ({STORAGE})", listed, "den Dateien mit dem Mountpunkt", found)

    for error in errors:
        print(f"FEHLER {error}")
    if not errors:
        print(f"ok: {len(in_alert)} Container, Secrets aus {len(SECRETS)} Compose-Dateien, {len(found)} Dateien mit Mountpunkt")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
