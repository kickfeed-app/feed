# Kickfeed

Automatischer Bundesliga-News-Feed für Fantasy-Spieler (vor allem Kickbase).
Jede Meldung wird zu einer kurzen Faktenzeile mit Symbol:

| Symbol | Bedeutung |
|---|---|
| ↑ | gut: Spieler kommt näher an Einsatz oder Punkte |
| ↓ | schlecht: Spieler rückt weiter weg |
| → | neutral |
| ? | unklar, z. B. Gerücht oder widersprüchlich |

Stand: **Version 0.1**. Das komplette Konzept liegt im Claude-Projekt („Konzept.md“).

## So funktioniert es

Alle 30 Minuten startet GitHub Actions einen Lauf:

1. **Spielerliste** prüfen (einmal pro Woche neu aus Wikipedia, plus `config/players_manual.yaml`)
2. **Einsammeln** aus erlaubten Quellen: Sport1 (News-Sitemap), Bluesky-Accounts von Werder, Freiburg, Mainz, Spielplan von OpenLigaDB
3. **Auswerten**: Spieler, Verein, Status, Verneinungen („nicht im Training“), Vermutungen („könnte“)
4. **Storys**: neu, Update (rückt nach oben) oder Duplikat (nur Quelle ergänzt)
5. **Korrekturen** aus `config/korrekturen.yaml` anwenden
6. **Website** bauen und auf GitHub Pages veröffentlichen

## Einrichtung (einmalig)

1. Repo-Einstellungen → **Pages** → Source: **GitHub Actions**
2. Repo-Einstellungen → **Secrets and variables → Actions → Variables** → `KICKFEED_CONTACT` mit einer Kontakt-Mailadresse anlegen. Sie steht im User-Agent, damit Seitenbetreiber dich erreichen können.
3. Unter **Actions** den Workflow „Feed aktualisieren“ einmal manuell starten.

## Wichtige Dateien

| Datei | Wofür |
|---|---|
| `config/rules.yaml` | **Regeln**: Status-Wörter, Verneinungen, Vermutungen, Schwellenwerte |
| `config/sources.yaml` | Quellen mit Status. **Notschalter:** `status: gesperrt` |
| `config/clubs.yaml` | Die 18 Vereine mit Aliasen und Farben |
| `config/players_manual.yaml` | Spitznamen und fehlende Spieler |
| `config/korrekturen.yaml` | Deine Korrekturen |

## Fehler korrigieren (Version 0.1)

1. Seite einmal mit `?admin=1` am Ende der Adresse öffnen. Danach zeigt jede Karte ihre Story-ID mit ✎.
2. ID antippen, sie wird kopiert.
3. In der GitHub-App `config/korrekturen.yaml` bearbeiten, Eintrag ergänzen (Beispiel steht in der Datei), speichern.
4. Der nächste Lauf übernimmt die Korrektur. Sofort geht es über Actions → „Run workflow“.

Mit `?admin=0` schaltest du den Admin-Modus wieder aus.

## Lokal ausprobieren

```bash
pip install -r requirements.txt
python -m pytest            # Tests
python -m kickfeed demo     # Vorschau mit erfundenen Beispieldaten -> site/index.html
python -m kickfeed run      # echter Lauf (braucht Internet)
```

## Rechtliche Leitplanken (im Code eingebaut)

- Angezeigt werden nur **eigene Faktenzeilen und Links**: keine Original-Überschriften, keine Teaser, keine Bilder. Ein Test prüft das.
- Nur Quellen mit Status `erlaubt` werden ausgewertet. Geprüft wurden robots.txt, Impressum und Nutzungsbedingungen.
- robots.txt wird beachtet, der User-Agent ist erkennbar und nennt einen Kontakt.
- Die **Datenbank mit Rohdaten** liegt nie im öffentlichen Repo (`data/` steht in `.gitignore`).
- Hinweis auf der Seite: automatische Einschätzung ohne Gewähr, keine offizielle Verbindung zu Kickbase, Bundesliga oder Vereinen.

Vor dem Teilen in der Liga fehlen noch Impressum und Datenschutzerklärung (siehe Konzept).

## Nächste Versionen

- **0.2**: alle 18 Vereinsseiten, privates Daten-Repo als dauerhafter Speicher, Warnungen per GitHub-Issue
- **0.3**: LLM-Auswertung, ✎-Formular, Lernen Stufe 1
- **0.4**: API-Football (Gelbsperren, Live-Auswechslungen, automatische Fehlererkennung)
- **0.5**: wöchentliche Lernvorschläge
