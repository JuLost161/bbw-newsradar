"""Brücke zwischen News-Radar und Themenplan: Beide Algorithmen lernen voneinander.

- News → Themenplan (hitze): Spieler und Teams, die gerade in gut bewerteten News vorkommen, heben passende
  Themenvorschläge an (plan.py, höchstens +8 Punkte, Begründung „Gerade in den News: …“).
  Gewicht je Meldung: Score/100, von der Redaktion mit Note 1–2 bewertet ×2, Note 5–6 oder gestrichen ×0.
- Themenplan → News (plan_begriffe): Was im Plan steht (gestern bis in sieben Tagen, dazu markierte Ideen der
  Themenfindung), hebt neue Meldungen zu denselben Spielern und Teams an (newsradar.py, +6 Punkte,
  Begründung „Im Themenplan: …“) – Folgemeldungen, Zitate und Hintergründe für Texte, die gerade entstehen.

Abgeglichen wird über Namen (Nachnamen von Spielern, Teamnamen), nicht über beliebige Wörter des Titels.
"""
import json, os, re
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
NIE = {"deutschland", "bezug", "basketball", "spieler", "trainer", "story", "analyse", "feature", "kommentar", "interview",
       "slide", "ranking", "nachdreh", "vorschau", "übertragung", "saison", "spiel", "spiele", "woche", "heute"}


def _load(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def _key(w):
    w = w.lower().strip(" .,:;!?'\"()–-")
    return w if len(w) >= 4 and w not in NIE and not re.search(r"\d", w) else ""


def namen(feed=None):
    """Bekannte Namen: Spieler (aus News und Ergebnissen), Teams (Liga-Tabellen, Kurznamen), deutsche Klubs."""
    feed = feed if feed is not None else _load(os.path.join(HERE, "site", "feed.json"), {})
    ns = set()
    for it in feed.get("items", []):
        for n in (it.get("german") or []) + (it.get("stars") or []):
            if "bezug" not in n.lower():
                ns.add(_key(n.split()[-1]))
    for p in feed.get("germanLines", []) + feed.get("topLines", []):
        ns.add(_key(p["name"].split()[-1]))
    for g in feed.get("results", []):
        for p in g.get("top", []):
            ns.add(_key(p["name"].split()[-1]))
    for t in _load(os.path.join(HERE, ".cache", "teams.json"), {}).get("teams", []):
        ns.add(_key(t.get("kurz") or t["name"].split()[-1]))
    for v in _load(os.path.join(HERE, ".cache", "kurznamen.json"), {}).values():
        ns.add(_key(v))
    cfg = _load(os.path.join(HERE, "config.json"), {})
    for k in cfg.get("german_clubs", {}):
        ns.add(_key(k.split()[-1]))
    for k in cfg.get("results", {}).get("german_players", {}):
        ns.add(_key(k.split()[-1]))
    ns.discard("")
    return ns


def woerter(text):
    return {_key(w) for w in re.split(r"[\s/,:;!?()„“\"–]+|-(?=[A-ZÄÖÜ])", text or "")} - {""}


def hitze(feed, ns=None, stunden=48):
    """Name → (Hitze 0–1, Beispiel-Schlagzeile) aus den News der letzten zwei Tage."""
    ns = ns or namen(feed)
    jetzt = datetime.now(timezone.utc)
    h, bsp = {}, {}
    for it in feed.get("items", []):
        try:
            alt = (jetzt - datetime.fromisoformat(it["time"].replace("Z", "+00:00"))).total_seconds() / 3600
        except Exception:
            alt = 0
        if alt > stunden:
            continue
        fb = it.get("fb") or {}
        g = fb.get("grade") or 0
        w = (it.get("score") or 0) / 100 * (2 if g and g <= 2 else 0 if g >= 5 or fb.get("removed") else 1)
        if not w:
            continue
        titel = it.get("aiTitle") or it.get("title", "")
        ks = (woerter(titel) | {_key(n.split()[-1]) for n in (it.get("german") or []) + (it.get("stars") or [])}) & ns
        for k in ks:
            h[k] = h.get(k, 0) + w
            if k not in bsp or w > bsp[k][0]:
                bsp[k] = (w, titel)
    return {k: (round(min(1.0, v / 4), 2), bsp[k][1]) for k, v in h.items() if v >= 0.6}  # eine einzelne Randmeldung zählt nicht


def plan_begriffe(db=None, ns=None, heute=None):
    """Name → Titel des geplanten Themas (gestern bis +7 Tage, ohne Online-Artikel; dazu markierte Ideen)."""
    db = db if db is not None else _load(os.path.join(HERE, "data", "plan.json"), {})
    ns = ns or namen()
    heute = heute or date.today()
    von, bis = (heute - timedelta(days=1)).isoformat(), (heute + timedelta(days=7)).isoformat()
    out = {}
    for e in (db.get("eintraege") or {}).values():
        if e.get("geloescht") or not e.get("titel") or e.get("online"):
            continue
        d = e.get("datum", "")
        if not (von <= d <= bis or d == "speicher" and e.get("prio")):
            continue
        if re.match(r"Übertragung |Nachdreh:", e["titel"]):  # Routine, kein eigenes Thema
            continue
        ks = woerter(e["titel"]) | {_key(str(f).split(":", 1)[1].split()[-1]) for f in e.get("feat") or [] if re.match(r"(ger|team|spieler|star):", str(f))}
        for k in ks & ns:
            out.setdefault(k, e["titel"])
    return out


if __name__ == "__main__":
    f = _load(os.path.join(HERE, "site", "feed.json"), {})
    n = namen(f)
    print(len(n), "Namen")
    print("Hitze:", sorted(((v[0], k) for k, v in hitze(f, n).items()), reverse=True)[:12])
    print("Plan:", plan_begriffe(ns=n))
