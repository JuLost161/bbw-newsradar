"""Deutsche College-Spieler (NCAA Division I).

Maßgeblich ist die Redaktionsliste in config.json (results.ncaa_players: Name -> Team). Einmal pro Woche
(montags ab 6 Uhr oder wenn die Datei fehlt) werden alle ESPN-Kader durchsucht. Wer als Geburtsort Deutschland hat,
landet in data/ncaa_germans.json. Daraus übernimmt players() Teamwechsel der Listenspieler automatisch. Weitere
in Deutschland Geborene stehen nur als Hinweis in der Datei. Sofort: python ncaa_scan.py --jetzt
"""
import json, os, sys, time, urllib.request
import concurrent.futures as cf
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "ncaa_germans.json")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/%s"
SPORTS = {"men": "mens-college-basketball"}


def get(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
                return json.load(r)
        except Exception:
            time.sleep(1.5)
    return None


def scan(sport):
    t = get(BASE % sport + "/teams?limit=500")
    teams = [x["team"] for x in (t or {}).get("sports", [{}])[0].get("leagues", [{}])[0].get("teams", [])]
    def roster(team):
        r = get(BASE % sport + "/teams/%s/roster" % team["id"]) or {}
        return team["displayName"], [{"name": a["displayName"], "geburtsort": (a.get("birthPlace") or {}).get("displayText", "")}
                                     for a in r.get("athletes", []) if (a.get("birthPlace") or {}).get("country") == "Germany"]
    out = {}
    with cf.ThreadPoolExecutor(8) as ex:
        for name, ger in ex.map(roster, teams):
            if ger:
                out[name] = ger
    return out, len(teams)


def run(force=False):
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    week = "%d-W%02d" % now.isocalendar()[:2]
    try:
        old = json.load(open(PATH, encoding="utf-8"))
    except Exception:
        old = {}
    if not force and old.get("men") and (old.get("week") == week or now.weekday() != 0 or now.hour < 6):
        print("College-Deutsche: Stand", old.get("week")); return
    res = {"week": week, "at": now.isoformat(timespec="minutes")}
    for k, sport in SPORTS.items():
        found, n = scan(sport)
        if n < 100:  # Abfrage gescheitert: alten Stand behalten
            found = old.get(k, {})
        res[k] = found
        res[k + "_teams_geprueft"] = n
    json.dump(res, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("College-Deutsche:", {k: sum(len(v) for v in res[k].values()) for k in SPORTS})


def load():
    try:
        return json.load(open(PATH, encoding="utf-8"))
    except Exception:
        return {}


def _norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).replace("ß", "ss").lower().strip()


def players(rc):
    """{ESPN-Teamname: [Spieler]} der Redaktionsliste; Teamwechsel laut wöchentlichem Kader-Scan werden übernommen."""
    seen = {_norm(p["name"]): (team, p["name"]) for team, ps in load().get("men", {}).items() for p in ps}
    out = {}
    for name, team in (rc.get("ncaa_players") or {}).items():
        team = seen.get(_norm(name), (team,))[0]  # Schreibweise der Redaktion behalten
        out.setdefault(team, []).append(name)
    return out


if __name__ == "__main__":
    try:
        run(force="--jetzt" in sys.argv)
    except Exception as e:
        print("College-Suche fehlgeschlagen:", e)
