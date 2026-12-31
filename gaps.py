"""Lücken-Analyse: Welche eigenen Artikel von basketball-world.news hatte das Radar gar nicht oder nur weit unten?

Läuft einmal täglich ab 6 Uhr (erster Lauf des Tages nach newsradar.py) mit Claude. Claude ordnet jede eigene
Schlagzeile der letzten 30 Stunden dem passenden Radar-Thema zu (oder keinem) und leitet daraus ab:
- missed: echte Lücken (ohne eigene Formate wie BBL-Spielberichte, Ergebnisübersichten, Rankings)
- hints: kurze Hinweise, welche Quellen oder Themenfelder fehlen
- neue Google-News-Suchanfragen (höchstens 3 pro Tag, insgesamt höchstens 25; älteste fliegen raus)
- neue deutsche Namen (nur wenn sie in einer verpassten Schlagzeile stehen)
newsradar.py liest data/gaps.json und nutzt Suchanfragen und Namen ab dem nächsten Lauf.
Sofort auslösen: python gaps.py --jetzt
"""
import json, os, re, sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "gaps.json")

SYSTEM = """Du prüfst für basketball-world.news (deutsches Basketball-Portal), wie gut ein Newsradar die Themen findet, die die Redaktion tatsächlich bringt.
Du bekommst die eigenen Schlagzeilen der Redaktion (deutsch) und die aktuellen Radar-Themen (meist englische oder deutsche Originaltitel, mit Score 0-100).
1. zuordnung: Ordne JEDE eigene Schlagzeile dem Radar-Thema zu, das dieselbe Nachricht behandelt (Index aus der Radar-Liste), oder -1, wenn das Radar sie nicht hatte.
   Gleiche Nachricht heißt: gleiches Ereignis bzw. gleiche Information, nicht nur gleicher Spieler.
   eigenformat = true für Artikel, die die Redaktion ohnehin selbst produziert und für die kein Radar nötig ist:
   Spielberichte und Vorschauen zu einzelnen Spielen (alle Wettbewerbe), Ergebnis- und Tabellenübersichten, Jahresrückblicke, Rankings, Re-Drafts, Slideshows, Features, Kommentare, TV-Hinweise.
2. hinweise: 1 bis 4 kurze deutsche Sätze, welche Quellen oder Themenfelder dem Radar offenbar fehlen (konkret, belegt durch verpasste Schlagzeilen).
   Wenn kaum etwas fehlt, sag das.
3. suchanfragen: höchstens 3 neue Google-News-Suchanfragen, die verpasste Themen künftig finden würden. Format wie die vorhandenen,
   z. B. "\\"Johannes Voigtmann\\" when:3d" oder "site:example.com basketball when:2d"; lang = "de" oder "en". Keine Dubletten zu den vorhandenen.
4. namen: deutsche Spieler, Trainer oder Funktionäre aus verpassten Schlagzeilen, die das Radar noch nicht kennt (Liste bekannter Namen liegt bei),
   mit gewicht 15 (Randfigur) bis 35 (Nationalspieler/NBA-Spieler). Nur Namen, die wörtlich in einer verpassten Schlagzeile stehen."""

SCHEMA = {"type": "object", "properties": {
    "zuordnung": {"type": "array", "items": {"type": "object", "properties": {
        "nr": {"type": "integer"}, "radar": {"type": "integer"}, "eigenformat": {"type": "boolean"}},
        "required": ["nr", "radar", "eigenformat"], "additionalProperties": False}},
    "hinweise": {"type": "array", "items": {"type": "string"}},
    "suchanfragen": {"type": "array", "items": {"type": "object", "properties": {
        "q": {"type": "string"}, "lang": {"type": "string", "enum": ["de", "en"]}}, "required": ["q", "lang"], "additionalProperties": False}},
    "namen": {"type": "array", "items": {"type": "object", "properties": {
        "name": {"type": "string"}, "gewicht": {"type": "integer"}}, "required": ["name", "gewicht"], "additionalProperties": False}}},
    "required": ["zuordnung", "hinweise", "suchanfragen", "namen"], "additionalProperties": False}


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def run(force=False):
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    today = now.date().isoformat()
    g = load(PATH, {})
    if not force and (g.get("day") == today or now.hour < 6):
        print("Lücken-Analyse: zuletzt", g.get("day")); return
    import llm
    if not llm.available():
        print("kein Claude-Zugang, Lücken-Analyse übersprungen"); return
    cfg = load(os.path.join(HERE, "config.json"), {})
    feed = load(os.path.join(HERE, "site", "feed.json"), {})
    radar = [{"i": i, "titel": x["title"], "de": x.get("aiTitle", ""), "score": x["score"]} for i, x in enumerate(feed.get("items", []))]
    cut = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
    own = [h for h in load(os.path.join(HERE, "data", "bbw_headlines.json"), []) if h["time"] >= cut]
    if not own or not radar:
        print("keine Daten für die Lücken-Analyse"); return
    queries = [q["q"] for q in cfg.get("google_news", [])] + [q["q"] for q in g.get("queries", [])]
    people = set(cfg.get("german_people", {})) | set(g.get("people", {}))
    payload = {"eigene_schlagzeilen": [{"nr": i, "titel": h["title"]} for i, h in enumerate(own)], "radar_themen": radar,
               "vorhandene_suchanfragen": queries, "bekannte_namen": sorted(people)}
    data = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA)
    missed, low, hit, eigen = [], [], 0, 0
    for z in data.get("zuordnung", []):
        if not 0 <= z.get("nr", -1) < len(own):
            continue
        h = own[z["nr"]]
        if z.get("eigenformat"):
            eigen += 1; continue
        r = radar[z["radar"]] if 0 <= z.get("radar", -1) < len(radar) else None
        if r is None:
            missed.append({"title": h["title"], "url": h["url"]})
        elif r["score"] < 40:
            low.append({"title": h["title"], "url": h["url"], "radar": r["titel"], "score": r["score"]})
        else:
            hit += 1
    gap_text = " ".join(m["title"] for m in missed + low)
    added_q = []
    for q in data.get("suchanfragen", [])[:3]:
        qq = str(q.get("q", "")).strip()[:120]
        if qq and qq not in queries and q.get("lang") in ("de", "en"):
            added_q.append({"q": qq, "lang": q["lang"], "day": today})
    added_p = {}
    for p in data.get("namen", []):
        n = str(p.get("name", "")).strip()
        if n and n not in people and re.search(r"\b" + re.escape(n) + r"\b", gap_text) and len(n) >= 4:
            added_p[n] = max(15, min(35, int(p.get("gewicht", 20))))
    g = {"day": today, "at": now.isoformat(timespec="minutes"),
         "stats": {"eigene": len(own), "getroffen": hit, "weit_unten": len(low), "verpasst": len(missed), "eigenformat": eigen},
         "missed": (missed + low)[:30], "hints": [str(x)[:240] for x in data.get("hinweise", [])][:4],
         "added": {"queries": [q["q"] for q in added_q], "people": added_p},
         "queries": (g.get("queries", []) + added_q)[-25:], "people": {**g.get("people", {}), **added_p},
         "history": ([h for h in g.get("history", []) if h["day"] != today] + [{"day": today, "eigene": len(own), "getroffen": hit,
                      "weit_unten": len(low), "verpasst": len(missed), "eigenformat": eigen}])[-60:]}
    json.dump(g, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Lücken-Analyse:", g["stats"], "neue Suchanfragen:", g["added"]["queries"], "neue Namen:", list(added_p))


if __name__ == "__main__":
    try:
        run(force="--jetzt" in sys.argv)
    except Exception as e:
        print("Lücken-Analyse fehlgeschlagen:", e)
