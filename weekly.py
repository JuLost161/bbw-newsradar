"""Wochenbilanz: Wie gut hat der Score die Noten der Redaktion getroffen, und wie viele eigene Artikel hatte das Radar oben?

Läuft montags ab 6 Uhr (erster Lauf der Woche) über die vergangenen 7 Tage, ohne KI. Ergebnis in data/weekly.json,
die Website zeigt es im Fenster „KI-Erkenntnisse“. Dazu schlägt Claude bis zu vier konkrete Regeländerungen vor
(„Europäische Transfers +8“). Die Redaktion übernimmt oder verwirft sie per Klick; übernommene Regeln landen in
data/rules_manual.json und gelten dauerhaft. Sofort: python weekly.py --jetzt
"""
import hashlib, json, os, sys, time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "weekly.json")
BAND = {1: (80, 100), 2: (60, 79), 3: (50, 59), 4: (35, 49), 5: (20, 34), 6: (0, 19)}
MID = {1: 90, 2: 70, 3: 55, 4: 42, 5: 27, 6: 10}


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def stats(since, until):
    import feedback
    rows = []
    for e in feedback.latest().values():
        if not since <= e["t"] < until or e.get("kind", "news") != "news" or e.get("score") is None:
            continue
        g = e["grade"] or (6 if e["removed"] else 2 if e["done"] else None)
        if not g:
            continue
        lo, hi = BAND[g]
        s = e["score"]
        rows.append({"g": g, "gap": lo - s if s < lo else hi - s if s > hi else 0, "ki": e.get("ki")})
    n = len(rows)
    if not n:
        return {"benotet": 0}
    ki = [r for r in rows if r["ki"] in MID]
    return {"benotet": n,
            "im_zielbereich": round(100 * sum(1 for r in rows if r["gap"] == 0) / n),
            "abweichung": round(sum(abs(r["gap"]) for r in rows) / n, 1),
            "zu_hoch": sum(1 for r in rows if r["gap"] < 0), "zu_niedrig": sum(1 for r in rows if r["gap"] > 0),
            "ki_n": len(ki), "ki_treffer": round(100 * sum(1 for r in ki if abs(r["ki"] - r["g"]) <= 1) / len(ki)) if ki else None}


PROPOSE = """Du pflegst den Bewertungsalgorithmus eines Newsradars für basketball-world.news (deutsches Basketball-Portal).
Jede Meldung bekommt einen Score 0-100; die Redaktion vergibt Schulnoten 1-6 (1 = sofort machen, Zielbereich 80-100;
2 = 60-79; 3 = 50-59; 4 = 35-49; 5 = 20-34; 6 = 0-19). Du bekommst die Themen der letzten Woche, bei denen Score und Note
am weitesten auseinanderlagen, die Liste der eigenen Artikel, die das Radar verpasst oder zu weit unten hatte, und die
bestehenden Regeln. Schlage höchstens vier NEUE Regeln vor, die ein wiederkehrendes Muster korrigieren (mindestens drei
Belege je Regel). Eine Regel hat Bedingungen "if" (alle müssen zutreffen) und "unless" (keine darf zutreffen) und
verschiebt den Score um "points" (-20 bis +20). Bedingungen: nur Merkmale, die wörtlich in den "feat"-Listen der Daten
vorkommen (z. B. "comp:NBA", "type:Transfer", "src:BasketNews.com", "ger:Franz Wagner"), oder "title:<Wort>" für ein
Wort im Titel. "reason": ein deutscher Satz, für die Redaktion verständlich, ohne Fachbegriffe. "beleg": kurze Angabe
wie "5 Themen, im Schnitt 18 Punkte zu niedrig". Keine Regel, die eine bestehende wiederholt. Lieber keine als eine
schwach belegte Regel."""
PSCHEMA = {"type": "object", "properties": {"vorschlaege": {"type": "array", "items": {"type": "object", "properties": {
    "if": {"type": "array", "items": {"type": "string"}}, "unless": {"type": "array", "items": {"type": "string"}},
    "points": {"type": "number"}, "reason": {"type": "string"}, "beleg": {"type": "string"}},
    "required": ["if", "unless", "points", "reason", "beleg"], "additionalProperties": False}}},
    "required": ["vorschlaege"], "additionalProperties": False}
MANUAL = os.path.join(HERE, "data", "rules_manual.json")


def propose(since, until):
    """Regelvorschläge von Claude aus den größten Abweichungen der Woche."""
    import feedback, llm
    if not llm.available():
        return []
    rows = []
    for e in feedback.latest().values():
        if not since <= e["t"] < until or e.get("kind", "news") != "news" or e.get("score") is None:
            continue
        g = e["grade"] or (6 if e["removed"] else 2 if e["done"] else None)
        if not g:
            continue
        lo, hi = BAND[g]
        gap = lo - e["score"] if e["score"] < lo else hi - e["score"] if e["score"] > hi else 0
        if gap:
            rows.append({"titel": e["title"], "score": e["score"], "note": g, "abweichung": gap, "feat": e["feat"],
                         "kommentar": e.get("comment") or None, "gruende": e.get("reasons")})
    rows.sort(key=lambda r: -abs(r["abweichung"]))
    if len(rows) < 6:
        return []
    gaps = load(os.path.join(HERE, "data", "gaps.json"), {})
    payload = {"abweichungen": rows[:80], "verpasst_oder_zu_weit_unten": gaps.get("missed") or [],
               "bestehende_regeln": [{k: r[k] for k in ("if", "unless", "points", "reason")} for r in
                                     load(feedback.RULES, []) + load(MANUAL, [])]}
    feats = {f for r in rows for f in r["feat"]}
    ok = lambda c: c in feats or (c.startswith("title:") and len(c) > 7)
    out = []
    for v in llm.ask_json(PROPOSE, json.dumps(payload, ensure_ascii=False), PSCHEMA).get("vorschlaege", [])[:4]:
        cond = [str(c)[:80] for c in v["if"]][:4]
        if not cond or not all(ok(c) for c in cond):
            continue
        r = {"if": cond, "unless": [str(c)[:80] for c in v.get("unless", []) if ok(str(c))][:4],
             "points": max(-20, min(20, round(float(v["points"])))), "reason": str(v["reason"])[:200],
             "beleg": str(v.get("beleg", ""))[:120], "kind": "news"}
        r["id"] = "rule:" + hashlib.sha1(json.dumps([sorted(r["if"]), sorted(r["unless"]), r["points"]]).encode()).hexdigest()[:10]
        out.append(r)
    return out


def apply_decisions():
    """Übernehmen/Verwerfen aus der Website (Feedback-Ereignisse kind=rule) einarbeiten. Läuft bei jedem Lauf."""
    import feedback
    hist = load(PATH, [])
    dec = {e["id"]: e["label"] for e in sorted(feedback.load()["events"], key=lambda e: e["t"])
           if e.get("kind") == "rule" and e.get("label") in ("accept", "reject")}  # letzte Entscheidung zählt
    if not hist or not dec:
        return
    manual = load(MANUAL, [])
    have = {r["id"] for r in manual}
    changed = False
    for h in hist:
        for v in h.get("vorschlaege", []):
            st = {"accept": "übernommen", "reject": "verworfen"}.get(dec.get(v["id"]))
            if st and v.get("status") != st:
                v["status"] = st; changed = True
                if st == "übernommen" and v["id"] not in have:
                    manual.append({k: v[k] for k in ("id", "if", "unless", "points", "reason", "kind")}); have.add(v["id"])
                if st == "verworfen":
                    manual = [r for r in manual if r["id"] != v["id"]]
    if changed:
        json.dump(manual, open(MANUAL, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        json.dump(hist, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("Regelvorschläge: Entscheidungen übernommen,", len(manual), "feste Regeln")


def run(force=False):
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    week = "%d-W%02d" % now.isocalendar()[:2]
    hist = load(PATH, [])
    if not force and hist and (hist[-1]["week"] == week or now.weekday() != 0 or now.hour < 6):
        print("Wochenbilanz: zuletzt", hist[-1]["week"]); return
    t = time.time()
    cur = stats(t - 7 * 86400, t)
    prev = stats(t - 14 * 86400, t - 7 * 86400)
    g = load(os.path.join(HERE, "data", "gaps.json"), {})
    days = [h for h in g.get("history", []) if h["day"] >= datetime.fromtimestamp(t - 7 * 86400).date().isoformat()]
    rel = sum(h["eigene"] - h["eigenformat"] for h in days)
    cov = {"tage": len(days), "relevant": rel,
           "oben": round(100 * sum(h["getroffen"] for h in days) / rel) if rel else None,
           "unten": round(100 * sum(h["weit_unten"] for h in days) / rel) if rel else None,
           "verpasst": round(100 * sum(h["verpasst"] for h in days) / rel) if rel else None}
    try:
        vor = propose(t - 7 * 86400, t)
    except Exception as e:
        print("Regelvorschläge fehlgeschlagen:", e); vor = []
    entry = {"week": week, "at": now.isoformat(timespec="minutes"), "noten": cur, "vorwoche": prev, "abdeckung": cov, "vorschlaege": vor}
    hist = [h for h in hist if h["week"] != week] + [entry]
    json.dump(hist[-12:], open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Wochenbilanz", week, cur, cov)


if __name__ == "__main__":
    try:
        apply_decisions()
    except Exception as e:
        print("Regel-Entscheidungen fehlgeschlagen:", e)
    try:
        run(force="--jetzt" in sys.argv)
    except Exception as e:
        print("Wochenbilanz fehlgeschlagen:", e)
