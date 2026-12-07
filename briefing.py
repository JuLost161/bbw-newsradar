"""Morgen-Briefing: ab 6 Uhr (deutsche Zeit) eine feste Zusammenfassung der vergangenen Nacht (22 bis 6 Uhr).

Der erste Lauf nach 6 Uhr baut das Briefing aus der frischen site/feed.json und speichert es in data/briefing.json;
danach bleibt es für den Tag unverändert. Inhalt: ein Satz Zusammenfassung (Claude, falls verfügbar), die
Top-Themen, die in der Nacht aufgetaucht sind, die Spieler der Nacht, die Deutschen mit Spielen in der Nacht
und was heute im Ereignis-Kalender ansteht (site/ereignisse.json, wenn vorhanden).
Die Website zeigt es als Startbildschirm beim ersten Öffnen des Tages (site/briefing.json).
"""
import json, os, sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "briefing.json")
OUT = os.path.join(HERE, "site", "briefing.json")
FEED = os.path.join(HERE, "site", "feed.json")
BER = ZoneInfo("Europe/Berlin")
HOUR = 6

SYSTEM = """Du schreibst für die Redaktion von basketball-world.news den Einstieg ins Morgen-Briefing.
Fasse die Basketball-Nacht in genau einem deutschen Satz (höchstens 30 Wörter) zusammen: das Wichtigste zuerst,
deutsche Spieler bevorzugt. Nur Fakten aus der Eingabe, keine Wertungen, keine Floskeln."""
SCHEMA = {"type": "object", "properties": {"satz": {"type": "string"}}, "required": ["satz"], "additionalProperties": False}


def ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def ereignisse(today):
    """Heute im Ereignis-Kalender (site/ereignisse.json): die drei stärksten Einträge plus Zahl der überfälligen Slides (Themen-Reiter)."""
    try:
        raw = json.load(open(os.path.join(HERE, "site", "ereignisse.json"), encoding="utf-8"))
        ev = raw.get("ereignisse", [])
    except Exception:
        return None
    heute = [e for e in ev if e.get("datum") == today and not e.get("auto_done")]
    top = sorted([e for e in heute if e["typ"] != "Auffrischen"], key=lambda e: -e["score"])[:3]
    return {"top": [{"id": e["id"], "typ": e["typ"], "titel": e["titel"], "score": e["score"],
                     "slide": (e.get("slide") or {}).get("id"), "headline": e.get("headline")} for e in top],
            "auffrischen": len(raw.get("auffrischen", []))}


def build(force=False):
    now = datetime.now(BER)
    try:
        old = json.load(open(PATH, encoding="utf-8"))
    except Exception:
        old = {}
    today = now.date().isoformat()
    # nur zwischen 6 und 12 Uhr bauen (später am Tag wäre es kein Morgen-Briefing mehr)
    if not force and (not HOUR <= now.hour < 12 or old.get("date") == today):
        return old, "unverändert"
    end = now.replace(hour=HOUR, minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=8)  # 22 Uhr am Vorabend
    d = json.load(open(FEED, encoding="utf-8"))
    gen = ts(d["generated"])
    night = lambda t: start <= t <= end

    themes = []
    for x in d.get("items", []):
        first = gen - timedelta(hours=x.get("firstSeenH", 0))
        if not night(first.astimezone(BER)):
            continue
        link = x["link"] if "news.google." not in x["link"] else next((s["link"] for s in x.get("sources", []) if "news.google." not in s.get("link", "")), x["link"])
        themes.append({"id": x["id"], "title": x.get("aiTitle") or x["title"], "score": x["score"], "tier": x["tier"], "source": x["source"],
                       "link": link, "breaking": x.get("breaking"), "covered": bool(x.get("covered"))})
    themes.sort(key=lambda t: -t["score"])
    themes = themes[:5]

    def line(l):
        return {k: l.get(k) for k in ("name", "team", "comp", "text", "tag", "opp", "won", "result", "link", "perf", "de")}
    in_night = lambda l: not l.get("dnp") and l.get("start") and night(ts(l["start"]).astimezone(BER))
    germans = sorted([l for l in d.get("germanLines", []) if in_night(l)], key=lambda l: -(l.get("perf") or 0))
    best = {}
    for l in [x for x in d.get("topLines", []) + d.get("germanLines", []) if in_night(x) and x.get("perf") is not None]:
        k = l["name"].lower()
        if k not in best or best[k]["perf"] < l["perf"]:
            best[k] = l
    stars = sorted([l for l in best.values() if l["perf"] >= 22], key=lambda l: -l["perf"])[:3]  # 22 = Schwelle der Top-Leistungen

    out = {"date": today, "built": now.isoformat(timespec="minutes"), "from": start.isoformat(timespec="minutes"),
           "to": end.isoformat(timespec="minutes"), "summary": "", "themes": themes,
           "stars": [line(l) for l in stars], "germans": [line(l) for l in germans[:10]], "ereignisse": ereignisse(today)}
    status = "neu"
    if themes or germans or stars:
        try:
            import llm
            if llm.available():
                payload = {"themen": [t["title"] for t in themes], "spieler_der_nacht": [l["name"] + ": " + l["text"] for l in stars],
                           "deutsche": [l["name"] + " (" + l["team"] + "): " + l["text"] + (" – Sieg" if l.get("won") else " – Niederlage" if l.get("won") is False else "") for l in germans[:8]]}
                out["summary"] = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA).get("satz", "")[:300]
        except Exception as e:
            status = "ohne Satz: " + str(e)[:80]
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    json.dump(out, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return out, status


if __name__ == "__main__":
    b, status = build(force="--jetzt" in sys.argv)
    if b:
        json.dump(b, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("Briefing", b.get("date"), status, len(b.get("themes", [])), "Themen,", len(b.get("germans", [])), "Deutsche")
