"""Wochenbilanz: Wie gut hat der Score die Noten der Redaktion getroffen, und wie viele eigene Artikel hatte das Radar oben?

Läuft montags ab 6 Uhr (erster Lauf der Woche) über die vergangenen 7 Tage, ohne KI. Ergebnis in data/weekly.json,
die Website zeigt es im Fenster „KI-Erkenntnisse“. Sofort: python weekly.py --jetzt
"""
import json, os, sys, time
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
    entry = {"week": week, "at": now.isoformat(timespec="minutes"), "noten": cur, "vorwoche": prev, "abdeckung": cov}
    hist = [h for h in hist if h["week"] != week] + [entry]
    json.dump(hist[-12:], open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Wochenbilanz", week, cur, cov)


if __name__ == "__main__":
    try:
        run(force="--jetzt" in sys.argv)
    except Exception as e:
        print("Wochenbilanz fehlgeschlagen:", e)
