"""Filter der Rolle cloud: vergleichen den Zustand von Nextcloud (Ausgabe von
occ) mit dem Sollzustand und liefern die nötigen occ-Befehle.

Tests: tests/nextcloud (Testdaten und ihre Herkunft in der README dort).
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


def _text(value):
    """Wert, wie occ ihn als --value erwartet (Wahrheitswerte klein)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _list_changes(key, current, value):
    """Liste in config.php Eintrag für Eintrag: occ setzt keine ganze Liste.

    Erst überschreiben, dann überzählige Einträge von hinten löschen, damit die
    Liste nie leer ist (bei trusted_domains wiese Nextcloud sonst kurz jede
    Anfrage ab).
    """
    changes = [
        ["config:system:set", key, str(i), f"--value={item}"]
        for i, item in enumerate(value)
        if i >= len(current) or current[i] != item
    ]
    changes += [["config:system:delete", key, str(i)] for i in range(len(current) - 1, len(value) - 1, -1)]
    return changes


def nextcloud_config_changes(config_list, settings):
    """occ-Befehle für abweichende Einstellungen, je als Liste der Argumente.

    config_list ist die Ausgabe von "occ config:list --output=json", leer, wenn
    es Nextcloud noch nicht gibt (Check-Modus vor dem ersten Start). settings
    ist eine Liste von {app, key, value, type}, app "system" für config.php,
    type (optional) wie bei "occ config:system:set --type" bzw. config:app:set.
    Ein Wert in config.php darf auch eine Liste von Texten sein.

    Verglichen wird als Text: occ liefert App-Werte teils als Zahl, teils als
    Text, und die Rolle gibt beides an. Nicht gesetzte Werte fehlen in der
    Ausgabe (z. B. backgroundjobs_mode vor dem ersten Setzen).
    """
    config = json.loads(config_list) if config_list else {"system": {}, "apps": {}}
    changes = []
    for setting in settings:
        app, key, value = setting["app"], setting["key"], setting["value"]
        if app == "system":
            current = config["system"].get(key)
            command = ["config:system:set", key]
        else:
            current = config["apps"].get(app, {}).get(key)
            command = ["config:app:set", app, key]
        if current is not None and _text(current) == _text(value):
            continue
        if isinstance(value, list):
            changes += _list_changes(key, current if isinstance(current, list) else [], value)
            continue
        command.append(f"--value={_text(value)}")
        if "type" in setting:
            command.append(f"--type={setting['type']}")
        changes.append(command)
    return changes


class FilterModule:
    def filters(self):
        return {
            "nextcloud_app_changes": nextcloud_app_changes,
            "nextcloud_config_changes": nextcloud_config_changes,
        }
