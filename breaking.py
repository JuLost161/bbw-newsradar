"""Breaking News: Claude entscheidet, ob ein Thema eine aktuelle, dringliche Nachricht ist – unabhängig vom Score.

Breaking sind nur harte, neue Ereignisse, die eine Redaktion sofort bringen muss (z. B. ein vollzogener Trade).
Spieleraussagen, Analysen, Gerüchte, Spielberichte, Verletzungs-Updates im Alltag usw. sind es nicht.
Jedes Thema wird einmal geprüft (Cache .cache/breaking.json). Ohne Claude-Zugang bleibt die Trade-Erkennung per Wortmuster.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "breaking3.json")  # neu: mit Liste bereits gemeldeter Ereignisse
HIST = os.path.join(HERE, ".cache", "breaking_hist.json")  # Breaking-Ereignisse der letzten Tage (Kategorie, Namen, Zeit)
MIN_SCORE = 35  # Breaking nur für Themen, die das Radar mindestens als „beobachten“ führt
KATEGORIEN = ["Trade", "Vertrag", "Entlassung", "Schwere Verletzung", "Sperre", "Karriereende", "Todesfall", "Personalie"]

SYSTEM = """Du entscheidest für den Newsradar von basketball-world.news (deutsches Basketball-Portal), welche Themen BREAKING NEWS sind.
Breaking News sind nur aktuelle, dringliche, harte Nachrichten über ein gerade eingetretenes Ereignis, das die Redaktion sofort bringen muss:
- Trade: ein vollzogener oder offiziell vereinbarter Spielertausch (keine Trade-Ideen, Gerüchte, Interesse, Gespräche, Analysen danach)
- Vertrag: Verpflichtung, Vertragsverlängerung oder Entlassung eines Spielers, offiziell oder von Top-Insidern (Shams Charania, Marc Stein, Chris Haynes, Jake Fischer) als fix gemeldet
- Entlassung: Trainer oder Manager entlassen bzw. Trainerwechsel
- Schwere Verletzung: Diagnose mit langer Ausfallzeit (Saisonaus, Kreuzband, Achillessehne, mehrere Wochen) bei einem wichtigen Spieler
- Sperre: Sperre oder hohe Strafe durch Liga oder Verband
- Karriereende: Rücktritt eines bekannten Spielers
- Todesfall
- Personalie: andere harte Personalentscheidung von großer Tragweite (z. B. Nationaltrainer, Kapitän, Wechsel eines deutschen Nationalspielers)
KEIN Breaking: Spieleraussagen, Interviews, O-Töne, Meinungen, Analysen, Rankings, Gerüchte, Spielberichte und Ergebnisse,
Rekorde und Meilensteine, alltägliche Verletzungs-Updates (fraglich, fällt ein Spiel aus, Rückkehr, Upgrade), Vorschauen, Videos.
WICHTIG, Relevanz: Breaking nur, wenn die betroffene Person für ein deutsches Basketball-Publikum wirklich relevant ist:
NBA-Stars und bekannte Leistungsträger, deutsche Spielerinnen und Spieler, Trainer bekannter Teams, wichtige Personen in BBL, EuroLeague und Nationalteams.
Rotationsspieler, Rookies ohne Rolle, Bankspieler und Randfiguren sind KEIN Breaking, auch nicht bei schwerer Verletzung oder Vertrag
(Beispiel: Muskelriss eines Nets-Rookies ohne deutsche Verbindung = false). Feld relevanz zeigt die Einschätzung des Radars (Score, deutsche Bezüge, Stars).
WICHTIG, Neuheit: Entscheidend ist die ERSTE Schlagzeile (die Hauptmeldung des Themas); weitere Schlagzeilen dienen nur zur Bestätigung.
KEIN Breaking sind Folgeberichte zu einem bereits gemeldeten Ereignis: Einordnung, Reaktionen, Auswirkungen („Trade zeigt, dass …“,
„was der Trade für X bedeutet“), Gewinner/Verlierer, nächste Schritte, Debüt neuer Spieler, Gerüchte über einen Weitertausch
(„X expected to be traded“, „könnte weitergegeben werden“). Steht das Ereignis in bereits_gemeldet (frühere Breaking-Themen und
Schlagzeilen von basketball-world.news der letzten Tage), ist das Thema KEIN Breaking.
Im Zweifel false. Gib je Thema breaking (true/false) und bei true die passende Kategorie zurück."""

SCHEMA = {"type": "object", "properties": {"checks": {"type": "array", "items": {
    "type": "object", "properties": {"id": {"type": "string"}, "breaking": {"type": "boolean"},
                                     "kategorie": {"type": "string", "enum": KATEGORIEN + ["-"]}},
    "required": ["id", "breaking", "kategorie"], "additionalProperties": False}}},
    "required": ["checks"], "additionalProperties": False}


def classify(items, schon=None):
    """items: frische Themen (dict mit id, title, sources, desc). Gibt {id: Kategorie oder None} und einen Status zurück,
    oder (None, Status), wenn Claude nicht erreichbar ist."""
    try:
        cache = json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    todo = [x for x in items if x["id"] not in cache]
    status = {"geprueft": len(todo)}
    if todo:
        import llm
        if not llm.available():
            status["hinweis"] = "kein Claude-Zugang, nur Trade-Erkennung"
            return None, status
        payload = [{"id": x["id"], "schlagzeilen": [x["title"]] + [s["title"] for s in x["sources"] if s["title"] != x["title"]][:3],
                    "anriss": (x.get("desc") or x.get("articleDesc") or "")[:300], "artikel": x.get("_text", "")[:700],
                    "relevanz": {"score": x["score"], "deutsch": x.get("german", []), "stars": x.get("stars", [])}} for x in todo]
        for i in range(0, len(payload), 80):
            try:
                msg = {"bereits_gemeldet": (schon or [])[:80], "themen": payload[i:i + 80]}
                data = llm.ask_json(SYSTEM, json.dumps(msg, ensure_ascii=False), SCHEMA, model=llm.MODEL_FAST)
                ids = {p["id"] for p in payload[i:i + 80]}
                for c in data.get("checks", []):
                    if c["id"] in ids:
                        cache[c["id"]] = c["kategorie"] if c["breaking"] and c["kategorie"] in KATEGORIEN else None
            except Exception as e:
                status["fehler"] = str(e)[:120]
                break
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        json.dump(dict(list(cache.items())[-6000:]), open(CACHE, "w", encoding="utf-8"))
    res = {x["id"]: (cache.get(x["id"]) if x["score"] >= MIN_SCORE or x.get("german") else None) for x in items if x["id"] in cache}
    status["breaking"] = sum(1 for v in res.values() if v)
    return res, status


def load_hist():
    try:
        return json.load(open(HIST, encoding="utf-8"))
    except Exception:
        return []


def nur_update(items, names, now, tage=5, abstand_h=6):
    """Zweite Sicherung nach der KI: Ein Breaking-Thema, das dieselbe Kategorie und denselben Spieler betrifft wie ein
    mindestens abstand_h Stunden älteres Breaking-Ereignis, ist ein Update dazu (z. B. Einordnung oder Weitertausch-
    Gerücht nach einem Trade). Neue Ereignisse kommen in die Liste. Gibt die Zahl der zurückgestuften Themen zurück."""
    from datetime import datetime, timedelta
    hist = [h for h in load_hist() if now - datetime.fromisoformat(h["time"]) < timedelta(days=tage)]
    n = 0
    for x in items:
        if not x.get("breaking"): continue
        t, nm = datetime.fromisoformat(x["known"]), names(x["title"])
        alt = next((h for h in hist if h["kat"] == x["breaking"] and h["id"] != x["id"] and set(h["names"]) & nm
                    and (t - datetime.fromisoformat(h["time"])).total_seconds() >= abstand_h * 3600), None)
        if alt:
            x["breaking"] = None; x.pop("known", None); x["breakingUpdate"] = alt["title"]; n += 1
        elif not any(h["id"] == x["id"] for h in hist):
            hist.append({"id": x["id"], "title": x["title"], "kat": x["breaking"], "names": sorted(nm), "time": x["known"]})
    os.makedirs(os.path.dirname(HIST), exist_ok=True)
    json.dump(hist[-400:], open(HIST, "w", encoding="utf-8"), ensure_ascii=False)
    return n
