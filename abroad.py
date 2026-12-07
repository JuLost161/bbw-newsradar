"""Deutsche Basketball-Profis im Ausland automatisch verfolgen (Europa, G League, NCAA, WNBA …).

Einmal pro Woche (erster Lauf ab 6 Uhr, montags oder wenn die Liste fehlt) nennt Claude die deutschen Spielerinnen
und Spieler, die außerhalb Deutschlands spielen. Jeder Name wird über Google News geprüft (mindestens eine Meldung in
den letzten 30 Tagen, die den Nachnamen nennt); nur bestätigte Namen bleiben. newsradar.py nimmt sie als deutsche
Namen auf und sucht sie gebündelt (5 Namen je Suchanfrage). Ergebnis: data/abroad.json. Sofort: python abroad.py --jetzt
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "abroad.json")
MAX = 45

SYSTEM = """Du kennst den deutschen Basketball sehr gut. Nenne die deutschen Basketballerinnen und Basketballer (deutsche Staatsangehörigkeit
oder für den DBB spielberechtigt), die aktuell als Profis oder am College AUSSERHALB Deutschlands spielen und für eine deutsche
Basketball-Redaktion interessant sind: EuroLeague, EuroCup, BCL, starke europäische Ligen (Spanien, Italien, Frankreich, Türkei, Griechenland …),
G League, NCAA Division I (nur relevante Spieler), WNBA und Europas Frauen-Topligen. NICHT die NBA-Spieler (die sind schon bekannt).
Nenne ALLE, die dir einfallen, auch wenn sie in der mitgelieferten Liste bekannter Namen schon stehen (die Liste ist nur eine Gedächtnisstütze).
Höchstens 60 Namen, die relevantesten zuerst. club = letzter bekannter Verein nach deinem Wissen (leer lassen, wenn unsicher), liga = Wettbewerb.
gewicht: 30 = Nationalspieler/EuroLeague, 24 = solide Profis in starken Ligen oder G League, 18 = Talente/College/Randfiguren."""
SCHEMA = {"type": "object", "properties": {"spieler": {"type": "array", "items": {"type": "object", "properties": {
    "name": {"type": "string"}, "club": {"type": "string"}, "liga": {"type": "string"}, "gewicht": {"type": "integer"}},
    "required": ["name", "club", "liga", "gewicht"], "additionalProperties": False}}}, "required": ["spieler"], "additionalProperties": False}
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def seen_in_news(name):
    """Mindestens eine Google-News-Meldung der letzten 30 Tage mit dem vollen Namen (exakte Suche, erst deutsche, dann englische Ausgabe)."""
    ok = None
    for ed in ("hl=de&gl=DE&ceid=DE:de", "hl=en-US&gl=US&ceid=US:en"):
        url = "https://news.google.com/rss/search?q=" + urllib.parse.quote('"%s" when:30d' % name) + "&" + ed
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=15) as r:
                if "<item>" in r.read().decode("utf-8", "ignore"):
                    return True
            ok = False
        except Exception:
            pass
    return ok  # None = nicht prüfbar (gilt nicht als widerlegt)


def run(force=False):
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    week = "%d-W%02d" % now.isocalendar()[:2]
    a = load(PATH, {})
    if not force and len(a.get("players", [])) >= 15 and (a.get("week") == week or now.weekday() != 0 or now.hour < 6):
        print("Auslandsliste: Stand", a.get("week"), len(a.get("players", [])), "Namen"); return
    import llm
    if not llm.available():
        print("kein Claude-Zugang, Auslandsliste bleibt"); return
    cfg = load(os.path.join(HERE, "config.json"), {})
    data = llm.ask_json(SYSTEM, json.dumps({"bekannte_namen_gedaechtnisstuetze": sorted(cfg.get("german_people", {}))}, ensure_ascii=False), SCHEMA)
    out, dropped = [], []
    for p in data.get("spieler", [])[:60]:
        name = re.sub(r"\s+", " ", str(p.get("name", ""))).strip()
        if len(name.split()) < 2 or any(x["name"] == name for x in out):
            continue
        ok = seen_in_news(name)
        time.sleep(0.7)
        if ok is False:
            dropped.append(name); continue
        club = str(p.get("club", "")).strip()
        club = "" if re.search(r"unbekannt|unknown|\?", club, re.I) else club
        out.append({"name": name, "club": club[:60], "liga": str(p.get("liga", ""))[:40],
                    "gewicht": max(15, min(30, int(p.get("gewicht", 20))))})
        if len(out) >= MAX:
            break
    if len(out) < 5:
        print("Auslandsliste: zu wenige bestätigte Namen, alte Liste bleibt"); return
    json.dump({"week": week, "at": now.isoformat(timespec="minutes"), "players": out, "unbestaetigt": dropped},
              open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Auslandsliste:", len(out), "bestätigt,", len(dropped), "verworfen:", dropped[:10])


def queries(cfg_queries):
    """Gebündelte Google-News-Suchanfragen (5 Namen je Anfrage) für alle Namen, die noch keine eigene Suche haben."""
    names = [p["name"] for p in load(PATH, {}).get("players", []) if not any(p["name"] in q for q in cfg_queries)]
    return [{"q": " OR ".join('"%s"' % n for n in names[i:i + 5]) + " when:3d", "lang": "en", "q_score": 6}
            for i in range(0, len(names), 5)]


if __name__ == "__main__":
    try:
        run(force="--jetzt" in sys.argv)
    except Exception as e:
        print("Auslandsliste fehlgeschlagen:", e)
