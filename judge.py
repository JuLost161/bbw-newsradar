"""KI-Urteil je Thema: News-Charakter, erwartete Redaktionsnote und Neuigkeitswert.

Claude liest Schlagzeilen und (wo vorhanden) den Artikelanfang zusammen mit dem gelernten Profil der Redaktion
(Regeln aus rules.py, benotete und gestrichene Beispiele mit Kommentaren) und den eigenen Schlagzeilen von
basketball-world.news der letzten Tage. Ergebnis je Thema:
- art: Art des Textes (ARTEN), hilft beim Einordnen und erklärt, warum etwas rausfliegt
- news: False bei Spielbericht, Vorschau, Rückblick, Kommentar, Analyse ohne neuen Fakt, Liveticker, Werbung … -> fliegt raus
  (Kriterien der Redaktion aus dem Blindvergleich vom 31.12.2026)
- note: 1 bis 6, wie die Redaktion das Thema vermutlich benoten würde -> Baustein R im Score
- neu: False, wenn der Artikel nur Bekanntes wiederholt (oder wir es schon gebracht haben) -> Abzug
Jedes Thema wird einmal beurteilt (Cache .cache/judge.json); kommt später der Artikeltext dazu, einmal neu.
Nach einer Änderung der Kriterien KRITERIEN hochzählen, dann werden auch die gespeicherten Themen neu beurteilt.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "judge.json")
KRITERIEN = 2  # Fassung der Auswahlkriterien in SYSTEM
ARTEN = ["Ereignis", "Verletzung", "Wechsel oder Vertrag", "Gerücht", "Aussage oder Reaktion", "Auszeichnung oder Rekord", "Hintergrund mit Neuigkeit",
         "Sammelmeldung", "Kurioses", "Spielbericht", "Einzelleistung im Spiel", "Vorschau", "Rückblick oder Bestenliste", "Porträt", "Kommentar", "Analyse",
         "Statistik- oder Terminseite", "Liveticker oder Spielszene", "Werbung oder Service", "Video oder Galerie"]
# Diese Arten bleiben mit deutschem Bezug im Feed (z. B. Hartenstein-Einordnung, Statistikzeile eines deutschen College-Talents); die Note stuft sie ab
MIT_DEUTSCHEM_BEZUG = {"Einzelleistung im Spiel", "Analyse", "Porträt", "Kommentar", "Rückblick oder Bestenliste"}
BAND_MID = {1: 90, 2: 70, 3: 55, 4: 42, 5: 27, 6: 10}

SYSTEM = """Du bist Ressortleiter von basketball-world.news (deutsches Basketball-Portal, Teil von kicker) und sichtest die Vorschläge eines Newsradars.
Für jedes Thema entscheidest du drei Dinge:
1. news: Gehört das Thema in den Newsfeed? Bestimme zuerst art, also was für ein Text es ist.
   true, wenn etwas Neues passiert ist oder jemand etwas Neues sagt: Ereignis, Verletzung, Wechsel, Vertrag, Gerücht, Aussage oder Reaktion,
   Auszeichnung, Rekord, Sammelmeldung mit Nachrichten, Kurioses um bekannte Personen oder Klubs. Das gilt auch für kleine Nachrichten: Über deren Gewicht entscheidet die Note.
   false, auch wenn ein Star im Titel steht:
   - Spielbericht oder Spielzusammenfassung (Ergebnis und Spielverlauf eines Teams), auch bei BBL-Klubs. Die deckt die Redaktion selbst ab.
   - Einzelleistung im Spiel: Ein Spieler steht mit seiner Leistung in einem einzelnen Spiel im Mittelpunkt.
   - Spielvorschau, Matchup, Ausblick auf ein Spiel
   - Jahresrückblick, Bestenliste, Porträt, Kommentar, Statistik- oder Taktikanalyse ohne neuen Fakt
   - Wettquoten/Tipps/Picks, Liveticker, einzelne Spielszenen ("toller Pass von …"), TV-/Stream-Hinweise zu Spielen, Bildergalerien, Videos ohne Nachricht, Gewinnspiele,
     Ticket- oder Fan-Infos, Fantasy-Tipps, Werbung, Kader-/Termin-/Statistikseiten, Hinweise auf eigene Podcasts, Shows oder Newsletter
   - unbekannte Spieler aus G League, College oder kleinen Ligen ohne deutschen Bezug
   Trotzdem true:
   - Rekord, Bestmarke oder Rekordkurs eines bekannten Spielers, auch wenn er aus einem einzelnen Spiel stammt
   - Verletzung, Sperre, Eklat oder Aussage rund um ein Spiel, O-Töne nach dem Spiel (Postgame, Pressekonferenz) und Themen mit typ "O-Töne (Verein)"
   - Einzelleistung, Analyse, Porträt oder Bilanz über deutsche Spieler oder deutsche Klubs (kein Spielbericht, keine Vorschau)
   - Einordnung einer laufenden Entwicklung (art "Hintergrund mit Neuigkeit"): Vertrags- oder Trade-Lage eines bekannten Spielers, neue Rolle nach einem Wechsel,
     Folgen eines großen Trades der letzten Tage, Stand im Rennen um eine Auszeichnung. Eine Meinungskolumne dazu bleibt ein Kommentar und damit false.
   - Neuigkeiten zu TV-Rechten und Übertragungen
   - abgeschnittene Schlagzeilen oder solche ohne Namen, bei denen unklar bleibt, worum es geht
   Im Zweifel true.
   deutsch nennt deutsche Spieler und Klubs, die der Radar im Text erkannt hat. Die Liste kann Lücken haben.
2. note: Welche Schulnote würde die Redaktion vermutlich geben (1 = sehr relevant, sofort bringen … 6 = überhaupt nicht relevant)?
   Orientiere dich eng am mitgelieferten Profil (Regeln und benotete Beispiele mit Kommentaren). Allgemein gilt:
   Deutscher Bezug (deutsche Spieler in NBA/Europa, BBL, Nationalteams) und harte News zu NBA-Stars wiegen am meisten;
   Exklusive Interviews oder Informationen der deutschen Konkurrenz (z. B. Sport Bild, Sport1) mit Bezug zu deutschen Spielern
   oder großen Namen lassen sich mit Quellenangabe nachdrehen und sind dann relevant (eher Note 2).
   leser_hits_7_tage sind die meistgelesenen eigenen Artikel: Themen dieser Art laufen bei den Lesern besonders gut.
   Aufreger und Kurioses abseits des Spielfelds rund um bekannte Spieler (Eklat, Fan-Szene, Entschuldigung, virale Geschichte) greift die Redaktion gern auf.
   Nischenthemen ohne deutschen Bezug, Fantasy, Kleinkram aus College oder kleineren Ligen eher 5 bis 6.
3. neu: Bringt der Artikel eine neue Information? false, wenn er nur Bekanntes zusammenfasst oder wiederholt
   (z. B. "keine neuen Infos", Nachdreh ohne neuen Fakt) oder wenn unsere eigenen Schlagzeilen genau diese Information schon gebracht haben.
grund: ein kurzer deutscher Halbsatz (höchstens 12 Wörter), der die Note begründet."""

SCHEMA = {"type": "object", "properties": {"urteile": {"type": "array", "items": {
    "type": "object", "properties": {"id": {"type": "string"}, "art": {"type": "string", "enum": ARTEN}, "news": {"type": "boolean"},
                                     "note": {"type": "integer", "enum": [1, 2, 3, 4, 5, 6]},
                                     "neu": {"type": "boolean"}, "grund": {"type": "string"}},
    "required": ["id", "art", "news", "note", "neu", "grund"], "additionalProperties": False}}},
    "required": ["urteile"], "additionalProperties": False}


def profile(learner, headlines):
    """Kurzprofil der Redaktion für den Prompt: Regeln, benotete Beispiele (mit Kommentaren zuerst), eigene Schlagzeilen."""
    ex = []
    for e in sorted(learner.state.values(), key=lambda e: (not e["comment"], -e["t"])):
        g = e["grade"] or (6 if e["removed"] else 2 if e["done"] else None)
        if not g or not e.get("title"):
            continue
        r = {"titel": e["title"], "note": g}
        if e["comment"]: r["kommentar"] = e["comment"]
        if e.get("reasons"): r["gruende"] = e["reasons"]
        if e["removed"]: r["gestrichen"] = True
        ex.append(r)
        if len(ex) >= 60:
            break
    return {"regeln": [r["reason"] + (" (nur Hinweis an die Redaktion, kein Abzug: Thema normal bewerten)" if r.get("hinweis") else " (%+d)" % r["points"]) for r in learner.rules][:40], "beispiele": ex,
            "unsere_schlagzeilen_3_tage": headlines[-90:], "leser_hits_7_tage": _hits()}


def _hits():
    try:
        import reader
        return [a["titel"] for d, r, a in reader.recent(7) if r < 10]
    except Exception:
        return []


def judge(items, learner, headlines):
    """items: Themen (dict mit id, title, sources, _text). Gibt ({id: urteil}, status) zurück; ohne Claude ({}, status)."""
    try:
        cache = json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    todo = [x for x in items if cache.get(x["id"], {}).get("k") != KRITERIEN or (x.get("_text") and not cache[x["id"]].get("txt"))]
    status = {"neu_beurteilt": 0}
    if todo:
        import llm
        if not llm.available():
            status["hinweis"] = "kein Claude-Zugang"
        else:
            prof = json.dumps(profile(learner, headlines), ensure_ascii=False)
            for i in range(0, len(todo), 40):
                part = todo[i:i + 40]
                payload = [{"id": x["id"], "schlagzeilen": [x["title"]] + [s["title"] for s in x["sources"] if s["title"] != x["title"]][:3],
                            "quelle": x["source"], "typ": x.get("type", ""), "deutsch": x.get("german") or [], "artikel": x.get("_text", "")[:900]} for x in part]
                try:
                    data = llm.ask_json(SYSTEM, "PROFIL DER REDAKTION:\n" + prof + "\n\nTHEMEN:\n" + json.dumps(payload, ensure_ascii=False), SCHEMA, model=llm.MODEL_FAST)
                except Exception as e:
                    status["fehler"] = str(e)[:120]
                    break
                by = {x["id"]: x for x in part}
                for u in data.get("urteile", []):
                    if u.get("id") in by and u.get("note") in BAND_MID and isinstance(u.get("news"), bool) and isinstance(u.get("neu"), bool):
                        cache[u["id"]] = {"k": KRITERIEN, "art": str(u.get("art", "")), "news": bool(u["news"]), "note": u["note"], "neu": bool(u["neu"]),
                                          "grund": str(u.get("grund", ""))[:120], "txt": bool(by[u["id"]].get("_text"))}
                        status["neu_beurteilt"] += 1
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            json.dump(dict(list(cache.items())[-6000:]), open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    res = {x["id"]: cache[x["id"]] for x in items if x["id"] in cache}
    status["beurteilt"] = len(res)
    return res, status


def raus(x, u):
    """Fliegt das Thema aus dem Feed? Nur bei news=false und erwarteter Note 5 oder 6. Nie, wenn die Redaktion es schon bewertet oder umgesetzt hat,
    bei Eilmeldungen, bei Karten mit angehängten Fortsetzungen (die Nachricht steckt oft in der Fortsetzung) und bei Vereinsberichten mit O-Tönen."""
    if u["news"] or u["note"] < 5 or x.get("fb") or x.get("breaking") or x.get("updates") or x.get("type") == "O-Töne (Verein)":
        return False
    return not (x.get("german") and u.get("art") in MIT_DEUTSCHEM_BEZUG)


def points(score, u):
    """KI-Baustein R: zieht den Score ein Stück Richtung der erwarteten Note (höchstens ±20), Abzug ohne neue Information."""
    r = max(-20, min(20, round((BAND_MID[u["note"]] - score) * 0.4)))
    if not u["neu"]:
        r -= 8
    return r
