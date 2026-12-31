"""Lauf-Status für die Kopfzeile der Seite (site/status.json).

Sammelt am Ende jedes Datenlaufs, was still schiefgegangen ist – Schritte, die bei Fehlern weiterlaufen
(„|| echo …“ im Workflow schreibt den Namen nach .lauf_fehler), veraltete Dateien, Claude ohne Zugang,
ausgefallene Quellen. Die Seite zeigt nur dann einen kleinen Hinweis, wenn hier etwas steht.
Bekannte, gewollte Ausfälle (basketball-world.news sperrt GitHub-Runner, HoopsHype sperrt Bots) zählen nicht.
"""
import json, os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "site")
BER = ZoneInfo("Europe/Berlin")
NOW = datetime.now(BER)


def load(name):
    try:
        return json.load(open(os.path.join(SITE, name), encoding="utf-8"))
    except Exception:
        return None


def zeit(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=BER)
    except Exception:
        return None


def pruefen(fehler_datei=os.path.join(HERE, ".lauf_fehler")):
    w = []
    try:
        for ln in open(fehler_datei, encoding="utf-8"):
            if ln.strip():
                w.append({"was": ln.strip(), "art": "schritt", "text": "Neue Seitenfassung fehlerhaft, die vorherige bleibt online" if ln.strip() == "Seitentest"
                          else ln.strip() + " ist in diesem Lauf fehlgeschlagen"})
    except FileNotFoundError:
        pass
    # Dateien, die jeder Lauf neu schreibt
    for datei, name, feld in (("themen.json", "Themen-Radar", "stand"), ("ereignisse.json", "Ereignis-Kalender", "stand"), ("plan.json", "Themenplan", "stand")):
        d = load(datei)
        t = zeit((d or {}).get(feld))
        if any(x["was"] == name for x in w):
            continue   # Schritt schon als fehlgeschlagen gemeldet
        if not t:
            w.append({"was": name, "art": "datei", "text": name + ": keine Daten"})
        elif NOW - t > timedelta(hours=3):
            w.append({"was": name, "art": "datei", "text": "%s seit %s nicht aktualisiert" % (name, t.astimezone(BER).strftime("%d.%m. %H:%M Uhr"))})
    # Briefing: ab 7 Uhr sollte das heutige da sein
    b = load("briefing.json") or {}
    if NOW.hour >= 7 and b.get("date") != NOW.date().isoformat():
        w.append({"was": "Morgen-Briefing", "art": "datei", "text": "Morgen-Briefing von heute fehlt (letztes: %s)" % (b.get("date") or "keins")})
    feed = load("feed.json") or {}
    s = feed.get("summaryStatus") or {}
    if s.get("fehler") or s.get("hinweis"):
        w.append({"was": "Claude", "art": "ki", "text": "KI-Zusammenfassungen ausgefallen: " + str(s.get("fehler") or s.get("hinweis"))[:120]})
    j = feed.get("judgeStatus") or {}
    if j.get("fehler") and not j.get("neu_beurteilt") and j.get("offen", 99) >= 10:  # nicht schon wegen einzelner Themen warnen
        w.append({"was": "KI-Auswahl", "art": "ki", "text": "KI-Auswahl ausgefallen, ungeprüfte Themen bleiben im Feed: " + str(j["fehler"])[:100]})
    ok, failed = feed.get("sourcesOk") or [], feed.get("sourcesFailed") or []
    if len(failed) >= 5 or ok and len(failed) > 0.2 * (len(ok) + len(failed)):
        w.append({"was": "Quellen", "art": "quellen", "text": "%d News-Quellen nicht erreichbar" % len(failed)})
    for k, v in (feed.get("resultSources") or {}).items():
        if k != "bbw" and isinstance(v, str) and "fehler" in v.lower():  # bbw: 403 für GitHub-Runner, bewusst respektiert
            w.append({"was": "Ergebnisse " + k.upper(), "art": "quellen", "text": "Ergebnisse %s: %s" % (k.upper(), v[:100])})
    return {"stand": NOW.isoformat(timespec="minutes"), "warnungen": w}


if __name__ == "__main__":
    out = pruefen()
    json.dump(out, open(os.path.join(SITE, "status.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("Lauf-Status:", len(out["warnungen"]), "Hinweise", "; ".join(x["text"] for x in out["warnungen"])[:300])
