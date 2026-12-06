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


COVER_CACHE = os.path.join(HERE, ".cache", "coverage_checks.json")
COVER_SYSTEM = """Du prüfst, ob basketball-world.news eine Nachricht bereits selbst umgesetzt hat.
Du bekommst Paare aus einem Radar-Thema (meist englische Schlagzeilen) und einem Artikel von basketball-world.news (deutsch).
Antworte je Paar mit true nur, wenn der deutsche Artikel dieselbe Nachricht behandelt (dasselbe Ereignis, dieselbe Aussage, derselbe Transfer).
Derselbe Spieler oder dasselbe Team allein reicht nicht: Curry-Rückkehr gegen die Pelicans ist NICHT dasselbe wie eine Anekdote über Currys Sohn."""
COVER_SCHEMA = {"type": "object", "properties": {"checks": {"type": "array", "items": {
    "type": "object", "properties": {"key": {"type": "string"}, "same": {"type": "boolean"}},
    "required": ["key", "same"], "additionalProperties": False}}}, "required": ["checks"], "additionalProperties": False}


def verify_coverage(out, uncover):
    """Lässt Claude jede vermutete Umsetzung bestätigen; falsche Treffer werden mit uncover(item) zurückgenommen."""
    try:
        cache = json.load(open(COVER_CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    cands = [x for x in out if x.get("covered")]
    key = lambda x: x["id"] + "|" + x["covered"]["url"]
    todo = [x for x in cands if key(x) not in cache]
    status = {"geprueft": len(todo)}
    if todo:
        import llm
        if not llm.available():
            return {"hinweis": "kein Claude-Zugang, Wortvergleich gilt"}
        payload = [{"key": key(x), "radar": [x["title"]] + [s["title"] for s in x["sources"][:2] if s["title"] != x["title"]],
                    "unser_artikel": x["covered"]["title"]} for x in todo]
        try:
            data = llm.ask_json(COVER_SYSTEM, json.dumps(payload, ensure_ascii=False), COVER_SCHEMA)
            for c in data.get("checks", []):
                cache[c["key"]] = bool(c["same"])
        except Exception as e:
            status["fehler"] = str(e)[:120]
        os.makedirs(os.path.dirname(COVER_CACHE), exist_ok=True)
        json.dump(dict(list(cache.items())[-5000:]), open(COVER_CACHE, "w", encoding="utf-8"))
    wrong = 0
    for x in cands:
        if cache.get(key(x)) is False:
            uncover(x); wrong += 1
    status["verworfen"] = wrong
    return status
