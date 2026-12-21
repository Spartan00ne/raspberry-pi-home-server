"""Filter der Rolle cloud: vergleichen den Zustand von Nextcloud (Ausgabe von
occ) mit dem Sollzustand und liefern die nötigen occ-Befehle.

Tests: tests/nextcloud (Testdaten und ihre Herkunft in der README dort).
Das Format der occ-Ausgabe ist eine Annahme: Die Testdaten sind abgeleitet,
nicht am Pi mitgeschnitten.
"""

import json


def nextcloud_app_changes(app_list, enabled, disabled):
    """occ-Befehle für die Apps, als Liste [Befehl, App].

    app_list ist die Ausgabe von "occ app:list --output=json", leer, wenn es
    Nextcloud noch nicht gibt (Check-Modus vor dem ersten Start).
    """
    apps = json.loads(app_list) if app_list else {"enabled": {}, "disabled": {}}
    installed = set(apps["enabled"]) | set(apps["disabled"])
    changes = [["app:install", app] for app in enabled if app not in installed]
    changes += [["app:enable", app] for app in enabled if app in apps["disabled"]]
    changes += [["app:disable", app] for app in disabled if app in apps["enabled"]]
    return changes


def nextcloud_config_changes(config_list, settings):
    """occ-Befehle für abweichende Einstellungen, je als Liste der Argumente.

    config_list ist die Ausgabe von "occ config:list --output=json", leer, wenn
    es Nextcloud noch nicht gibt (Check-Modus vor dem ersten Start). settings
    ist eine Liste von {app, key, value, type}, app "system" für config.php,
    type (nur dort) wie bei "occ config:system:set --type".

    Verglichen wird als Text: occ liefert App-Einstellungen (Annahme) als
    Text, die Rolle gibt auch Zahlen an.
    """
    config = json.loads(config_list) if config_list else {"system": {}, "apps": {}}
    changes = []
    for setting in settings:
        app, key, value = setting["app"], setting["key"], setting["value"]
        if app == "system":
            current = config["system"].get(key)
            command = ["config:system:set", key, f"--value={value}"]
            if "type" in setting:
                command.append(f"--type={setting['type']}")
        else:
            current = config["apps"].get(app, {}).get(key)
            command = ["config:app:set", app, key, f"--value={value}"]
        if current is None or str(current) != str(value):
            changes.append(command)
    return changes


class FilterModule:
    def filters(self):
        return {
            "nextcloud_app_changes": nextcloud_app_changes,
            "nextcloud_config_changes": nextcloud_config_changes,
        }
