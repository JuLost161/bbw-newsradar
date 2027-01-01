"""Redaktions-Feedback sammeln und daraus lernen.

Die Website schickt jede Bewertung (Schulnote 1 = sehr relevant … 6 = überhaupt nicht relevant,
optional mit Kommentar) als kurze Nachricht an einen ntfy.sh-Kanal, der Nachrichten 12 Stunden
vorhält. `python feedback.py pull` holt neue Nachrichten ab und speichert sie dauerhaft in
data/feedback.json (der GitHub-Lauf committet die Datei).

Gelernt wird auf drei Wegen, alle ohne KI-Schlüssel:
1. Merkmale: Für jedes Merkmal (Wettbewerb, Nachrichtentyp, deutscher Spieler/Klub, Quelle, Star)
   wird gezählt, wie gut Themen damit benotet wurden -> Lernwert -15 … +15 Punkte je Thema.
2. Gewichte: Aus allen Noten wird per Ausgleichsrechnung bestimmt, wie stark die Bausteine
   (Deutscher Bezug, Wettbewerb, Typ, Star, Quelle, Bestätigung) zählen sollen (Faktor 0,5 … 1,6).
   Ohne Daten bleibt alles bei 1; die Standardgewichte wirken wie 20 Bewertungen Vorwissen.
3. Regeln: data/rules.json enthält Regeln aus den Kommentaren („Nets nur mit Moritz Wagner“).
   Mit ANTHROPIC_API_KEY leitet rules.py sie automatisch ab, sonst per Hand bzw. auf Zuruf.
"""
import json, os, sys, urllib.request
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "feedback.json")
RULES = os.path.join(HERE, "data", "rules.json")
MANUAL = os.path.join(HERE, "data", "rules_manual.json")
COVER = os.path.join(HERE, "data", "coverage.json")  # Themen, die basketball-world.news tatsächlich umgesetzt hat
IMPLICIT = 0.5  # ein umgesetztes Thema zählt halb so viel wie eine Redaktionsnote
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
TOPIC = CFG["feedback"]["topic"]
OLD = {"done": 2, "later": 2, "no": 5}  # alte Knöpfe -> Note
COMPONENTS = ["G", "K", "T", "S", "Q", "C"]
NEUTRAL = {"Keine Zeit", "Schon abgedeckt"}  # Verwerfen aus Kapazitätsgründen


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
            grade = e.get("grade")
            grade = int(grade) if grade not in (None, "") and str(grade).isdigit() and 0 <= int(grade) <= 6 else None  # 0 = zurückgenommen
            done = e.get("done") if isinstance(e.get("done"), bool) else None  # „von uns umgesetzt“ (manuell)
            removed = e.get("removed") if isinstance(e.get("removed"), bool) else None  # aus den Vorschlägen gestrichen
            reasons = [str(r)[:40] for r in e.get("reasons", []) if isinstance(r, str)][:6] if isinstance(e.get("reasons"), list) else None
            if not e.get("id") or (grade is None and done is None and removed is None and not e.get("comment") and reasons is None and e.get("label") not in (*OLD, "clear", "accept", "reject")):
                continue
            parts = {k: float(v) for k, v in (e.get("parts") or {}).items() if k in COMPONENTS + ["R"] and isinstance(v, (int, float))}
            db["events"].append({"mid": m["id"], "t": m["time"], "id": str(e["id"])[:40], "kind": e.get("kind", "news"),
                                 "grade": grade, "label": e.get("label"), "comment": str(e.get("comment") or "")[:500],
                                 "feat": [str(f)[:80] for f in e.get("feat", [])][:30], "parts": parts,
                                 "title": str(e.get("title", ""))[:200], "score": e.get("score"), "done": done, "removed": removed,
                                 "reasons": reasons, "ki": e.get("ki") if e.get("ki") in (1, 2, 3, 4, 5, 6) else None})
            db["since"] = max(int(db.get("since") or 0), int(m["time"]))
            new += 1
        except Exception:
            continue
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    json.dump(db, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(new, "neue Rückmeldungen,", len(db["events"]), "insgesamt")
    return new


def latest(db=None):
    """Aktueller Stand je Thema: letzte Note und letzter Kommentar (zurückgenommen -> entfernt)."""
    db = db or load()
    state = {}
    for e in sorted(db["events"], key=lambda e: e["t"]):
        if e.get("kind") == "runde":  # Bewertungsrunde (runde.py): eigenes Lernmaterial, wirkt nicht auf Score, Regeln und Feed
            continue
        s = state.setdefault(e["id"], {"id": e["id"], "kind": e.get("kind", "news"), "grade": None, "comment": "",
                                       "feat": [], "parts": {}, "title": "", "t": 0, "ct": 0, "done": False, "dt": 0, "removed": False, "rt": 0, "reasons": []})
        if e.get("label") == "clear" or e.get("grade") == 0:
            s["grade"] = None
        elif e.get("grade"):
            s["grade"] = e["grade"]
        elif e.get("label") in OLD:
            s["grade"] = OLD[e["label"]]
        if e.get("comment"):
            s["comment"], s["ct"] = e["comment"], e["t"]
        if e.get("reasons") is not None:  # Schnellgründe zum Antippen (nur wenn mitgeschickt; leere Liste = zurückgenommen)
            s["reasons"] = e["reasons"]
        if e.get("done") is not None:
            s["done"], s["dt"] = e["done"], e["t"]
        if e.get("removed") is not None:
            s["removed"], s["rt"] = e["removed"], e["t"]
        for k in ("feat", "parts", "title", "score", "ki"):
            if e.get(k):
                s[k] = e[k]
        s["t"] = e["t"]
    return {k: v for k, v in state.items() if v["grade"] or v["comment"] or v["done"] or v["removed"] or v["reasons"]}


def runde(db=None):
    """Noten der täglichen Bewertungsrunde: je Meldung die letzte, zurückgenommene (0) fallen weg."""
    db = db or load()
    noten = {}
    for e in sorted(db["events"], key=lambda e: e["t"]):
        if e.get("kind") == "runde" and e.get("grade") is not None:
            noten[e["id"]] = {"grade": e["grade"], "reasons": e.get("reasons") or [], "t": e["t"]}
    return {k: v for k, v in noten.items() if v["grade"]}


def relevance(grade):
    """Note 1 -> +1 (sehr relevant), 3,5 -> 0, 6 -> -1."""
    return (3.5 - grade) / 2.5


def _solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        if abs(M[c][c]) < 1e-9:
            return None
        for r in range(n):
            if r != c:
                f = M[r][c] / M[c][c]
                M[r] = [x - f * y for x, y in zip(M[r], M[c])]
    return [M[i][n] / M[i][i] for i in range(n)]


class Learner:
    def __init__(self, kind):
        self.state = {k: v for k, v in latest().items() if v.get("kind", "news") == kind}
        graded = [dict(e, w=1.0) for e in self.state.values() if e["grade"]]
        self.n = len(graded)
        # Von der Redaktion als umgesetzt markiert (ohne Note) = klares Zeichen „relevant“ (wie Note 2)
        graded += [{"grade": 2, "feat": e["feat"], "parts": e["parts"], "w": 1.0} for e in self.state.values() if e["done"] and not e["grade"]]
        # Aus den Vorschlägen gestrichen (ohne Note) = „überhaupt nicht relevant“ (wie Note 6)
        # Grund „Keine Zeit“ / „Schon abgedeckt“ = Kapazität, kein Relevanzurteil -> zählt nicht negativ
        graded += [{"grade": 6, "feat": e["feat"], "parts": e["parts"], "w": 1.0} for e in self.state.values()
                   if e["removed"] and not e["grade"] and not (e.get("reasons") and set(e["reasons"]) <= NEUTRAL)]
        # Leser-Hits (von der Redaktion eingetragene Top-Artikel des Tages): Top 5 wie Note 1, sonst wie Note 2
        if kind == "news":
            try:
                import reader
                hit = {h["id"]: h for h in reader.hits_for_learning() if h["id"] not in self.state}
                graded += [dict(h, w=1.0) for h in hit.values()]
                self.reader_hits = len(hit)
            except Exception:
                self.reader_hits = 0
        # Themenplan: gut gelesene Features, Analysen und Storys (Leser-Hits ohne Nachrichtenanlass) wie Note 1 bzw. 2
        if kind == "thema":
            try:
                import plan
                hit = [h for h in plan.leser_hits() if h["id"] not in self.state]
                graded += [dict(h, w=1.0) for h in hit]
                self.reader_hits = len(hit)
            except Exception:
                self.reader_hits = 0
        # Umgesetzte Artikel als stilles Signal „relevant“ (Note 2), sofern die Redaktion das Thema nicht selbst benotet hat.
        # Nicht umgesetzte Themen zählen bewusst nicht negativ, weil oft nur die Kapazität fehlt.
        self.covered = 0
        if kind == "news":
            try:
                for e in json.load(open(COVER, encoding="utf-8")):
                    if e["id"] not in self.state:
                        graded.append({"grade": 2, "feat": e.get("feat", []), "parts": e.get("parts", {}), "w": IMPLICIT})
                        self.covered += 1
            except Exception:
                pass
        self.f = defaultdict(lambda: [0.0, 0.0])
        pos = neg = 0.0
        for e in graded:
            w = relevance(e["grade"]) * e["w"]
            for ft in set(e["feat"]):
                self.f[ft][0 if w > 0 else 1] += abs(w)
            pos += max(w, 0); neg += max(-w, 0)
        self.r0 = (pos + 1) / (pos + neg + 2)
        self.done = sum(1 for e in self.state.values() if (e["done"] or e["removed"]) and not e["grade"])
        if kind == "thema":
            # Themenplan: Eigene Einträge sind fast nur positive Signale. Gegen eine neutrale Basis gemessen heißt das:
            # Was den eigenen Entscheidungen ähnelt (Format, Typ, Spieler, Team), steigt; Unbekanntes bleibt neutral.
            self.r0 = min(self.r0, 0.6)
        # Themenplan: Lernbasis aus dem Redaktions-Themenplan seit 2024 (historie.py) – was regelmäßig vorkommt, bekommt Bonus
        self.hist = {}
        if kind == "thema":
            try:
                self.hist = json.load(open(os.path.join(HERE, "data", "historie.json"), encoding="utf-8")).get("punkte", {})
            except Exception:
                pass
        self.weights = self._fit([e for e in graded if e.get("parts")])
        try:
            self.rules = [r for r in json.load(open(RULES, encoding="utf-8")) if r.get("kind", "news") == kind]
        except Exception:
            self.rules = []
        try:  # von der Redaktion übernommene Vorschläge aus der Wochenbilanz (weekly.py), bleiben dauerhaft
            self.rules += [r for r in json.load(open(MANUAL, encoding="utf-8")) if r.get("kind", "news") == kind]
        except Exception:
            pass

    def _fit(self, rows, prior=20.0):
        """Gewichte der Bausteine aus den Noten (Ridge-Regression mit Vorwissen w = 1)."""
        w = {k: 1.0 for k in COMPONENTS}
        if sum(r.get("w", 1) for r in rows) < 8:
            return w
        X = [[r["parts"].get(k, 0.0) for k in COMPONENTS] for r in rows]
        T = [20 + 70 * (6 - r["grade"]) / 5 for r in rows]  # Note 1 -> 90 Punkte Rohwert, Note 6 -> 20
        R = [r.get("w", 1.0) for r in rows]
        n = len(COMPONENTS)
        lam = [prior * max(1e-6, sum(x[k] ** 2 for x in X) / len(X)) for k in range(n)]
        A = [[sum(r * x[i] * x[j] for x, r in zip(X, R)) + (lam[i] if i == j else 0) for j in range(n)] for i in range(n)]
        b = [sum(r * x[i] * t for x, t, r in zip(X, T, R)) + lam[i] for i in range(n)]
        sol = _solve(A, b)
        if sol:
            w = {k: round(min(1.6, max(0.5, v)), 2) for k, v in zip(COMPONENTS, sol)}
        return w

    def adjust(self, feats, title=""):
        """Lernwert in Punkten (Merkmale ±15, Regeln zusätzlich) und die stärksten Gründe."""
        out = []
        if self.n + self.covered * IMPLICIT + getattr(self, "done", 0) >= 3:
            m = 4.0
            def rate(ft, ref):
                p, n = self.f.get(ft, (0, 0))
                return None if p + n < 0.5 else (p + m * ref) / (p + n + m)
            for ft in set(feats):
                # Verknüpfte Merkmale (z. B. phase:playoffs|fmt:Analyse) zählen nur, soweit sie vom Grundmerkmal abweichen
                pb, nb = self.f.get(ft.split("|", 1)[1], (0, 0)) if "|" in ft else (0, 0)
                ref = pb / (pb + nb) if pb + nb >= 0.5 else self.r0
                r = rate(ft, ref)
                if r is not None:
                    out.append((ft, 30 * (r - ref)))
        hs = sorted(((ft, self.hist[ft]) for ft in set(feats) if ft in self.hist), key=lambda x: -x[1])
        if hs:
            out.append(("Themenplan seit 2024: " + ", ".join(ft.split(":", 1)[1] for ft, _ in hs[:2]), max(-8, min(8, sum(p for _, p in hs)))))
        total = max(-15, min(15, sum(d for _, d in out)))
        fs, tl = set(feats), title.lower()
        has = lambda c: (c[6:].lower() in tl) if c.startswith("title:") else any(f.startswith(c[:-1]) for f in fs) if c.endswith(":*") else c in fs
        for r in self.rules:
            if r.get("hinweis"): continue  # Hinweis-Regeln (z. B. Klagerisiko) ändern den Score nicht, siehe hinweise()
            if all(has(c) for c in r.get("if", [])) and not any(has(c) for c in r.get("unless", [])):
                pts = max(-20, min(20, float(r.get("points", 0))))
                total += pts
                out.append(("Regel: " + r.get("reason", "")[:60], pts))
        out.sort(key=lambda x: -abs(x[1]))
        return round(total, 1), [(ft, round(d, 1)) for ft, d in out[:3] if abs(d) >= 0.5]

    def hinweise(self, feats, titles):
        """Hinweise aus Regeln mit Feld „hinweis“ (statt Punktabzug), geprüft gegen alle Schlagzeilen eines Themas."""
        fs, tl = set(feats), " | ".join(titles).lower()
        has = lambda c: (c[6:].lower() in tl) if c.startswith("title:") else any(f.startswith(c[:-1]) for f in fs) if c.endswith(":*") else c in fs
        out = []
        for r in self.rules:
            if r.get("hinweis") and all(has(c) for c in r.get("if", [])) and not any(has(c) for c in r.get("unless", [])) and r["hinweis"] not in out:
                out.append(r["hinweis"])
        return out

    def mark(self, item_id):
        e = self.state.get(item_id)
        return {"grade": e["grade"], "comment": e["comment"], "t": e["t"], "done": e["done"], "dt": e["dt"], "removed": e["removed"], "rt": e["rt"], "reasons": e.get("reasons", [])} if e else None


if __name__ == "__main__":
    if sys.argv[1:] == ["pull"]:
        try:
            pull()
        except Exception as e:
            print("Feedback nicht abrufbar:", e)
