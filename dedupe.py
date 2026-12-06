"""Doppelte Themen zusammenführen, die die Wortähnlichkeit nicht erkennt.

Beispiel: „Curry returns to practice ahead of expected Monday return“ und „NBA, Stephen Curry set to return
Monday against New Orleans“ sind dieselbe Geschichte, teilen aber kaum Wörter.
Sobald neue Themen auftauchen, prüft Claude (Abo oder API, siehe llm.py) alle aktuellen Schlagzeilen und nennt
Gruppen, die über dasselbe Ereignis berichten. Die Gruppen werden in .cache/dupes.json gemerkt und bei jedem Lauf
angewendet; ohne neue Themen entsteht keine Anfrage.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "dupes.json")

SYSTEM = """Du prüfst die Themenliste eines Basketball-Newsradars auf Doppelungen.
Du bekommst Themen mit id und Schlagzeilen. Finde Gruppen von Themen, die über DASSELBE Ereignis oder dieselbe Nachricht berichten
(z. B. dieselbe Verletzungsmeldung, derselbe Trade, dasselbe Zitat, dieselbe Rückkehr eines Spielers).
Nicht zusammenfassen: verschiedene Nachrichten über denselben Spieler oder dasselbe Team (z. B. Curry-Verletzung und Curry-Spotify-Liste,
Banchero-Trade-Idee und Banchero-Verletzung), verschiedene Spiele, allgemeine Analysen gegenüber konkreten Meldungen.
Gib nur Gruppen mit mindestens zwei ids zurück. Im Zweifel nicht zusammenfassen."""

SCHEMA = {
    "type": "object",
    "properties": {"groups": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}},
    "required": ["groups"], "additionalProperties": False,
}


def _load():
    try:
        return json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        return {"seen": [], "groups": []}


def merge(out, rescore):
    """Fasst doppelte Themen in `out` zusammen. rescore(item, n_sources) berechnet Score und Stufe neu."""
    db = _load()
    ids = [x["id"] for x in out[:140]]
    new = [i for i in ids if i not in set(db["seen"])]
    status = {"neu": len(new)}
    if new:
        import llm
        if llm.available():
            payload = [{"id": x["id"], "schlagzeilen": [x["title"]] + [s["title"] for s in x["sources"] if s["title"] != x["title"]][:2]}
                       for x in out[:140]]
            try:
                data = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA)
                known = set(ids)
                groups = [[i for i in g if i in known] for g in data.get("groups", [])]
                groups = [g for g in groups if len(g) >= 2]
                db["groups"] = (db["groups"] + groups)[-1500:]
                db["seen"] = (db["seen"] + new)[-4000:]
                status["gruppen"] = len(groups)
            except Exception as e:
                status["fehler"] = str(e)[:120]
        else:
            status["hinweis"] = "kein Claude-Zugang"
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(db, open(CACHE, "w", encoding="utf-8"))
    # Gruppen anwenden (auch über Läufe hinweg: zwei ids derselben gespeicherten Gruppe gehören zusammen)
    parent = {}
    def find(a):
        while parent.get(a, a) != a:
            a = parent[a]
        return a
    for g in db["groups"]:
        for i in g[1:]:
            ra, rb = find(g[0]), find(i)
            if ra != rb:
                parent[rb] = ra
    by_root = {}
    for x in out:
        by_root.setdefault(find(x["id"]), []).append(x)
    merged, dropped = [], 0
    for items in by_root.values():
        lead = max(items, key=lambda x: x["score"])
        for x in items:
            if x is lead:
                continue
            links = {s["link"] for s in lead["sources"]}
            lead["sources"] += [s for s in x["sources"] if s["link"] not in links]
            lead["german"] = sorted(set(lead["german"]) | set(x["german"]))
            if not lead.get("covered") and x.get("covered"):
                lead["covered"] = x["covered"]
            dropped += 1
        if len(items) > 1:
            lead["sources"] = sorted(lead["sources"], key=lambda s: s["time"], reverse=True)[:8]
            rescore(lead, len({s["name"] for s in lead["sources"]}))
        merged.append(lead)
    merged.sort(key=lambda x: -x["score"])
    status["zusammengefuehrt"] = dropped
    return merged, status
