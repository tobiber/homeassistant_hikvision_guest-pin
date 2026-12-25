# Changelog

## 1.2.4

### Behoben

- Der Ereignisabruf dauerte bei großem Ereignisspeicher über 10 Minuten. Die
  Ereigniscodes aus `allowed_events` werden jetzt einzeln und auf dem Gerät
  gefiltert abgefragt, statt alle Ereignisse zu laden und lokal zu filtern.
- Der Ereignisabruf blockiert den Start von Home Assistant nicht mehr. Benutzer
  werden zuerst geladen, Ereignisse folgen im Hintergrund.
- „NO MATCH“ gilt als leeres Ergebnis.
- Jede Ereignissuche verwendet eine eigene `searchID`.
- Wird die Card-Datei doppelt geladen (z. B. über eine manuell angelegte
  Ressource mit `?v=…`), führt das nicht mehr zu einem Fehler im Browser.

### Neu

- Obergrenzen je Abruf: 50 Seiten je Ereigniscode und 120 Sekunden insgesamt. Bei
  Abbruch wird eine Warnung geloggt, die bisherigen Ereignisse bleiben erhalten.
- Schlägt die Suche nach einem Ereigniscode fehl, werden die übrigen trotzdem
  angezeigt.
- Die Ereignisse-Card zeigt einen Ladehinweis und aktualisiert sich, sobald die
  Ereignisse vorliegen.

### Sicherheit

- Karten-IDs (Inhalt des QR-Codes) und Antworten mit Ereignis- oder Benutzerdaten
  werden nicht mehr ins Log geschrieben. Ältere Logs können sie noch enthalten.

Änderungen bis 1.2.3: siehe
[GitHub-Releases](https://github.com/tobiber/homeassistant_hikvision_guest-pin/releases).
