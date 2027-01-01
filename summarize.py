"""Kurze deutsche KI-Zusammenfassungen für die Newsvorschläge.

Läuft über das Claude-Abo (CLAUDE_CODE_OAUTH_TOKEN) oder die Claude API (ANTHROPIC_API_KEY), siehe llm.py.
Jedes Thema wird nur einmal zusammengefasst; Ergebnisse liegen in .cache/summaries.json.
Alle neuen Themen eines Laufs gehen in einer einzigen Anfrage an Claude.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "summaries.json")
CACHE2 = os.path.join(HERE, ".cache", "summaries2.json")  # {id: {s: Zusammenfassung, t: KI-Titel, txt: mit Artikeltext}}

SYSTEM = """Du bist Redakteur bei basketball-world.news, einem deutschen Basketball-Portal.
Du bekommst Basketball-Meldungen als JSON: Schlagzeile(n) verschiedener Quellen, falls vorhanden Anrisstexte und den Anfang des Artikeltexts.
Liefere je Meldung:
- text: Zusammenfassung auf Deutsch in ein bis zwei Sätzen (höchstens 220 Zeichen), mit dem Kern der Nachricht aus dem Artikel.
- titel: präzise deutsche Schlagzeile (höchstens 90 Zeichen), die sagt, was wirklich passiert ist – konkret statt Clickbait,
  z. B. „Heat: Giannis Antetokounmpo fällt mit Zehenverletzung gegen die Knicks aus“ statt „The Heat have listed Giannis Antetokounmpo (left toe …“.
Regeln:
- Nur Fakten verwenden, die in den gelieferten Texten stehen. Nichts ergänzen, nichts vermuten.
- Wenn nur eine Schlagzeile vorliegt, formuliere sie sachlich aus und erfinde keine Details.
- Englische Quellen ins Deutsche übertragen; Namen von Spielern und Teams unverändert lassen.
- Wenn ein deutscher Spieler oder Klub vorkommt, ihn nennen.
- Kein Clickbait, keine Wertungen, keine Anrede.
- Titel und Zusammenfassung nennen den EIGENEN neuen Aspekt des Artikels, nicht die bekannte Vorgeschichte. Ist ein Ereignis
  (Trade, Verletzung, Vertrag) nur Anlass oder Hintergrund, steht es höchstens als Bezug im Titel, nie als Hauptnachricht:
  „Michael Porter Jr. trade shows Orlando Magic won't move Paolo Banchero, Franz Wagner“ -> „Magic: Trotz Porter-Trade bleiben
  Banchero und Wagner unantastbar“ (nicht „Nets und Pelicans besiegeln Tausch …“); „Pelicans' next plan on Zion Williamson
  revealed after Trey Murphy III trade“ -> „Pelicans: Das ist der Plan mit Zion Williamson nach dem Murphy-Trade“.
- Maßgeblich ist, was die Originalschlagzeile nach vorn stellt, auch wenn der Artikeltext mit dem Spielergebnis beginnt: Lob, Zitat oder
  Reaktion bleibt Lob, Zitat oder Reaktion („Cooper Flagg Has 'Most Impressive Play I've Seen All Year,' Says Heat HC“ -> „Heat-Coach
  Spoelstra über Flagg: ‚Beeindruckendster Spielzug des Jahres‘“, nicht „Flagg: 39 Punkte beim Sieg gegen Miami“), ein Rekord bleibt der Rekord.
- Überblick über eine NBA-Nacht oder Sammelmeldung („Notes“, „And-Ones“, „Roundup“): im Titel als Überblick kenntlich machen und die
  wichtigsten zwei bis drei Namen nennen, deutsche Spieler zuerst – nicht nur eine der Nachrichten herausgreifen. Nur Inhalte dieser
  einen Meldung verwenden, nie etwas aus anderen Meldungen der Eingabe. Ein Artikel über eine Auswahl von Spielern ist kein Überblick.
- Einordnungen, Meinungen und Gerüchte als solche kennzeichnen („laut Insider“, „könnte“, „Einschätzung“), nie als Tatsache formulieren."""

SCHEMA = {
    "type": "object",
    "properties": {"summaries": {"type": "array", "items": {
        "type": "object", "properties": {"id": {"type": "string"}, "text": {"type": "string"}, "titel": {"type": "string"}},
        "required": ["id", "text", "titel"], "additionalProperties": False}}},
    "required": ["summaries"], "additionalProperties": False,
}


def add_summaries(items, limit=60):
    """Ergänzt item['summary'] und item['aiTitle']. Themen mit Artikeltext werden neu bearbeitet, wenn ihr
    gespeicherter Eintrag noch ohne Text entstand. Gibt eine kurze Statusmeldung zurück."""
    try:
        cache = json.load(open(CACHE2, encoding="utf-8"))
    except Exception:
        cache = {}
    try:
        old = json.load(open(CACHE, encoding="utf-8"))  # alte Zusammenfassungen (nur Text) als Rückfall
    except Exception:
        old = {}
    def apply(x):
        c = cache.get(x["id"])
        if c:
            x["summary"] = c["s"]
            if c.get("t"): x["aiTitle"] = c["t"]
        elif x["id"] in old:
            x["summary"] = old[x["id"]]
    for x in items:
        apply(x)
    # v2: Titel nennen den eigenen Aspekt statt der Vorgeschichte – ältere Einträge werden nach und nach neu erstellt
    need = lambda x: x["id"] not in cache or cache[x["id"]].get("v") != 2 or (x.get("_text") and not cache[x["id"]].get("txt"))
    todo = [x for x in items if need(x)][:limit]
    if not todo:
        return {"neu": 0}
    import llm
    if not llm.available():
        return {"neu": 0, "hinweis": "kein Claude-Zugang (CLAUDE_CODE_OAUTH_TOKEN oder ANTHROPIC_API_KEY) hinterlegt"}
    payload = [{"id": x["id"],
                "schlagzeilen": [s["title"] + " (" + s["name"] + ")" for s in x["sources"][:5]],
                "anriss": " ".join(filter(None, [x.get("desc", ""), x.get("articleDesc", "")]))[:600],
                "artikel": x.get("_text", "")[:1500]}
               for x in todo]
    try:
        data = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA, model=llm.MODEL_LIGHT)
    except Exception as e:
        return {"neu": 0, "fehler": str(e)[:120], "via": llm.via()}
    got = {s["id"]: s for s in data.get("summaries", []) if s.get("text", "").strip()}
    for x in todo:
        g = got.get(x["id"])
        if g:
            cache[x["id"]] = {"s": g["text"].strip(), "t": g.get("titel", "").strip()[:120], "txt": bool(x.get("_text")), "v": 2}
            apply(x)
    os.makedirs(os.path.dirname(CACHE2), exist_ok=True)
    json.dump(dict(list(cache.items())[-4000:]), open(CACHE2, "w", encoding="utf-8"), ensure_ascii=False)
    return {"neu": len(got), "mit_artikeltext": sum(1 for x in todo if x.get("_text")), "via": llm.via()}
