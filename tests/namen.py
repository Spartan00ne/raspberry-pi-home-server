#!/usr/bin/env python3
"""Vergleicht feste Namen, die in mehreren Dateien stehen müssen.

- Jeder container_name aus den Compose-Dateien steht im Alarm
  ContainerAusgefallen, und der Alarm nennt keinen anderen.
- Jedes Docker-Secret aus einer Compose-Datei schreibt Ansible unter
  demselben Namen, und Ansible schreibt kein anderes.
"""

import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
ALERTS = "monitoring/prometheus/rules/alerts.yml"
VARS = "ansible/inventory/group_vars/pi/vars.yml"
COMPOSE = ["docker-compose.yml", "monitoring/docker-compose.yml", "cloud/docker-compose.yml"]
# Compose-Datei -> Variable in VARS mit den Secrets (Dateiname -> Inhalt)
SECRETS = {"monitoring/docker-compose.yml": "app_secrets", "cloud/docker-compose.yml": "cloud_secrets"}
# Ohne cadvisor gibt es keine Container-Metriken. Seinen Ausfall meldet
# ZielNichtErreichbar, und der Alertmanager unterdrückt ContainerAusgefallen.
NOT_IN_ALERT = {"cadvisor"}


def load(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def compare(left_name, left, right_name, right):
    errors = [f"{n}: in {left_name}, fehlt in {right_name}" for n in sorted(left - right)]
    errors += [f"{n}: in {right_name}, fehlt in {left_name}" for n in sorted(right - left)]
    return errors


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

    for error in errors:
        print(f"FEHLER {error}")
    if not errors:
        print(f"ok: {len(in_alert)} Container, Secrets aus {len(SECRETS)} Compose-Dateien")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
