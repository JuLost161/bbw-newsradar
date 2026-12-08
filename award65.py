"""65-Spiele-Regel der NBA (site/award65.json): Für MVP, All-NBA, DPOY, MIP, Clutch Player usw. zählen nur Spieler
mit mindestens 65 gewerteten Hauptrundenspielen. Gewertet wird ein Spiel ab 20 Minuten; bis zu zwei Spiele mit 15 bis 20
Minuten zählen zusätzlich mit. (Ausnahmen wie die Regel für saisonbeendende Verletzungen ab 62 Spielen bleiben unberücksichtigt.)

Je Star: gewertete Spiele, verpasste Spiele (Teamspiele minus gewertete), wie viele er noch verpassen darf, und ob er raus ist.
Quelle: ESPN (Kader mit Teambilanz, Gamelog je Spieler). Stars aus config: verletzungen.stars und stars (volle Namen).
Abruf höchstens alle 3 Stunden (.cache/award65.json), die Seite bekommt bei jedem Lauf die gespeicherte Fassung.
"""
import json, os, re, time, unicodedata, urllib.request
import concurrent.futures as cf
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "site", "award65.json")
CACHE = os.path.join(HERE, ".cache", "award65.json")
SAISON, MARKE = 82, 65
API = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"


def get(u):
    return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=20))


def norm(n):
    n = unicodedata.normalize("NFKD", n or "").encode("ascii", "ignore").decode().lower()
    return " ".join(w for w in re.sub(r"[^a-z ]", " ", n).split() if w not in ("jr", "sr", "ii", "iii", "iv"))


def kader():
    teams = [t["team"] for t in get(API + "/teams")["sports"][0]["leagues"][0]["teams"]]
    def one(t):
        r = get(API + "/teams/%s/roster" % t["id"])
        w, l = (list(map(int, re.findall(r"\d+", r["team"].get("recordSummary") or "0-0")[:2])) + [0, 0])[:2]
        return t, r.get("athletes", []), w + l
    out, gp = {}, {}
    with cf.ThreadPoolExecutor(6) as ex:
        for t, aths, n in ex.map(one, teams):
            gp[t["displayName"]] = n
            for a in aths:
                out[norm(a["displayName"])] = {"id": a["id"], "name": a["displayName"], "team": t["displayName"]}
    return out, gp


def gewertet(aid):
    d = get("https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/%s/gamelog" % aid)
    i = (d.get("labels") or []).index("MIN")
    heute = datetime.now()
    y = heute.year if heute.month >= 8 else heute.year - 1
    label = "%d-%02d Regular Season" % (y, (y + 1) % 100)   # nur die laufende Saison, nicht die letzte gespielte
    st = next((s for s in d.get("seasonTypes", []) if s.get("displayName") == label), None)
    mins = [int(float(e["stats"][i] or 0)) for c in (st or {}).get("categories", []) for e in c.get("events", []) if e.get("stats")]
    voll, knapp = sum(m >= 20 for m in mins), sum(15 <= m < 20 for m in mins)
    return {"gespielt": len(mins), "gewertet": voll + min(2, knapp), "unter20": len(mins) - voll}


def main():
    alt = json.load(open(CACHE, encoding="utf-8")) if os.path.exists(CACHE) else {}
    if alt.get("t", 0) > time.time() - 3 * 3600 and alt.get("out"):
        json.dump(alt["out"], open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
        print("65-Spiele-Regel: zwischengespeichert")
        return
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    namen = list(dict.fromkeys(cfg.get("verletzungen", {}).get("stars", []) + [k for k in cfg.get("stars", {}) if " " in k]))
    ros, gp = kader()
    stars = [ros[norm(n)] for n in namen if norm(n) in ros]   # nur NBA-Spieler (WNBA-Namen fallen hier heraus)
    stars = list({s["id"]: s for s in stars}.values())
    def one(s):
        try:
            return dict(s, **gewertet(s["id"]))
        except Exception:
            return None
    with cf.ThreadPoolExecutor(6) as ex:
        xs = [x for x in ex.map(one, stars) if x]
    out = []
    for x in xs:
        tg = gp.get(x["team"], 0)
        rest = max(0, SAISON - tg)
        verpasst = max(0, tg - x["gewertet"])          # nach Trades nicht ganz genau (Teamspiele des neuen Teams)
        spielraum = SAISON - MARKE - verpasst
        status = "erreicht" if x["gewertet"] >= MARKE else "raus" if x["gewertet"] + rest < MARKE else "knapp" if spielraum <= 5 else "ok"
        out.append({"name": x["name"], "team": x["team"], "gewertet": x["gewertet"], "gespielt": x["gespielt"], "unter20": x["unter20"],
                    "teamspiele": tg, "verpasst": verpasst, "spielraum": spielraum, "status": status})
    out.sort(key=lambda s: (s["spielraum"], s["name"]))
    res = {"stand": datetime.now(ZoneInfo("Europe/Berlin")).isoformat(timespec="minutes"), "marke": MARKE, "saison": SAISON,
           "teamspiele_max": max(gp.values() or [0]), "spieler": out}
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump({"t": time.time(), "out": res}, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(res, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("65-Spiele-Regel: %d Stars, %d raus, %d knapp" % (len(out), sum(s["status"] == "raus" for s in out), sum(s["status"] == "knapp" for s in out)))


if __name__ == "__main__":
    main()
