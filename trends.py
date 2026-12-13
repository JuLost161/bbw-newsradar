"""Google Trends Deutschland: Wonach wird gerade gesucht? Themen, deren Spieler, Team oder Stichwort unter den
aktuellen Suchtrends steht, bekommen einen Hinweis auf der Karte (x['trendDE']). Öffentlicher RSS-Feed
trends.google.com/trending/rss?geo=DE, ein Abruf je Lauf; die Trends der letzten 36 Stunden werden gemerkt."""
import html, json, os, re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "trends.json")
URL = "https://trends.google.com/trending/rss?geo=DE"
ZU_ALLGEMEIN = {"basketball", "basket", "sport", "news", "heute", "live", "spiel", "wetter"}


def load(fetch, now):
    try:
        db = json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        db = {}
    status = {}
    try:
        x = fetch(URL)
        x = x.decode("utf-8", "replace") if isinstance(x, bytes) else x
        for it in re.findall(r"(?s)<item>(.*?)</item>", x):
            q = html.unescape((re.search(r"<title>(.*?)</title>", it) or [None, ""])[1]).strip()
            tr = (re.search(r"<ht:approx_traffic>(.*?)</ht:approx_traffic>", it) or [None, ""])[1]
            pd = (re.search(r"<pubDate>(.*?)</pubDate>", it) or [None, ""])[1]
            news = [html.unescape(n) for n in re.findall(r"<ht:news_item_title>(.*?)</ht:news_item_title>", it)][:3]
            try:
                t = parsedate_to_datetime(pd).astimezone(timezone.utc).isoformat()
            except Exception:
                t = now.isoformat()
            if q:
                db[q.lower()] = {"q": q, "traffic": tr, "time": t, "news": news}
        status["abgerufen"] = True
    except Exception as e:
        status["fehler"] = str(e)[:100]
    db = {k: v for k, v in db.items() if now - datetime.fromisoformat(v["time"]) < timedelta(hours=36)}
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(db, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    status["trends"] = len(db)
    return list(db.values()), status


def match(items, trends):
    """Markiert Themen, deren Text einen Suchbegriff enthält oder deren Spieler im Suchbegriff vorkommt."""
    terms = [t for t in trends if len(t["q"]) >= 4 and t["q"].lower() not in ZU_ALLGEMEIN]
    n = 0
    for x in items:
        txt = " ".join([x["title"], x.get("aiTitle") or "", x.get("summary") or ""] + [s["title"] for s in x["sources"][:4]]).lower()
        namen = [g.lower() for g in x.get("german", []) + x.get("stars", []) if len(g) >= 5]
        best = None
        for t in terms:
            q = t["q"].lower()
            # einzelne Wörter (z. B. „wagner“) nur, wenn sie der Nachname eines Spielers des Themas sind
            if " " not in q.strip() and q not in {g.split()[-1] for g in namen}: continue
            if re.search(r"(?<!\w)" + re.escape(q) + r"(?!\w)", txt) or any(re.search(r"(?<!\w)" + re.escape(g) + r"(?!\w)", q) for g in namen):
                if not best or _num(t["traffic"]) > _num(best["traffic"]):
                    best = t
        if best:
            x["trendDE"] = {"q": best["q"], "traffic": best["traffic"]}; n += 1
    return n


def _num(tr):
    m = re.match(r"([\d.,]+)\s*([KkMm]?)", tr or "")
    if not m: return 0
    v = float(m.group(1).replace(".", "").replace(",", "."))
    return v * (1000 if m.group(2) in "Kk" and m.group(2) else 1e6 if m.group(2) in "Mm" and m.group(2) else 1)
