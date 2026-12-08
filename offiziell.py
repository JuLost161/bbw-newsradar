"""Spiel-Links auf die offiziellen Wettbewerbsseiten statt ESPN.

- EuroLeague / EuroCup: Game Center auf euroleaguebasketball.net (Saison und Spielnummer genügen, der Namensteil der Adresse ist beliebig).
- NBA: der Spieltag auf nba.com (US-Datum). Direkte Boxscore-Links bräuchten die nba.com-Spiel-ID; nba.com sperrt aber
  automatische Abrufe seines Spielplans (403) – daran halten wir uns.
- College (NCAA), G League und alles andere bleiben, wie sie sind (BBL/Pokal verlinken schon auf die Ligaseiten).
"""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def link(g):
    alt = g.get("link") or ""
    m = re.match(r"el-([EU])(\d{4})-(\d+)$", str(g.get("key") or ""))
    if m:
        wb, y, code = m.groups()
        y = int(y)
        return "https://www.euroleaguebasketball.net/en/%s/game-center/%d-%02d/spiel/%s%d/%s/" % ("euroleague" if wb == "E" else "eurocup", y, (y + 1) % 100, wb, y, code)
    if g.get("comp") == "NBA" or re.search(r"espn\.com/nba/(game|boxscore)", alt):
        try:
            if g.get("start"):
                t = datetime.fromisoformat(str(g["start"]).replace("Z", "+00:00"))
            else:   # Themenplan: Tag + Anwurf deutscher Zeit
                t = datetime.fromisoformat("%sT%s" % (g["tag"], g.get("zeit") or "12:00")).replace(tzinfo=ZoneInfo("Europe/Berlin"))
            d = t.astimezone(ET).date()
            return "https://www.nba.com/games?date=%s" % d.isoformat()
        except Exception:
            return alt
    return alt


def verlinke(*listen):
    """Setzt in allen Spiel-Einträgen (mit key/start/link) den offiziellen Link; gibt {alter Link: neuer Link} zurück."""
    tausch = {}
    for xs in listen:
        for g in xs or []:
            if isinstance(g, dict) and ("key" in g or "start" in g):
                neu = link(g)
                if neu and neu != g.get("link"):
                    if g.get("link"):
                        tausch[g["link"]] = neu
                    g["link"] = neu
    return tausch
