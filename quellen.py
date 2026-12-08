"""Quellen-Bilanz der letzten 7 Tage: Was liefert jede Quelle wirklich?

Bei jedem Lauf merkt sich record() je Tag und Quelle die Themen-ids, an denen die Quelle beteiligt war (Leit- oder
Zusatzquelle) und, wenn sie Leitquelle oder Erstmelder war, welche davon „wichtig“ oder „top“ wurden und welche
umgesetzt sind. bilanz() verbindet das mit euren
Noten und Streichungen aus dem Lern-Speicher. So sieht man nach einer Woche, ob eine neue Quelle Themen bringt, die ihr
gut findet, oder nur Masse. Speicher: data/quellen.json (21 Tage).
"""
import json, os
from datetime import timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "quellen.json")


def _load():
    try:
        return json.load(open(PATH, encoding="utf-8"))
    except Exception:
        return {"days": {}}


def record(out, now):
    db = _load()
    day = (now + timedelta(hours=1)).date().isoformat()  # deutscher Kalendertag (MEZ)
    D = db["days"].setdefault(day, {})
    for x in out:
        stark = x["tier"] in ("top", "wichtig")
        um = bool(x.get("covered"))
        # Verdienst (wichtig/top, umgesetzt) nur für Leitquelle und Erstmelder, nicht für jede Quelle, die nur mitläuft
        erst = min(x["sources"], key=lambda s: s["time"])["name"] if x["sources"] else x["source"]
        for src in {s["name"] for s in x["sources"]} | {x["source"]}:
            e = D.setdefault(src, {"ids": [], "stark": [], "um": []})
            if x["id"] not in e["ids"]: e["ids"].append(x["id"])
            if src not in (x["source"], erst): continue
            if stark and x["id"] not in e["stark"]: e["stark"].append(x["id"])
            if um and x["id"] not in e["um"]: e["um"].append(x["id"])
    db["days"] = dict(sorted(db["days"].items())[-21:])
    json.dump(db, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    return db


def bilanz(db, state, neu=(), tage=7):
    """state: Lern-Speicher {id: {grade, removed, done}}. neu: Quellen, die erst kürzlich dazugekommen sind."""
    days = sorted(db["days"])[-tage:]
    agg = {}
    for d in days:
        for src, e in db["days"][d].items():
            a = agg.setdefault(src, {"ids": set(), "stark": set(), "um": set()})
            a["ids"] |= set(e["ids"]); a["stark"] |= set(e["stark"]); a["um"] |= set(e["um"])
    res = []
    for src, a in agg.items():
        noten = [state[i]["grade"] for i in a["ids"] if i in state and state[i].get("grade")]
        gut = sum(1 for g in noten if g <= 2)
        gestr = sum(1 for i in a["ids"] if i in state and state[i].get("removed"))
        um = len(a["um"] | {i for i in a["ids"] if i in state and state[i].get("done")})
        n = len(a["ids"])
        # Urteil erst ab einer Woche Daten bzw. genug Themen
        if n >= 10 and not a["stark"] and not gut and not um:
            urteil = "nur Masse"
        elif gut or um or len(a["stark"]) >= 3:
            urteil = "liefert"
        else:
            urteil = ""
        res.append({"name": src, "themen": n, "stark": len(a["stark"]), "noten": len(noten),
                    "schnitt": round(sum(noten) / len(noten), 1) if noten else None, "gut": gut,
                    "gestrichen": gestr, "umgesetzt": um, "neu": src in neu, "urteil": urteil})
    res.sort(key=lambda r: (-r["neu"], -r["stark"], -r["themen"]))
    return {"tage": len(days), "von": days[0] if days else None, "quellen": res}
