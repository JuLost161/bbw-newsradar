"""Leitet aus den Redaktionskommentaren Bewertungsregeln ab (data/rules.json).

Beispiel: Kommentar „wenig relevant, weil bei den Nets primär Moritz Wagner relevant ist“ ->
Regel {"if": ["ger:Nets"], "unless": ["ger:Moritz Wagner"], "points": -8, "reason": "..."}.

Läuft automatisch, wenn ein Claude-Zugang hinterlegt ist (siehe llm.py). Ohne Zugang bleiben
neue Kommentare in data/rules_pending.json liegen und können per Hand oder im Chat mit Claude
in Regeln übersetzt werden. Vorhandene Regeln wirken in jedem Fall.
"""
import json, os
import feedback

HERE = os.path.dirname(os.path.abspath(__file__))
RULES = feedback.RULES
PENDING = os.path.join(HERE, "data", "rules_pending.json")

SYSTEM = """Du pflegst den Bewertungsalgorithmus eines Newsradars für basketball-world.news (deutsches Basketball-Portal).
Jedes Thema hat Merkmale: comp:<Wettbewerb>, type:<Nachrichtentyp>, src:<Quelle>, ger:<deutscher Spieler/Klub/Team mit Deutschland-Bezug>, star:<Star>.
Zusätzlich kann eine Bedingung title:<Wort> prüfen, ob ein Wort in der Schlagzeile steht.
Die Redaktion benotet Themen (1 = sehr relevant, 6 = überhaupt nicht relevant) und begründet das manchmal in Kommentaren.
Deine Aufgabe: Leite aus den neuen Kommentaren allgemeine Regeln ab, die künftige ähnliche Themen besser bewerten.
Eine Regel: if = Liste von Bedingungen, die alle zutreffen müssen; unless = Liste, von denen keine zutreffen darf; points = Punkte von -20 bis +20; reason = kurze deutsche Begründung.
Regeln:
- Nur ableiten, was der Kommentar wirklich hergibt. Kommentare ohne verallgemeinerbare Aussage ignorieren.
- Bestehende Regeln behalten, außer ein neuer Kommentar widerspricht ihnen; dann anpassen oder entfernen.
- Merkmale möglichst aus den mitgelieferten Themen übernehmen (exakte Schreibweise).
- Gib die vollständige neue Regelliste zurück (alte und neue)."""

SCHEMA = {
    "type": "object",
    "properties": {"rules": {"type": "array", "items": {
        "type": "object",
        "properties": {"if": {"type": "array", "items": {"type": "string"}},
                       "unless": {"type": "array", "items": {"type": "string"}},
                       "points": {"type": "number"}, "reason": {"type": "string"}},
        "required": ["if", "unless", "points", "reason"], "additionalProperties": False}}},
    "required": ["rules"], "additionalProperties": False,
}


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def run():
    rules = load(RULES, [])
    done = load(PENDING, {"processed": 0})
    new = [e for e in feedback.latest().values() if e["comment"] and e["ct"] > done.get("processed", 0)]
    if not new:
        print("keine neuen Kommentare"); return
    import llm
    pending = [{"title": e["title"], "grade": e["grade"], "comment": e["comment"], "features": e["feat"]} for e in new]
    if not llm.available():
        done["open"] = pending
        json.dump(done, open(PENDING, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(len(new), "Kommentare warten auf Auswertung (kein Claude-Zugang)"); return
    data = llm.ask_json(SYSTEM, json.dumps({"bestehende_regeln": rules, "neue_kommentare": pending}, ensure_ascii=False), SCHEMA)
    out = []
    for r in data.get("rules", [])[:60]:
        if r.get("if") and r.get("reason"):
            out.append({"if": [str(c)[:80] for c in r["if"]][:5], "unless": [str(c)[:80] for c in r.get("unless", [])][:5],
                        "points": max(-20, min(20, float(r.get("points", 0)))), "reason": str(r["reason"])[:160], "kind": "news"})
    json.dump(out, open(RULES, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"processed": max(e["ct"] for e in new), "open": []}, open(PENDING, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(len(new), "Kommentare ausgewertet,", len(out), "Regeln aktiv")


if __name__ == "__main__":
    try:
        run()
    except Exception as e:
        print("Regelableitung fehlgeschlagen:", e)
