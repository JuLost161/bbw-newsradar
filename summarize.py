"""Kurze deutsche KI-Zusammenfassungen für die Newsvorschläge.

Läuft über das Claude-Abo (CLAUDE_CODE_OAUTH_TOKEN) oder die Claude API (ANTHROPIC_API_KEY), siehe llm.py.
Jedes Thema wird nur einmal zusammengefasst; Ergebnisse liegen in .cache/summaries.json.
Alle neuen Themen eines Laufs gehen in einer einzigen Anfrage an Claude.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "summaries.json")

SYSTEM = """Du bist Redakteur bei basketball-world.news, einem deutschen Basketball-Portal.
Du bekommst Basketball-Meldungen als JSON: Schlagzeile(n) verschiedener Quellen und, falls vorhanden, Anrisstexte.
Schreibe zu jeder Meldung eine Zusammenfassung auf Deutsch in ein bis zwei Sätzen (höchstens 220 Zeichen).
Regeln:
- Nur Fakten verwenden, die in den gelieferten Texten stehen. Nichts ergänzen, nichts vermuten.
- Wenn nur eine Schlagzeile vorliegt, formuliere sie als sachlichen deutschen Satz aus und erfinde keine Details.
- Englische Quellen ins Deutsche übertragen; Namen von Spielern und Teams unverändert lassen.
- Wenn ein deutscher Spieler oder Klub vorkommt, ihn nennen.
- Kein Clickbait, keine Wertungen, keine Anrede."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summaries": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                "required": ["id", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["summaries"],
    "additionalProperties": False,
}


def add_summaries(items, limit=60):
    """Ergänzt item['summary']; gibt eine kurze Statusmeldung zurück."""
    try:
        cache = json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    for x in items:
        if x["id"] in cache:
            x["summary"] = cache[x["id"]]
    todo = [x for x in items if x["id"] not in cache][:limit]
    if not todo:
        return {"neu": 0}
    import llm
    if not llm.available():
        return {"neu": 0, "hinweis": "kein Claude-Zugang (CLAUDE_CODE_OAUTH_TOKEN oder ANTHROPIC_API_KEY) hinterlegt"}
    payload = [{"id": x["id"],
                "schlagzeilen": [s["title"] + " (" + s["name"] + ")" for s in x["sources"][:5]],
                "anriss": " ".join(filter(None, [x.get("desc", ""), x.get("articleDesc", "")]))[:600]}
               for x in todo]
    try:
        data = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA)
    except Exception as e:
        return {"neu": 0, "fehler": str(e)[:120], "via": llm.via()}
    got = {s["id"]: s["text"].strip() for s in data.get("summaries", []) if s.get("text", "").strip()}
    for x in todo:
        if x["id"] in got:
            x["summary"] = cache[x["id"]] = got[x["id"]]
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(dict(list(cache.items())[-4000:]), open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    return {"neu": len(got), "via": llm.via()}
