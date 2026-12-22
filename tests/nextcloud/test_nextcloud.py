"""Tests für das Filter-Plugin der Rolle cloud (ansible/roles/cloud/filter_plugins).

Herkunft der Testdaten: README.md hier.
"""

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "ansible/roles/cloud/filter_plugins"))

from nextcloud import nextcloud_app_changes, nextcloud_config_changes  # noqa: E402


def fixture(name):
    return (HERE / name).read_text(encoding="utf-8")


class AppChanges(unittest.TestCase):
    def test_aktive_app_wird_ausgeschaltet(self):
        changes = nextcloud_app_changes(fixture("app-list.json"), enabled=[], disabled=["dashboard"])
        self.assertEqual(changes, [["app:disable", "dashboard"]])

    def test_nicht_installierte_oder_schon_aus_bleibt_unberuehrt(self):
        changes = nextcloud_app_changes(fixture("app-list.json"), enabled=[], disabled=["spreed", "encryption"])
        self.assertEqual(changes, [])

    def test_fehlende_app_wird_installiert(self):
        changes = nextcloud_app_changes(fixture("app-list.json"), enabled=["previewgenerator"], disabled=[])
        self.assertEqual(changes, [["app:install", "previewgenerator"]])

    def test_ausgeschaltete_app_wird_eingeschaltet(self):
        changes = nextcloud_app_changes(fixture("app-list.json"), enabled=["admin_audit", "files"], disabled=[])
        self.assertEqual(changes, [["app:enable", "admin_audit"]])

    def test_ohne_nextcloud_wird_alles_installiert(self):
        # Im Check-Modus vor dem ersten Start gibt es den Container noch nicht.
        changes = nextcloud_app_changes("", enabled=["files", "previewgenerator"], disabled=["dashboard"])
        self.assertEqual(changes, [["app:install", "files"], ["app:install", "previewgenerator"]])


class ConfigChanges(unittest.TestCase):
    def test_abweichende_systemeinstellung_wird_gesetzt(self):
        settings = [{"app": "system", "key": "overwriteprotocol", "value": "http"}]
        changes = nextcloud_config_changes(fixture("config-list.json"), settings)
        self.assertEqual(changes, [["config:system:set", "overwriteprotocol", "--value=http"]])

    def test_gleiche_einstellungen_ergeben_nichts(self):
        settings = [
            {"app": "system", "key": "memcache.local", "value": "\\OC\\Memcache\\APCu"},
            {"app": "system", "key": "dbtype", "value": "pgsql"},
            {"app": "core", "key": "vendor", "value": "nextcloud"},
        ]
        self.assertEqual(nextcloud_config_changes(fixture("config-list.json"), settings), [])

    def test_fehlende_zahl_wird_mit_typ_gesetzt(self):
        settings = [{"app": "system", "key": "maintenance_window_start", "value": 1, "type": "integer"}]
        changes = nextcloud_config_changes(fixture("config-list.json"), settings)
        self.assertEqual(changes, [["config:system:set", "maintenance_window_start", "--value=1", "--type=integer"]])

    def test_app_einstellungen(self):
        # backgroundjobs_mode fehlt in der Ausgabe, solange es nicht gesetzt ist.
        settings = [
            {"app": "core", "key": "backgroundjobs_mode", "value": "cron"},
            {"app": "files_trashbin", "key": "enabled", "value": "yes"},
            {"app": "previewgenerator", "key": "squareSizes", "value": "32 256"},
        ]
        changes = nextcloud_config_changes(fixture("config-list.json"), settings)
        self.assertEqual(changes, [
            ["config:app:set", "core", "backgroundjobs_mode", "--value=cron"],
            ["config:app:set", "previewgenerator", "squareSizes", "--value=32 256"],
        ])

    def test_zahl_aus_occ_gleicht_text(self):
        # occ liefert manche App-Werte als Zahl (core lastupdatedat).
        settings = [{"app": "core", "key": "lastupdatedat", "value": "1797593952"}]
        self.assertEqual(nextcloud_config_changes(fixture("config-list.json"), settings), [])

    def test_wahrheitswert_mit_typ(self):
        # dav hasCustomDefaultContact steht als false in der Ausgabe.
        settings = [
            {"app": "dav", "key": "hasCustomDefaultContact", "value": False, "type": "boolean"},
            {"app": "previewgenerator", "key": "job_disabled", "value": True, "type": "boolean"},
        ]
        changes = nextcloud_config_changes(fixture("config-list.json"), settings)
        self.assertEqual(changes, [
            ["config:app:set", "previewgenerator", "job_disabled", "--value=true", "--type=boolean"],
        ])

    def test_liste_wird_eintrag_fuer_eintrag_gesetzt(self):
        # Erst überschreiben, dann überzählige Einträge von hinten löschen:
        # Die Liste ist zu keinem Zeitpunkt leer.
        settings = [{"app": "system", "key": "trusted_domains", "value": ["cloud.koffler-online.de"]}]
        changes = nextcloud_config_changes(fixture("config-list.json"), settings)
        self.assertEqual(changes, [
            ["config:system:set", "trusted_domains", "0", "--value=cloud.koffler-online.de"],
            ["config:system:delete", "trusted_domains", "1"],
        ])

    def test_gleiche_liste_ergibt_nichts(self):
        settings = [{"app": "system", "key": "trusted_domains", "value": ["localhost", "cloud.koffler-online.de"]}]
        self.assertEqual(nextcloud_config_changes(fixture("config-list.json"), settings), [])

    def test_ohne_nextcloud_wird_alles_gesetzt(self):
        settings = [
            {"app": "system", "key": "maintenance_window_start", "value": 1, "type": "integer"},
            {"app": "core", "key": "backgroundjobs_mode", "value": "cron"},
        ]
        self.assertEqual(nextcloud_config_changes("", settings), [
            ["config:system:set", "maintenance_window_start", "--value=1", "--type=integer"],
            ["config:app:set", "core", "backgroundjobs_mode", "--value=cron"],
        ])


if __name__ == "__main__":
    unittest.main()
