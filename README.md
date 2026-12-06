# BBW Newsradar

Sammelt alle 20 Minuten Basketball-News aus rund 55 Quellen, bewertet sie nach ihrer Bedeutung für basketball-world.news und zeigt sie als Rangliste auf einer Website.

## So funktioniert es

- `newsradar.py` holt die RSS-Feeds und Google-News-Abfragen, bündelt Meldungen zur selben Geschichte, berechnet den Score und schreibt `feed.json`.
- `config.json` enthält Quellen und Gewichte (deutsche Spieler, Klubs, Stars, Wettbewerbe, Schwellen für die Stufen).
- `site/index.html` ist die Website. Sie lädt `feed.json` und aktualisiert sich alle 5 Minuten selbst.
- `.github/workflows/update.yml` lässt das Ganze alle 20 Minuten auf GitHub laufen und veröffentlicht das Ergebnis über GitHub Pages.

## Anpassen

- **Neuen Spieler oder Klub aufnehmen:** in `config.json` unter `german_people` oder `german_clubs` mit Punkten eintragen (Bestwert 40).
- **Neue Quelle:** RSS-Feed unter `feeds` oder eine Google-News-Abfrage unter `google_news` ergänzen. `q` bzw. `q_score` ist die Qualität der Quelle (0–10).
- Änderungen committen und pushen, der nächste Lauf übernimmt sie sofort.

## Lokal testen

```bash
python3 newsradar.py site/feed.json
python3 -m http.server 8000 -d site
```

Dann http://localhost:8000 öffnen.

## Score

Score = (Deutscher Bezug 0–40 + Wettbewerb 3–15 + Nachrichtentyp 3–20 + Starfaktor 0–10 + Quelle 2–10 + Bestätigung 0–15) × Frische × Abzug.
Abzug: 0,6, wenn das Thema schon auf basketball-world.news oder kicker steht; 0,45 für Fantasy-, Wett-, TV- und Spielplan-Meldungen.
