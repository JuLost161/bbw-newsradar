"""Kurze deutsche KI-Zusammenfassungen für die Newsvorschläge (Claude API).

Läuft nur, wenn ANTHROPIC_API_KEY gesetzt ist (im GitHub-Repo als Secret).
Jedes Thema wird nur einmal zusammengefasst; Ergebnisse liegen in .cache/summaries.json.
Alle neuen Themen eines Laufs gehen in einer einzigen Anfrage an Claude.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "summaries.json")
MODEL = "claude-opus-5-5"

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
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return {"neu": 0, "hinweis": "kein ANTHROPIC_API_KEY gesetzt"}
    import anthropic

    payload = [{"id": x["id"],
                "schlagzeilen": [s["title"] + " (" + s["name"] + ")" for s in x["sources"][:5]],
                "anriss": " ".join(filter(None, [x.get("desc", ""), x.get("articleDesc", "")]))[:600]}
               for x in todo]
    client = anthropic.Anthropic()
    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=16000,
            system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        )
    except anthropic.RateLimitError:
        return {"neu": 0, "fehler": "Rate-Limit"}
    except anthropic.APIStatusError as e:
        return {"neu": 0, "fehler": "API %s" % e.status_code}
    except anthropic.APIConnectionError:
        return {"neu": 0, "fehler": "keine Verbindung"}
    if response.stop_reason != "end_turn":
        return {"neu": 0, "fehler": "Abbruch: %s" % response.stop_reason}
    text = next(b.text for b in response.content if b.type == "text")
    got = {s["id"]: s["text"].strip() for s in json.loads(text)["summaries"] if s["text"].strip()}
    for x in todo:
        if x["id"] in got:
            x["summary"] = cache[x["id"]] = got[x["id"]]
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(dict(list(cache.items())[-4000:]), open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    return {"neu": len(got)}
