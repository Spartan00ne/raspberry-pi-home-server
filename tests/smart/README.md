# Tests für `scripts/smart`

`run` lässt [`scripts/smart`](../../scripts/smart) `metrics` gegen jede
Testdatei hier laufen. Statt `smartctl` und `lsblk` laufen die Ersatzskripte
in `bin/`. Geprüft werden Exit-Code, erwartete Werte und das Format der
Metriken (`promtool check metrics`). Die CI startet `run` im Job
„Konfiguration prüfen“ ([ci-cd.md](../../docs/ci-cd.md)).

```bash
tests/smart/run                    # lokal, mit promtool aus dem PATH
```

## Herkunft der Testdaten

Grundlage ist echte Ausgabe von `smartctl -d sat -j -a` am Pi
(Seagate ST9500325AS hinter der JMicron-Bridge, 15.12.2026). Seriennummer und
WWN sind ersetzt. Die Varianten ändern nur den Selbsttest-Status
(`ata_smart_data.self_test.status`) und das Selbsttest-Log.

| Datei | Selbsttest | Herkunft |
|---|---|---|
| `abgeschlossen.json` | zwei lange Tests ohne Fehler | echt |
| `laeuft.json` | Test läuft (Statusbyte 249) | am Pi beobachtet (11.12.2026) |
| `abgebrochen.json` | jüngster abgebrochen (16), davor bestanden | abgeleitet |
| `nur-abgebrochen.json` | nur ein abgebrochener | abgeleitet |
| `fehlgeschlagen.json` | Lesefehler (121) | abgeleitet |
| `ohne-selbsttest.json` | Log leer, Platte noch nie getestet | abgeleitet |

Abgeleitet heißt: so noch nicht gesehen. Annahmen darin:

- Ein abgebrochener Eintrag hat wie ein laufender `"passed": true`.
- Ein fehlgeschlagener hat `"passed": false`.
- Ein leeres Log hat keine `table`.

Das Skript wertet nur das Statusbyte aus, nicht `passed`. Zeigt die Platte
einen dieser Fälle, die echte Ausgabe mitschneiden und die Datei ersetzen.
