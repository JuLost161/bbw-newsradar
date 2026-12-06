"""Leitet aus den Redaktionskommentaren Bewertungsregeln ab (data/rules.json).

Beispiel: Kommentar „wenig relevant, weil bei den Nets primär Moritz Wagner relevant ist“ ->
Regel {"if": ["ger:Nets"], "unless": ["ger:Moritz Wagner"], "points": -8, "reason": "..."}.

Läuft einmal täglich ab 5 Uhr (erster GitHub-Lauf des Tages) mit dem Claude-Zugang aus llm.py und wertet
dann alle Signale gebündelt aus: Kommentare, Noten, umgesetzte Themen (data/coverage.json) und die
BBW-Schlagzeilen der letzten 14 Tage (data/bbw_headlines.json). Sofort auslösen: python rules.py --jetzt
"""
import json, os, sys
import feedback

HERE = os.path.dirname(os.path.abspath(__file__))
RULES = feedback.RULES
PENDING = os.path.join(HERE, "data", "rules_pending.json")
INSIGHTS = os.path.join(HERE, "data", "insights.json")  # Verlauf der Tagesanalysen für die Website (KI-Erkenntnisse)

SYSTEM = """Du pflegst den Bewertungsalgorithmus eines Newsradars für basketball-world.news (deutsches Basketball-Portal).
Jedes Thema hat Merkmale: comp:<Wettbewerb>, type:<Nachrichtentyp>, src:<Quelle>, ger:<deutscher Spieler/Klub/Team mit Deutschland-Bezug>, star:<Star>.
Zusätzlich kann eine Bedingung title:<Wort> prüfen, ob ein Wort in der Schlagzeile steht.
Die Redaktion benotet Themen (1 = sehr relevant, 6 = überhaupt nicht relevant) und begründet das manchmal in Kommentaren.
Einmal am Tag bekommst du gebündelt: alle Kommentare mit Noten, Noten ohne Kommentar, die Radar-Themen, die die Redaktion tatsächlich umgesetzt hat, und die eigenen Schlagzeilen von basketball-world.news der letzten 14 Tage.
Deine Aufgabe: Erkenne Muster über alle diese Signale hinweg und leite daraus allgemeine Regeln ab, die künftige ähnliche Themen besser bewerten.
Umgesetzte Themen und eigene Schlagzeilen zeigen, was die Redaktion wirklich aufgreift. Nicht umgesetzte Themen sind KEIN Zeichen fehlender Relevanz (oft fehlt nur Zeit).
Eine Regel: if = Liste von Bedingungen, die alle zutreffen müssen; unless = Liste, von denen keine zutreffen darf; points = Punkte von -20 bis +20; reason = kurze deutsche Begründung.
Regeln:
- Nur ableiten, was die Daten wirklich hergeben. Einzelfälle ohne verallgemeinerbare Aussage ignorieren; lieber wenige, gut belegte Regeln.
- Ausdrückliche Kommentare der Redaktion wiegen schwerer als Muster aus Schlagzeilen.
- Bestehende Regeln behalten, außer ein neuer Kommentar widerspricht ihnen; dann anpassen oder entfernen.
- Merkmale möglichst aus den mitgelieferten Themen übernehmen (exakte Schreibweise).
- Gib die vollständige neue Regelliste zurück (alte und neue).
Zusätzlich: erkenntnisse = 2 bis 5 kurze deutsche Sätze für die Redaktion, was die heutige Auswertung über ihre Vorlieben zeigt
(z. B. „Highlight-Videos werden durchweg schlecht benotet“). Konkret, belegt durch die Daten, ohne Technik-Begriffe."""

SCHEMA = {
    "type": "object",
    "properties": {"rules": {"type": "array", "items": {
        "type": "object",
        "properties": {"if": {"type": "array", "items": {"type": "string"}},
                       "unless": {"type": "array", "items": {"type": "string"}},
                       "points": {"type": "number"}, "reason": {"type": "string"}},
        "required": ["if", "unless", "points", "reason"], "additionalProperties": False}},
        "erkenntnisse": {"type": "array", "items": {"type": "string"}}},
    "required": ["rules", "erkenntnisse"], "additionalProperties": False,
}


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def run(force=False):
    """Einmal am Tag (ab 5 Uhr deutscher Zeit, erster Lauf des Tages) werden ALLE Kommentare, Noten und die
    tatsächlich umgesetzten Themen gebündelt ausgewertet und die Regelliste neu aufgebaut."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    today = now.date().isoformat()
    rules = load(RULES, [])
    done = load(PENDING, {})
    if not force and (done.get("day") == today or now.hour < 5):
        print("Regelanalyse läuft einmal täglich ab 5 Uhr, zuletzt:", done.get("day")); return
    state = feedback.latest()
    comments = [{"title": e["title"], "grade": e["grade"], "comment": e["comment"], "features": e["feat"]}
                for e in state.values() if e["comment"]]
    grades = [{"title": e["title"], "grade": e["grade"], "features": e["feat"]} for e in state.values() if e["grade"] and not e["comment"]]
    cov = load(os.path.join(HERE, "data", "coverage.json"), [])[-150:]
    covered = [{"radar": c["title"], "unser_artikel": c["bbw"], "features": c["feat"]} for c in cov]
    headlines = [h["title"] for h in load(os.path.join(HERE, "data", "bbw_headlines.json"), [])][-200:]
    if not (comments or grades or covered):
        print("noch keine Daten"); return
    import llm
    if not llm.available():
        done.update({"open": comments}); json.dump(done, open(PENDING, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("kein Claude-Zugang, Analyse wartet"); return
    payload = {"bestehende_regeln": rules, "kommentare": comments, "noten_ohne_kommentar": grades[-150:],
               "von_uns_umgesetzte_radar_themen": covered, "unsere_schlagzeilen_14_tage": headlines}
    data = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA)
    out = []
    for r in data.get("rules", [])[:60]:
        if r.get("if") and r.get("reason"):
            out.append({"if": [str(c)[:80] for c in r["if"]][:5], "unless": [str(c)[:80] for c in r.get("unless", [])][:5],
                        "points": max(-20, min(20, float(r.get("points", 0)))), "reason": str(r["reason"])[:160], "kind": "news"})
    json.dump(out, open(RULES, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # Was hat sich gegenüber gestern geändert? (Regeln gleich, wenn Bedingungen gleich sind)
    key = lambda r: (tuple(sorted(r["if"])), tuple(sorted(r.get("unless", []))))
    old = {key(r): r for r in rules}
    new = {key(r): r for r in out}
    brief = lambda r: {"points": r["points"], "reason": r["reason"]}
    hist = load(INSIGHTS, [])
    hist = [h for h in hist if h.get("day") != today] + [{
        "day": today, "at": now.isoformat(timespec="minutes"), "comments": len(comments), "grades": len(grades), "covered": len(covered),
        "findings": [str(x)[:220] for x in data.get("erkenntnisse", [])][:5],
        "added": [brief(r) for k, r in new.items() if k not in old],
        "removed": [brief(r) for k, r in old.items() if k not in new],
        "changed": [{"reason": r["reason"], "from": old[k]["points"], "points": r["points"]} for k, r in new.items()
                    if k in old and old[k]["points"] != r["points"]]}]
    json.dump(hist[-30:], open(INSIGHTS, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"day": today, "at": now.isoformat(timespec="minutes"), "comments": len(comments), "grades": len(grades),
               "covered": len(covered), "open": []}, open(PENDING, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Tagesanalyse:", len(comments), "Kommentare,", len(grades), "Noten,", len(covered), "umgesetzte Themen ->", len(out), "Regeln")


if __name__ == "__main__":
    try:
        run(force="--jetzt" in sys.argv)
    except Exception as e:
        print("Regelableitung fehlgeschlagen:", e)
