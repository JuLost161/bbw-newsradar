"""Redaktions-Feedback sammeln und daraus lernen.

Die Website schickt jeden Klick („Umgesetzt“, „Relevant, keine Kapazität“, „Nicht relevant“)
als kurze Nachricht an einen ntfy.sh-Kanal. Dieser Kanal hält Nachrichten 12 Stunden vor.
`python feedback.py pull` holt neue Nachrichten ab und speichert sie dauerhaft in
data/feedback.json (der GitHub-Lauf committet die Datei).

Lernen: Für jedes Merkmal (Wettbewerb, Nachrichtentyp, deutscher Spieler/Klub, Quelle, Team …)
wird gezählt, wie oft Themen damit als relevant (umgesetzt oder „keine Kapazität“) bzw. als
nicht relevant markiert wurden. Daraus entsteht ein Lernwert von -15 bis +15 Punkten.
„Keine Kapazität“ zählt als relevant: Das Thema war gut, es fehlte nur die Zeit.
"""
import json, os, sys, time, urllib.request
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "feedback.json")
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
TOPIC = CFG["feedback"]["topic"]
WEIGHT = {"done": 1.0, "later": 0.8, "no": -1.0}  # Vorzeichen: relevant (+) / nicht relevant (-)
LABELS = {"done": "Umgesetzt", "later": "Relevant, keine Kapazität", "no": "Nicht relevant"}


def load():
    try:
        return json.load(open(PATH, encoding="utf-8"))
    except Exception:
        return {"since": 0, "events": []}


def pull():
    db = load()
    url = "https://ntfy.sh/%s/json?poll=1&since=%s" % (TOPIC, db.get("since") or "12h")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "bbw-newsradar"}), timeout=20) as r:
        lines = r.read().decode("utf-8").splitlines()
    known = {e.get("mid") for e in db["events"]}
    new = 0
    for ln in lines:
        try:
            m = json.loads(ln)
            if m.get("event") != "message" or m["id"] in known:
                continue
            e = json.loads(m["message"])
            if e.get("label") not in (*WEIGHT, "clear") or not e.get("id"):
                continue
            db["events"].append({"mid": m["id"], "t": m["time"], "id": str(e["id"])[:40], "kind": e.get("kind", "news"),
                                 "label": e["label"], "feat": [str(f)[:80] for f in e.get("feat", [])][:20],
                                 "title": str(e.get("title", ""))[:200], "score": e.get("score"), "who": str(e.get("who", ""))[:30]})
            db["since"] = max(int(db.get("since") or 0), int(m["time"]))
            new += 1
        except Exception:
            continue
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    json.dump(db, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(new, "neue Rückmeldungen,", len(db["events"]), "insgesamt")
    return new


def latest(db=None):
    """Letzte Markierung je Thema (clear = zurückgenommen)."""
    db = db or load()
    last = {}
    for e in sorted(db["events"], key=lambda e: e["t"]):
        last[e["id"]] = e
    return {k: v for k, v in last.items() if v["label"] != "clear"}


class Learner:
    def __init__(self, kind):
        self.state = {k: v for k, v in latest().items() if v.get("kind", "news") == kind}
        pos = neg = 0.0
        self.f = defaultdict(lambda: [0.0, 0.0])
        for e in self.state.values():
            w = WEIGHT[e["label"]]
            for ft in set(e["feat"]):
                self.f[ft][0 if w > 0 else 1] += abs(w)
            pos += max(w, 0); neg += max(-w, 0)
        self.n = pos + neg
        self.r0 = (pos + 1) / (self.n + 2)

    def adjust(self, feats):
        """Lernwert in Punkten (-15..+15) und die stärksten Gründe."""
        if self.n < 3:
            return 0, []
        m, out = 4.0, []
        for ft in set(feats):
            p, n = self.f.get(ft, (0, 0))
            if p + n < 1:
                continue
            rate = (p + m * self.r0) / (p + n + m)
            out.append((ft, 30 * (rate - self.r0)))
        total = max(-15, min(15, sum(d for _, d in out)))
        out.sort(key=lambda x: -abs(x[1]))
        return round(total, 1), [(ft, round(d, 1)) for ft, d in out[:3] if abs(d) >= 0.5]

    def mark(self, item_id):
        e = self.state.get(item_id)
        return {"label": e["label"], "t": e["t"]} if e else None


if __name__ == "__main__":
    if sys.argv[1:] == ["pull"]:
        try:
            pull()
        except Exception as e:
            print("Feedback nicht abrufbar:", e)
