"""Sammelstelle für angesetzte Spiele der nächsten 72 Stunden (Vorschau im Reiter „Spiele“).

Die einzelnen Quellen (results.espn/euroleague, sources.bbl, sources.fiba) melden Spiele, die noch nicht begonnen
haben, über add(); results.run() baut daraus die Vorschauliste mit erwarteten Deutschen und Vorschau-Score.
"""
from datetime import datetime, timedelta, timezone

UP = {}
HOURS = 72  # Vorschau auf die kommenden drei Tage


def window():
    now = datetime.now(timezone.utc)
    return now, now + timedelta(hours=HOURS)


def add(key, comp, start, home, away, note="", link=""):
    """start: datetime (mit Zeitzone) oder ISO-Text; home/away: Teamnamen."""
    if isinstance(start, str):
        start = datetime.fromisoformat(start.replace("Z", "+00:00"))
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    now, until = window()
    # bis 3 h nach Anwurf behalten, solange die Quelle das Spiel noch als „nicht begonnen“ meldet (verspäteter
    # Anwurf, Live-Daten hängen nach) – sonst fehlt es in Vorschau und Ergebnissen gleichzeitig
    if now - timedelta(hours=3) < start <= until and home and away:
        UP[key] = {"key": key, "comp": comp, "start": start.isoformat(), "home": home, "away": away, "note": note or "", "link": link or ""}
