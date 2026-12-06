"""Merkliste über Geräte hinweg abgleichen.

Die Website schickt jedes Merken/Entfernen als kleine Nachricht an den ntfy-Kanal "<feedback-topic>-merk"
({"p": Name, "id": Thema, "on": true/false, "title", "link", "source", "t": Zeit in ms}). ntfy hält Nachrichten nur
12 Stunden vor; dieses Skript holt sie bei jedem Lauf ab, speichert den letzten Stand je Person und Thema dauerhaft
in data/merk.json und legt ihn als site/merk.json für die Website ab. Die Website verbindet diesen Stand mit den
Nachrichten der letzten 12 Stunden, damit Änderungen sofort auf allen Geräten erscheinen.
"""
import json, os, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "data", "merk.json")
OUT = os.path.join(HERE, "site", "merk.json")
TOPIC = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))["feedback"]["topic"] + "-merk"
KEEP_DAYS, TOMB_DAYS = 21, 3


def run():
    try:
        db = json.load(open(PATH, encoding="utf-8"))
    except Exception:
        db = {"people": {}}
    url = "https://ntfy.sh/%s/json?poll=1&since=12h" % TOPIC
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "bbw-newsradar"}), timeout=20) as r:
        lines = r.read().decode("utf-8").splitlines()
    new = 0
    for ln in lines:
        try:
            m = json.loads(ln)
            if m.get("event") != "message":
                continue
            e = json.loads(m["message"])
            p, iid, t = str(e["p"]).strip().lower()[:40], str(e["id"])[:40], int(e["t"])
            if not p or not iid:
                continue
            cur = db["people"].setdefault(p, {}).get(iid)
            if cur and cur["t"] >= t:
                continue
            db["people"][p][iid] = {"on": bool(e.get("on")), "t": t, "title": str(e.get("title", ""))[:200],
                                     "link": str(e.get("link", ""))[:500], "source": str(e.get("source", ""))[:80], "score": e.get("score") if isinstance(e.get("score"), (int, float)) else None}
            new += 1
        except Exception:
            continue
    now = time.time() * 1000
    for p, items in list(db["people"].items()):
        for iid, v in list(items.items()):
            age = (now - v["t"]) / 864e5
            if age > (KEEP_DAYS if v["on"] else TOMB_DAYS):
                del items[iid]
        if not items:
            del db["people"][p]
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    json.dump(db, open(PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    json.dump(db, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print(new, "Merklisten-Änderungen,", sum(len(v) for v in db["people"].values()), "Einträge,", len(db["people"]), "Personen")


if __name__ == "__main__":
    run()
