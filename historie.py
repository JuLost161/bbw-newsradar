"""Lernbasis aus dem Redaktions-Themenplan (Excel-Export „Themenplanung.xlsx“, ein Blatt je Woche).

Aufruf:  python3 historie.py /Pfad/zu/Themenplanung.xlsx
Liest Spalte B (die Themen) aller Wochenblätter, bestimmt für jedes Thema dieselben Merkmale wie bei eigenen
Planeinträgen (plan.entry_features: Format, Typ, deutsche Spieler, Stars, Team, Wettbewerb) und schreibt nur die
verdichteten Merkmalspunkte nach data/historie.json – keine Titel, keine Autorennamen.

Warum nicht einfach als „relevant“ ins Feedback? Fast 2.700 rein positive Signale würden jedem bekannten Merkmal
den Höchstbonus geben, dann unterscheidet der Lerner nichts mehr. Stattdessen zählt, was die Redaktion
regelmäßig macht (jüngere Wochen stärker, Halbwertszeit ein Jahr). Nur Bonus, nie Abzug – seltene Formate wie
Interviews sind selten, aber nicht unerwünscht: je Gruppe (Format, Wettbewerb, Spieler, Stars, Teams, Lage)
bekommt das häufigste Merkmal +3, die anderen nach Wurzel ihres Anteils daran.
feedback.Learner("thema") rechnet die Summe (höchstens ±8) zu den gelernten Punkten.
"""
import json, math, os, re, sys, zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
OUT = os.path.join(HERE, "data", "historie.json")
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main", "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
WD = ["MONTAG", "DIENSTAG", "MITTWOCH", "DONNERSTAG", "FREITAG", "SAMSTAG", "SONNTAG"]


def sheets(path):
    z = zipfile.ZipFile(path)
    ss = [''.join(t.text or '' for t in si.iter('{%s}t' % NS['m'])) for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si', NS)] \
        if 'xl/sharedStrings.xml' in z.namelist() else []
    rid = {r.get('Id'): r.get('Target') for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
    for sh in ET.fromstring(z.read('xl/workbook.xml')).find('m:sheets', NS):
        tgt = rid[sh.get('{%s}id' % NS['r'])].lstrip('/')
        x = ET.fromstring(z.read(tgt if tgt.startswith('xl/') else 'xl/' + tgt))
        rows = defaultdict(dict)
        for c in x.iter('{%s}c' % NS['m']):
            v, t = c.find('m:v', NS), c.get('t')
            val = ss[int(v.text)] if t == 's' and v is not None else ''.join(e.text or '' for e in c.iter('{%s}t' % NS['m'])) if t == 'inlineStr' else v.text if v is not None else None
            if val not in (None, ''):
                m = re.match(r"([A-Z]+)(\d+)", c.get('r'))
                rows[int(m.group(2))][m.group(1)] = str(val).strip()
        yield sh.get('name'), rows


def topics(path):
    """(datum, text) aus Spalte B; Blätter sind neueste zuerst und heißen z. B. „07.-13.12.“ oder „29.12.-04.01.“."""
    today = date.today()
    year, prev_m = today.year, None
    for name, rows in sheets(path):
        nums = [int(x) for x in re.findall(r"\d+", name)]
        if len(nums) == 4:
            d1, m1 = nums[0], nums[1]
        elif len(nums) == 3:
            d1, m1 = nums[0], nums[2]
        else:
            continue
        if prev_m is None and m1 == 1 and today.month == 12:
            year += 1  # Plan reicht schon ins neue Jahr
        if prev_m is not None and m1 > prev_m + 1:
            year -= 1  # Jahreswechsel rückwärts
        prev_m = m1
        try:
            start = date(year, m1, d1)
        except ValueError:
            continue
        start -= timedelta(days=start.weekday())
        cur = None
        for r in sorted(rows):
            b = rows[r].get("B", "")
            hit = next((i for i, w in enumerate(WD) if b.upper().startswith(w)), None)
            if hit is not None:
                cur = hit
            elif cur is not None and b:
                yield (start + timedelta(days=cur)), b


def entry(text):
    """Planeintrag wie von der Website: Titel ohne Autor/ID/Präfix, Format aus Präfix und Stichworten."""
    ids = re.findall(r"\b(1\d{6})\b", text)
    t = re.sub(r"\((?:[A-ZÄÖÜ][\wäöüß\-]+(?:\s*[/,&]\s*)?)+\)", "", text)  # (Autor), (Autor/Autor)
    t = re.sub(r"\b1\d{6}\b", "", t)
    low = t.lower()
    fmt = "Slide" if re.match(r"\s*slide\b", low) else "Nachdreh" if "nachdreh" in low else "Kommentar" if "kommentar" in low else \
        "Interview" if "interview" in low else "Porträt" if "porträt" in low or "portrait" in low else "SEO" if re.search(r"\bseo\b|wer zeigt|überträgt", low) else \
        "Analyse" if re.search(r"\?|analyse|check|vorschau|bilanz|krise", low) else "Story" if "story" in low else "Sonstiges"
    t = re.sub(r"^\s*slide\s*:\s*", "", t, flags=re.I)
    return {"titel": re.sub(r"\s+", " ", t).strip(" -–:"), "format": fmt, "artikel": ids[0] if ids else ""}


def build(path):
    import plan
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    th = plan.load(os.path.join(HERE, "site", "themen.json"), {})
    stars = {f[5:] for x in th.get("themen", []) for f in x.get("feat", []) if f.startswith("star:") and " " in f} \
        | {k for k in cfg.get("stars", {}) if " " in k} | {"Victor Wembanyama", "Dylan Harper"}
    monday = date.today() - timedelta(days=date.today().weekday())
    w, n, days = defaultdict(float), 0, set()
    for d, text in topics(path):
        if d >= monday:  # laufende und künftige Wochen stehen schon im Themenplan selbst
            continue
        e = entry(text)
        if len(e["titel"]) < 4:
            continue
        rec = 0.5 ** ((date.today() - d).days / 365)
        for f in set(plan.entry_features(cfg, e, stars)):
            if f != "quelle:plan":
                w[f] += rec
        n += 1
        days.add(d)
    groups = defaultdict(dict)
    for f, v in w.items():
        if f.startswith("typ:") or f == "fmt:Sonstiges":
            continue  # Typ und „Sonstiges“ lassen sich aus alten Titeln nicht sicher bestimmen
        groups[f.split(":")[0]][f] = v
    pts = {}
    for g, fs in groups.items():
        top = max(fs.values())
        for f, v in fs.items():
            p = 3 * math.sqrt(v / top) if v >= 1 else 0
            if p >= 0.3:
                pts[f] = round(p, 1)
    out = {"stand": date.today().isoformat(), "themen": n, "tage": len(days), "von": min(days).isoformat(), "bis": max(days).isoformat(),
           "punkte": dict(sorted(pts.items(), key=lambda kv: -kv[1]))}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    return out


if __name__ == "__main__":
    o = build(sys.argv[1])
    print("Historie:", o["themen"], "Themen", o["von"], "bis", o["bis"], "·", len(o["punkte"]), "Merkmale")
