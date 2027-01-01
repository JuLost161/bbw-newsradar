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

Jede News lässt sich mit einer Note von 1 (sehr relevant) bis 6 (überhaupt nicht relevant) bewerten, optional mit Kommentar. Die Bewertung geht an den ntfy.sh-Kanal aus `config.json` (`feedback.topic`). Jeder Lauf holt neue Bewertungen ab (`feedback.py pull`) und speichert sie in `data/feedback.json`.

Gelernt wird ohne KI-Schlüssel auf zwei Wegen: Merkmale gut oder schlecht benoteter Themen (±15 Punkte) und die Gewichte der Score-Bausteine per Ausgleichsrechnung (0,5–1,6, ab 8 Noten). Kommentare werden zu Regeln in `data/rules.json` (`rules.py`): automatisch mit Claude-Zugang, sonst bleiben sie in `data/rules_pending.json` liegen und können im Chat mit Claude übersetzt werden.

**Bewertungsrunde** (`runde.py`): Einmal am Tag zieht der erste Lauf ab 5 Uhr zufällig zehn Meldungen, je zur Hälfte aus dem Feed und aus den von der KI aussortierten. Im Reiter „News“ werden sie benotet, ohne dass die Seite verrät, woher sie stammen. Diese Noten ändern weder Score noch Regeln noch Auswahl. Sie sind Lernmaterial und Messlatte für eine eigene Auswahl ohne KI-Anbieter und liegen in `data/feedback.json` (`kind: runde`), die gezogenen Meldungen in `data/bewertungsrunde.json`.

## KI-Zusammenfassungen

`summarize.py` schreibt mit Claude kurze deutsche Zusammenfassungen, `rules.py` übersetzt Kommentare in Regeln. Beides braucht einen Claude-Zugang als Repo-Secret (Settings → Secrets and variables → Actions):

- **Über das Claude-Abo (empfohlen):** im eigenen Terminal `claude setup-token` ausführen und den Token als Secret `CLAUDE_CODE_OAUTH_TOKEN` speichern. Die Nutzung zählt auf das Abo-Kontingent.
- **Über die Claude API:** Secret `ANTHROPIC_API_KEY`, Abrechnung nach Verbrauch.

Ohne Zugang läuft alles andere weiter.
