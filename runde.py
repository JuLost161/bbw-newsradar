"""Tägliche Bewertungsrunde: Die Redaktion benotet zehn zufällig gezogene Meldungen, halb aus dem Feed, halb von der KI aussortiert.

Die Noten sind Lernmaterial und Messlatte für eine eigene Auswahl ohne KI-Anbieter. Darum gilt:
- Gezogen wird zufällig, nicht nach Score. „ziehungen“ hält je Tag fest, aus wie vielen Meldungen gezogen wurde und welche nicht infrage kamen, weil die
  Redaktion sie schon benotet, umgesetzt oder gestrichen hat. Das sind fast nur gute aus dem Feed: Ohne sie sähe die Auswahl schlechter aus, als sie ist.
- Die Seite zeigt nicht, ob eine Meldung im Feed steht oder aussortiert wurde. Auch deutsche KI-Titel fehlen, denn die haben nur Meldungen im Feed.
- Die Noten (kind „runde“ in data/feedback.json) ändern weder Score noch Regeln noch Auswahl, siehe feedback.latest().
- „claude“ ist das Urteil beim Ziehen und dient nur dem Vergleich. Es ist kein Lernmaterial. „score“ ist darum der Wert vor diesem Urteil.
- Das Repo ist öffentlich: Artikelanfänge stehen nur im Zwischenspeicher (.cache/runde_texte.json), damit ein anderes Modell später dasselbe lesen kann.
Gezogen wird einmal am Tag im ersten Lauf ab 5 Uhr. Was offen bleibt, steht noch zwei Tage in der Runde, neue Meldungen füllen auf zehn auf.
"""
import hashlib, json, os, random
from datetime import timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
PFAD = os.path.join(HERE, "data", "bewertungsrunde.json")
JE_TAG = 10
TAGE_OFFEN = 3
LAGEN = ("sichtbar", "aussortiert")
TEXTE = os.path.join(HERE, ".cache", "runde_texte.json")


def laden():
    """Nur eine fehlende Datei ist ein Neuanfang. Eine kaputte bricht ab, damit nichts überschrieben wird."""
    try:
        return json.load(open(PFAD, encoding="utf-8"))
    except FileNotFoundError:
        return {"zuletzt": None, "ziehungen": {}, "meldungen": []}


def _link(x):
    alle = [x.get("link")] + [s.get("link") for s in x.get("sources") or []]
    return next((l for l in alle if l and "news.google." not in l), alle[0])


def _eintrag(x, lage, tag, u, score):
    weitere = list(dict.fromkeys(s["title"] for s in x.get("sources") or [] if s["title"] != x["title"]))[:3]
    return {"id": "r-" + x["id"], "tag": tag, "titel": x["title"], "weitere": weitere, "quelle": x["source"], "typ": x.get("type", ""), "comp": x.get("comp", ""),
            "deutsch": x.get("german") or [], "link": _link(x), "zeit": x.get("published") or x.get("time"), "lage": lage,
            "score": score, "parts": {k: v for k, v in (x.get("parts") or {}).items() if k in "GKTSQC"}, "feat": x.get("feat") or [],
            "geschuetzt": bool(x.get("breaking") or x.get("updates")),  # bleibt unabhängig vom Urteil im Feed, siehe judge.raus()
            "claude": {k: u.get(k) for k in ("news", "note", "art", "neu", "k", "txt", "viele")}}


def _gleich(a, b):
    return bool(a and b) and len(a & b) >= 0.5 * min(len(a), len(b))


def ziehen(db, noten, sichtbar, aussortiert, urteile, now, tokens, vorher=None, gestrichen=()):
    """Füllt die offenen Meldungen auf JE_TAG auf, möglichst zur Hälfte je Lage. Gibt die neuen zurück.
    vorher: Score je Meldung vor dem KI-Urteil."""
    ort = now.astimezone(ZoneInfo("Europe/Berlin"))
    tag = ort.date().isoformat()
    if db.get("zuletzt") == tag or ort.hour < 5 or not urteile:
        return []
    offen = offene(db, noten, now)
    frei = JE_TAG - len(offen)
    if frei <= 0:  # Runde noch voll: heute keine neuen
        db["zuletzt"] = tag
        return []
    bekannt = {m["id"] for m in db["meldungen"]}
    grenze = (ort.date() - timedelta(days=TAGE_OFFEN)).isoformat()
    worte = [tokens(m["titel"]) for m in db["meldungen"] if m["tag"] >= grenze]
    zufall = random.Random(tag)
    topf, ohne = {}, {"benotet": [], "umgesetzt": [], "gestrichen": [x["id"] for x in gestrichen]}
    for lage, liste in zip(LAGEN, (sichtbar, aussortiert)):
        topf[lage] = []
        for x in liste:
            fb = x.get("fb") or {}
            art = "gestrichen" if fb.get("removed") else "benotet" if fb.get("grade") else "umgesetzt" if fb.get("done") or x.get("covered") else None
            if art:
                ohne[art].append(x["id"])
            elif x["id"] in urteile and "r-" + x["id"] not in bekannt:
                topf[lage].append(x)
        zufall.shuffle(topf[lage])
    neu = {lage: [] for lage in LAGEN}

    def nimm(lage, ziel):
        while topf[lage] and len(neu[lage]) < ziel and sum(map(len, neu.values())) < frei:
            x = topf[lage].pop()
            w = tokens(x["title"])
            if not any(_gleich(w, v) for v in worte):
                worte.append(w)
                neu[lage].append(x)
    groesse = {lage: len(topf[lage]) for lage in LAGEN}
    for lage in LAGEN:
        nimm(lage, max(0, JE_TAG // 2 - sum(1 for m in offen if m["lage"] == lage)))
    for lage in LAGEN:  # gibt eine Hälfte zu wenig her, füllt die andere auf
        nimm(lage, JE_TAG)
    neue = [_eintrag(x, lage, tag, urteile[x["id"]], (vorher or {}).get(x["id"], x.get("score"))) for lage in LAGEN for x in neu[lage]]
    if neue:  # sonst versucht es der nächste Lauf
        db["zuletzt"] = tag
        db["meldungen"] += neue
        db.setdefault("ziehungen", {})[tag] = {**{lage: {"topf": groesse[lage], "gezogen": len(neu[lage])} for lage in LAGEN}, "ohne": ohne}
    return neue


def _texte_merken(meldungen):
    """Artikelanfänge, soweit vorhanden. Ergänzt nur Fehlendes: Bricht der Lauf der Ziehung später ab, holt es der nächste nach."""
    try:
        import articles
        try:
            alle = json.load(open(TEXTE, encoding="utf-8"))
        except Exception:
            alle = {}
        neu = {m["id"]: t[:900] for m in meldungen if m["id"] not in alle for t in [articles.text_by_id(m["id"][2:])] if t}
        if neu:
            os.makedirs(os.path.dirname(TEXTE), exist_ok=True)
            json.dump({**alle, **neu}, open(TEXTE, "w", encoding="utf-8"), ensure_ascii=False)
    except Exception as e:
        print("Bewertungsrunde: Artikelanfänge nicht gemerkt:", str(e)[:80])


def offene(db, noten, now):
    ab = (now.astimezone(ZoneInfo("Europe/Berlin")).date() - timedelta(days=TAGE_OFFEN - 1)).isoformat()
    return [m for m in db["meldungen"] if m["tag"] >= ab and m["id"] not in noten]


def lauf(sichtbar, aussortiert, urteile, now, tokens, vorher=None, gestrichen=()):
    """Zieht bei Bedarf neue Meldungen und gibt den Stand für die Seite zurück (ohne Lage, Score und Urteil)."""
    import feedback
    noten, db = feedback.runde(), laden()
    zuletzt = db.get("zuletzt")
    ziehen(db, noten, sichtbar, aussortiert, urteile, now, tokens, vorher, gestrichen)
    if db.get("zuletzt") != zuletzt:
        os.makedirs(os.path.dirname(PFAD), exist_ok=True)
        with open(PFAD + ".neu", "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=0)
        os.replace(PFAD + ".neu", PFAD)
    ab = (now - timedelta(days=TAGE_OFFEN)).date().isoformat()
    _texte_merken([m for m in db["meldungen"] if m["tag"] >= ab])
    offen = offene(db, noten, now)
    # ältere zuerst, je Tag gemischt (sonst verrät die Reihenfolge die Lage) und so, dass sie beim Benoten gleich bleibt
    offen.sort(key=lambda m: (m["tag"], hashlib.sha1((m["tag"] + m["id"]).encode()).hexdigest()))
    return {"offen": [{k: m[k] for k in ("id", "titel", "weitere", "quelle", "comp", "deutsch", "link", "zeit")} for m in offen], "gesamt": len(noten)}
