"""Push-Nachrichten aufs Handy über ntfy (kostenlose App für iOS/Android, Thema abonnieren: <feedback-topic>-push).

Geschickt wird:
- Breaking News (sofort, hohe Priorität, auch nachts),
- frische Themen ab Score 85, die noch nicht bei uns online sind (7 bis 23 Uhr),
- einmal am Tag das Morgen-Briefing, sobald es steht (ab 6 Uhr),
- Meilensteine, die gerade passiert sind („LeBron jetzt Platz 5 der Steals-Liste, Update von 1072693 fällig“), 7 bis 23 Uhr.
Jedes Thema nur einmal, höchstens 4 Nachrichten je Lauf. Gemerkt wird in data/push_state.json.
Der allererste Lauf verschickt nichts, sondern merkt sich nur den Stand (sonst käme eine Flut).
"""
import json, os, time, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "data", "push_state.json")
FEED = os.path.join(HERE, "site", "feed.json")
BRIEF = os.path.join(HERE, "data", "briefing.json")
EREIG = os.path.join(HERE, "site", "ereignisse.json")  # Ereignis-Radar (ereignisse.py)
SITE = "https://julost161.github.io/bbw-newsradar/"
MIN_SCORE = 85
MAX_PER_RUN = 4


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def send(topic, title, message, click, priority=3, tags=None):
    body = {"topic": topic, "title": title[:120], "message": message[:400], "click": click, "priority": priority}
    if tags:
        body["tags"] = tags
    req = urllib.request.Request("https://ntfy.sh/", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "User-Agent": "bbw-newsradar"})
    urllib.request.urlopen(req, timeout=15).read()


def real_link(x):
    if "news.google." not in (x.get("link") or ""):
        return x.get("link") or SITE
    return next((s["link"] for s in x.get("sources", []) if s.get("link") and "news.google." not in s["link"]), x.get("link") or SITE)


def ids(x):
    """Die Karte und alle Doppelten, die in ihr aufgegangen sind (dedupe.endpruefung)."""
    return [x["id"]] + (x.get("auch") or [])


def run():
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    topic = cfg["feedback"]["topic"] + "-push"
    feed = load(FEED, {})
    items = feed.get("items", [])
    now = datetime.now(ZoneInfo("Europe/Berlin"))
    st = load(STATE, None)
    first = st is None
    st = st or {"sent": {}}
    cut = time.time() - 4 * 86400
    st["sent"] = {k: v for k, v in st["sent"].items() if v > cut}
    todo = []
    for x in items:
        if any(i in st["sent"] for i in ids(x)):
            for i in ids(x): st["sent"].setdefault(i, time.time())  # später aufgegangene Doppelte gelten auch als verschickt
            continue
        if x.get("covered"):
            continue
        fresh = (x.get("firstSeenH") or 99) <= 3
        if x.get("breaking") and fresh:
            todo.append(("breaking", x))
        elif x["score"] >= MIN_SCORE and fresh and 7 <= now.hour < 23 and x.get("type") != "Leistung":
            todo.append(("top", x))
    b = load(BRIEF, {})
    brief_due = b.get("date") == now.strftime("%Y-%m-%d") and st.get("brief") != b.get("date")
    ev = [e for e in load(EREIG, {}).get("ereignisse", []) if e.get("jetzt") and "ev:" + e["id"] not in st["sent"]]
    if "ev_seeded" not in st:  # Ereignis-Pushes neu: bisherigen Stand merken
        for e in ev:
            st["sent"]["ev:" + e["id"]] = time.time()
        st["ev_seeded"] = 1; ev = []
    if first:  # Stand merken, nichts verschicken
        for _, x in todo:
            st["sent"].update({i: time.time() for i in ids(x)})
        st["brief"] = b.get("date")
        json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
        print("Push: Startstand gemerkt,", len(todo), "Themen")
        return
    n = 0
    for kind, x in sorted(todo, key=lambda t: (t[0] != "breaking", -t[1]["score"]))[:MAX_PER_RUN]:
        title = x.get("aiTitle") or x["title"]
        ger = ", ".join((x.get("german") or [])[:2])
        msg = "%s · Score %d%s" % (x.get("source", ""), x["score"], " · " + ger if ger else "")
        if x.get("summary"):
            msg = x["summary"][:260] + "\n" + msg
        try:
            if kind == "breaking":
                send(topic, "BREAKING: " + title, msg, real_link(x), priority=5, tags=["rotating_light"])
            else:
                send(topic, title, msg, real_link(x), priority=3, tags=["basketball"])
            st["sent"].update({i: time.time() for i in ids(x)}); n += 1
        except Exception as e:
            print("Push fehlgeschlagen:", e)
    if 7 <= now.hour < 23:
        for e in sorted(ev, key=lambda e: -e["score"])[:3]:
            sl = e.get("slide") or {}
            msg = e.get("detail", "")
            if sl.get("id"):
                msg = "Update von %s „%s“ fällig.\n" % (sl["id"], sl.get("titel", "")) + ("Headline-Vorschlag: " + e["headline"] + "\n" if e.get("headline") else "") + msg
            try:
                send(topic, "Meilenstein: " + e["titel"], msg, SITE + "?ereignisse", priority=4, tags=["trophy"])
                st["sent"]["ev:" + e["id"]] = time.time(); n += 1
            except Exception as ex:
                print("Meilenstein-Push fehlgeschlagen:", ex)
    if brief_due:
        themes = b.get("themes") or []
        msg = (b.get("summary") or "") + ("\n" if b.get("summary") else "") + "\n".join("%d · %s" % (t["score"], t["title"]) for t in themes[:3])
        ev = b.get("ereignisse") or {}
        heute = [e["titel"] for e in ev.get("top", [])] + (["%d Slides zum Auffrischen" % ev["auffrischen"]] if ev.get("auffrischen") else [])
        if heute:
            msg += "\nHeute im Kalender: " + " · ".join(heute)
        try:
            send(topic, "Guten Morgen: das Briefing ist da", msg or "Ruhige Nacht ohne neue Top-Themen.", SITE, priority=3, tags=["sunrise"])
            st["brief"] = b.get("date"); n += 1
        except Exception as e:
            print("Briefing-Push fehlgeschlagen:", e)
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print("Push:", n, "Nachrichten an", topic)


if __name__ == "__main__":
    try:
        run()
    except Exception as e:
        print("Push nicht möglich:", e)
