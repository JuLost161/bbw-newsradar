"""O-Töne deutscher Spieler und Social-Tipp für Instagram.

Für die wichtigen Themen und alle Themen mit deutschem Bezug sucht Claude (llm.MODEL_FAST) in den Artikeltexten
(articles.py) die wichtigsten wörtlichen Zitate deutscher Spieler, Trainer und Funktionäre heraus und schätzt ein,
ob sich das Thema für Instagram eignet (Story mit Link-Sticker über /stories oder Feedpost über /feed).
Zitate werden nur übernommen, wenn sie wörtlich im Artikeltext stehen. Die Redaktion hat entschieden, dass diese
Zitate (ohne Längengrenze) auf die Seite dürfen; der übrige Artikeltext bleibt intern.
Jedes Thema wird einmal bearbeitet (Cache .cache/extras.json), erneut nur, wenn später ein Artikeltext dazukommt.
"""
import json, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "extras.json")
QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "–": "-", "—": "-", " ": " "})
WEGE = ["-", "Story", "Feedpost"]

SYSTEM = """Du arbeitest für basketball-world.news (deutsches Basketball-Portal) und bekommst Themen eines Newsradars als JSON:
Schlagzeile, Typ, deutsche Bezüge (Personen und Klubs), Stars und – falls vorhanden – den Anfang des Artikeltexts.
Liefere je Thema:
1. zitate: die wichtigsten WÖRTLICHEN Zitate deutscher Spieler, Spielerinnen, Trainer oder Funktionäre (z. B. Dennis Schröder,
   Franz und Moritz Wagner, Daniel Theis, Gordon Herbert, Alex Mumbrú) aus dem Artikeltext. Nur Aussagen, die die Person selbst
   gemacht hat und die im Text in Anführungszeichen stehen, Zeichen für Zeichen unverändert und vollständig (keine Kürzung,
   keine Zusammenfügung getrennter Stellen). Keine Zitate anderer Personen über sie. Höchstens drei, die aussagekräftigsten zuerst
   (Meinung, Emotion, Neuigkeit statt Floskel). Feld deutsch: deutsche Übersetzung, bei deutschen Zitaten leer. Ohne Artikeltext
   oder ohne solche Zitate: leere Liste.
2. social: Eignet sich das Thema für den Instagram-Kanal von basketball-world.news?
   "Feedpost" für Inhalte, die als Grafik für sich stehen: starkes Zitat eines bekannten oder deutschen Spielers, Rekord, Meilenstein,
   besondere Statistik, großes Ergebnis mit deutschem Bezug, offizieller Transfer eines Stars oder deutschen Spielers.
   "Story" für aktuelle Nachrichten, die mit Link-Sticker auf einen Artikel verweisen: Breaking, Trade, Verletzung eines Stars,
   virale Szene, Aufreger, Kurioses rund um bekannte Spieler.
   "-" für alles andere (Nischenthemen, Gerüchte ohne Substanz, Analysen, Meinungsstücke, Spielvorschauen, Randfiguren).
   Streng auswählen: nur Themen, die bei einem deutschen Basketball-Publikum auf Instagram wirklich ziehen.
   social_art: ein bis drei Wörter, was die Grafik zeigt (z. B. „Zitat“, „Rekord“, „Statistik“, „Ergebnis“, „Trade“, „Video-Szene“), bei "-" leer.
   social_grund: kurzer deutscher Halbsatz (höchstens 12 Wörter), bei "-" leer."""

SCHEMA = {"type": "object", "properties": {"themen": {"type": "array", "items": {"type": "object", "properties": {
    "id": {"type": "string"},
    "zitate": {"type": "array", "items": {"type": "object", "properties": {
        "wer": {"type": "string"}, "zitat": {"type": "string"}, "deutsch": {"type": "string"}},
        "required": ["wer", "zitat", "deutsch"], "additionalProperties": False}},
    "social": {"type": "string", "enum": WEGE}, "social_art": {"type": "string"}, "social_grund": {"type": "string"}},
    "required": ["id", "zitate", "social", "social_art", "social_grund"], "additionalProperties": False}}},
    "required": ["themen"], "additionalProperties": False}


def _norm(t):
    return re.sub(r"\s+", " ", (t or "").translate(QUOTES)).strip().lower()


def wortlich(zitat, text):
    """Steht das Zitat (ohne äußere Anführungszeichen) wörtlich im Artikeltext?"""
    z = _norm(zitat).strip(' "\'')
    return len(z) >= 12 and z in _norm(text)


def add(items, limit=60):
    """Ergänzt x['zitate'] und x['social'] (nur bei Story/Feedpost). Gibt einen Status zurück."""
    try:
        cache = json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    need = lambda x: x["id"] not in cache or (x.get("_text") and not cache[x["id"]].get("txt"))
    # deutsche Themen mit Artikeltext zuerst (O-Töne), dann die übrigen nach Score (Social-Tipp)
    todo = sorted([x for x in items if need(x)], key=lambda x: not (x.get("german") and x.get("_text")))[:limit]
    status = {"neu": len(todo)}
    if todo:
        import llm
        if not llm.available():
            status["hinweis"] = "kein Claude-Zugang"; todo = []
        for i in range(0, len(todo), 15):
            part = todo[i:i + 15]
            payload = [{"id": x["id"], "schlagzeile": x.get("aiTitle") or x["title"], "original": x["title"], "typ": x["type"],
                        "deutsch": x.get("german", []), "stars": x.get("stars", []), "artikel": x.get("_text", "")} for x in part]
            try:
                data = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA, model=llm.MODEL_FAST)
            except Exception as e:
                status["fehler"] = str(e)[:120]; break
            by = {x["id"]: x for x in part}
            for t in data.get("themen", []):
                x = by.get(t.get("id"))
                if not x: continue
                zs = [z for z in t.get("zitate", []) if wortlich(z.get("zitat", ""), x.get("_text", ""))][:3]
                status["verworfen"] = status.get("verworfen", 0) + len(t.get("zitate", [])) - len(zs)
                cache[x["id"]] = {"z": [{"wer": z["wer"].strip(), "zitat": z["zitat"].strip().strip('"„“”'), "deutsch": z.get("deutsch", "").strip()} for z in zs],
                                  "s": t["social"] if t.get("social") in WEGE else "-", "a": t.get("social_art", "")[:40],
                                  "g": t.get("social_grund", "")[:120], "txt": bool(x.get("_text"))}
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        json.dump(dict(list(cache.items())[-5000:]), open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    for x in items:
        c = cache.get(x["id"])
        if not c: continue
        if c["z"]:
            x["zitate"] = [{**z, "quelle": x["source"], "link": x["link"]} for z in c["z"]]
        if c["s"] != "-":
            x["social"] = {"weg": c["s"], "art": c["a"], "grund": c["g"]}
    status["zitate"] = sum(len(x.get("zitate") or []) for x in items)
    status["social"] = sum(1 for x in items if x.get("social"))
    return status
