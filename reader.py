"""Leserzahlen: Die Redaktion fügt auf der Website die besten Artikel eines Tages ein (aus dem Analyseportal kopiert).

Die Seite schickt den Text an den ntfy-Kanal "<feedback-topic>-top". Bei jedem Lauf holt dieses Skript neue Einträge ab,
lässt Claude daraus eine Liste (Titel, Aufrufe) machen und speichert sie in data/reader.json.
Genutzt wird das so:
- feedback.Learner: Radar-Themen, die zu einem Leser-Hit geführt haben, zählen wie Note 1 (Top 5) bzw. Note 2
- rules.py: Die Tagesanalyse sieht die Leser-Hits der letzten 14 Tage und leitet Muster ab
- judge.py: Das KI-Urteil kennt die Leser-Hits der letzten 7 Tage
"""
import json, os, re, sys, urllib.request
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "reader.json")
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
TOPIC = CFG["feedback"]["topic"] + "-top"

SYSTEM = """Du bekommst einen aus einem Analyseportal kopierten Text mit den meistgelesenen Artikeln von basketball-world.news an einem Tag.
Lies daraus die Artikel in der Reihenfolge der Liste: titel (genau wie im Text, ohne Rang, Zahlen, URL-Reste und ohne den Zusatz "| basketball-world")
und aufrufe (Seitenaufrufe als Zahl, 0 wenn keine erkennbar).
news: true für Nachrichten mit aktuellem Anlass (Meldungen, Transfers, Verletzungen, Rekorde, Aussagen und O-Töne von Spielern oder Trainern, Gerüchte),
false für Features, Analysen und Kommentare ohne konkreten Nachrichtenanlass, Rankings, "Gewinner und Verlierer", SEO- und Service-Stücke
(z. B. "Wer zeigt … live im TV und Stream?") und Erklärstücke. Nur news = true ist für den Newsradar relevant.
Ignoriere Startseite, Rubrikenseiten, Liveticker-Übersichten und Kopfzeilen. Höchstens 30 Artikel."""
SCHEMA = {"type": "object", "properties": {"artikel": {"type": "array", "items": {"type": "object", "properties": {
    "titel": {"type": "string"}, "aufrufe": {"type": "integer"}, "news": {"type": "boolean"}}, "required": ["titel", "aufrufe", "news"], "additionalProperties": False}}},
    "required": ["artikel"], "additionalProperties": False}


def load():
    try:
        return json.load(open(PATH, encoding="utf-8"))
    except Exception:
        return {"since": 0, "days": {}}


def _words(t):
    return set(w for w in re.findall(r"[a-zäöüß0-9]{4,}", t.lower()))


def same(a, b):
    """Gleicher Artikel? (Titel aus dem Portal sind manchmal gekürzt oder leicht anders)"""
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / min(len(wa), len(wb)) >= 0.7


def pull():
    db = load()
    url = "https://ntfy.sh/%s/json?poll=1&since=%s" % (TOPIC, db.get("since") or "12h")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "bbw-newsradar"}), timeout=20) as r:
        msgs = [json.loads(l) for l in r.read().decode("utf-8").splitlines() if l.strip()]
    msgs = [m for m in msgs if m.get("event") == "message"]
    if not msgs:
        print("Leserzahlen: nichts Neues"); return
    import llm
    for m in msgs:
        try:
            e = json.loads(m["message"])
            day = str(e.get("day", ""))[:10]
            datetime.fromisoformat(day)
            text = str(e.get("text", ""))[:6000]
        except Exception:
            continue
        items = []
        if llm.available():
            try:
                items = [{"titel": a["titel"][:200], "aufrufe": max(0, int(a["aufrufe"])), "news": bool(a.get("news", True))}
                         for a in llm.ask_json(SYSTEM, text, SCHEMA).get("artikel", []) if a.get("titel")][:30]
            except Exception as ex:
                print("Leserzahlen nicht gelesen:", ex)
        if not items:  # Rückfall ohne KI: je Zeile Titel und die größte Zahl
            for ln in text.splitlines():
                nums = [int(n.replace(".", "")) for n in re.findall(r"\d{1,3}(?:\.\d{3})+|\d+", ln)]
                t = re.sub(r"^\s*\d+[.)]?\s*|[\d.\s|;\t]+$", "", ln).strip()
                if len(t) > 15 and nums:
                    items.append({"titel": t[:200], "aufrufe": max(nums) if nums else 0})
            items = items[:30]
        if items:
            db["days"][day] = {"at": m["time"], "items": items}
        db["since"] = max(int(db.get("since") or 0), int(m["time"]))
    cut = (datetime.now() - timedelta(days=60)).date().isoformat()
    db["days"] = {d: v for d, v in sorted(db["days"].items()) if d >= cut}
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    json.dump(db, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Leserzahlen:", {d: len(v["items"]) for d, v in db["days"].items()})


def recent(days=14):
    """Nur Nachrichten (keine Features/SEO-Stücke); Rang innerhalb der Nachrichten des Tages bzw. der Woche."""
    cut = (datetime.now() - timedelta(days=days)).date().isoformat()
    out = []
    for d, v in sorted(load()["days"].items()):
        if d >= cut:
            out += [(d, i, a) for i, a in enumerate([a for a in v["items"] if a.get("news", True)])]
    return out


def hits_for_learning():
    """Radar-Themen (aus data/coverage.json), deren Artikel unter den Leser-Hits waren: Top 5 -> Note 1, sonst Note 2."""
    try:
        cov = json.load(open(os.path.join(HERE, "data", "coverage.json"), encoding="utf-8"))
    except Exception:
        cov = []
    out = []
    for d, rank, a in recent(30):
        c = next((c for c in cov if same(a["titel"], c["bbw"])), None)
        if c:
            out.append({"id": c["id"], "grade": 1 if rank < 5 else 2, "feat": c.get("feat", []), "parts": c.get("parts", {})})
    return out


if __name__ == "__main__":
    try:
        pull()
    except Exception as e:
        print("Leserzahlen nicht abrufbar:", e)
