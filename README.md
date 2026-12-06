# BBW Newsradar

Sammelt alle 20 Minuten Basketball-News aus rund 55 Quellen, bewertet sie nach ihrer Bedeutung für basketball-world.news und zeigt sie als Rangliste auf einer Website.

## So funktioniert es

- `newsradar.py` holt die RSS-Feeds und Google-News-Abfragen, bündelt Meldungen zur selben Geschichte, berechnet den Score und schreibt `feed.json`.
- `results.py` holt die Ergebnisse der letzten 48 Stunden (ESPN für NBA/NCAA/WNBA, Euroleague-Schnittstelle, Matchkalender von basketball-world.news für alle übrigen Ligen) und bewertet sie, inklusive Leistung deutscher Spieler.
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

## Ergebnis-Score

Score = (Wettbewerb 3–20 + Deutscher Klub 0–25 + Leistung deutscher Spieler 0–40 + Spannung 0–13 + Starleistung 0–12 + Bedeutung 0–17) × 1,5 × Frische × Abdeckung.
Die Spielerleistung beruht auf dem Game Score und wird nach Bekanntheit gewichtet (`results.german_players` in `config.json`, Wert 0–1). Hat basketball-world.news schon einen Spielbericht, gilt Abdeckung 0,7.
Neuer deutscher Spieler: unter `results.german_players` eintragen. Auslandsklub mit deutschem Spieler: unter `results.clubs_with_germans`.

## Ligaquellen (sources/)

- `bbl.py`: BBL und Pokal von easycredit-bbl.de / netto-bbl-pokal.de (mit Boxscores)
- `zweite_liga.py`: ProA/ProB über den Liveticker der 2. Basketball-Bundesliga, DBBL über toyota-dbbl.de
- `fiba.py`: Champions League, FIBA Europe Cup, Länderspiele (fiba.basketball), G League (ESPN)
- `europa.py`: Spiele deutscher Spieler in ACB, Serie A, LKL, ABA, GBL und Israel (offizielle Ligaseiten). Türkei und Frankreich fehlen.

## Feedback und Lernen

Die Knöpfe „Umgesetzt“, „Relevant, keine Kapazität“ und „Nicht relevant“ schicken eine Nachricht an den ntfy.sh-Kanal aus `config.json` (`feedback.topic`). Jeder Lauf holt neue Rückmeldungen ab (`feedback.py pull`) und speichert sie in `data/feedback.json`. Daraus lernt der Score (±15 Punkte), siehe `feedback.py`.

## KI-Zusammenfassungen

`summarize.py` schreibt mit Claude kurze deutsche Zusammenfassungen. Dafür braucht das Repo ein Secret `ANTHROPIC_API_KEY` (Settings → Secrets and variables → Actions). Ohne Schlüssel läuft alles andere weiter.
