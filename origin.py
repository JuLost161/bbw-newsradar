"""Originalquelle für HoopsHype-Meldungen.

HoopsHype bündelt fast nur Meldungen anderer Medien (Reporter-Posts auf X, ESPN, The Athletic, Stein Line …).
hoopshype.com selbst sperrt automatische Abrufe (402 „Access Restricted“, robots.txt) – daran halten wir uns und
lesen die Seiten NICHT. Stattdessen suchen wir dieselbe Meldung über die Google-News-Suche bei anderen Medien
(plus die Quellen, die der Radar ohnehin schon zum Thema gesammelt hat) und nehmen den besten Treffer:
genug gemeinsame Namen und Wörter, nicht später als HoopsHype erschienen, keine bloße Übernahme (Yahoo, MSN).

Ergebnis im Feed: item["orig"] = {"name", "title", "link"}; Zwischenspeicher .cache/origin.json (je Meldung einmal suchen).
"""
import json, os, re, time, urllib.parse
import concurrent.futures as cf
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "origin.json")
AGG = re.compile(r"hoopshype|yahoo|msn|newsbreak|youtube|ground\.news|flipboard|hoops ?rumors|fadeaway|clutchpoints|facebook|instagram|reddit|tiktok", re.I)
BASKET = re.compile(r"\b(NBA|WNBA|G League|basketball|EuroLeague|76ers|Sixers|Hawks|Celtics|Nets|Hornets|Bulls|Cavaliers|Cavs|Mavericks|Mavs|Nuggets|Pistons|Warriors|Rockets|Pacers|Clippers|Lakers|Grizzlies|Heat|Bucks|Timberwolves|Pelicans|Knicks|Thunder|Magic|Suns|Blazers|Kings|Spurs|Raptors|Jazz|Wizards)\b", re.I)
MAX_SEARCH = 20  # neue Suchen je Lauf


def _load():
    try:
        return json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        return {}


def _kern(t):
    """HoopsHype-Titel: Sprecher-Präfix („Race:“), Anführungszeichen und Auslassung weg."""
    t = re.sub(r"^[A-Z][\w.' -]{1,25}:\s+(?=[\"“'])", "", t or "")
    return re.sub(r"[“”\"…?]|\.\.\.", " ", t).strip()


def _quote_hit(kern, cand):
    """Wörtlicher Anfang des Zitats steckt im Kandidaten (typisch für den X-Post des Reporters)."""
    k = re.sub(r"\W+", " ", kern.lower()).strip()
    c = re.sub(r"\W+", " ", cand.lower())
    return len(k) >= 25 and k[:40] in c


def bewerte(hh_title, hh_time, cand, tokens, caps, quality, namen=frozenset()):
    if AGG.search(cand.get("name") or "") or not cand.get("link"):
        return None
    if cand["title"].strip(" .…") [:40] == (hh_title or "").strip(" .…")[:40]:
        return None  # wortgleich = Übernahme von HoopsHype
    t = cand.get("time")
    if isinstance(t, str):
        try:
            t = datetime.fromisoformat(t.replace("Z", "+00:00"))
        except Exception:
            t = None
    if t and hh_time and t > hh_time + timedelta(hours=1):
        return None  # das Original kann nicht nach HoopsHype kommen
    if t and hh_time and t < hh_time - timedelta(days=3):
        return None
    kern = _kern(hh_title)
    if _quote_hit(kern, cand["title"]):
        m = 10
    else:
        kc, cc = caps(kern), caps(cand["title"])
        kt, ct = tokens(kern), tokens(cand["title"])
        nc, nt = len(kc & cc), len(kt & ct)
        if nc < 1 or nc + nt < 3 or nt < 0.4 * max(1, min(len(kt), 6)):
            return None
        # Basketballbezug: Teamname/Liga im Kandidaten oder ein gemeinsamer bekannter Spielername
        if not BASKET.search(cand["title"]) and not any(w.lower() in namen for w in kc & cc):
            return None
        m = 2 * nc + nt
    q = 9 if (cand.get("name") or "").strip().lower() in ("x", "twitter", "bluesky") else quality(cand.get("name") or "", 4)
    return m * 10 + q


def _suche(kern, fetch, parse_items, caps, tokens):
    ws = [w for w in re.findall(r"[A-Za-z][\w'.-]+", kern) if len(w) > 3][:7]
    if len(ws) < 2:
        return []
    q = " ".join(ws) + " -site:hoopshype.com when:3d"
    u = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q) + "&hl=en-US&gl=US&ceid=US:en"
    out = []
    for it in parse_items(fetch(u))[:15]:
        name = it.get("gsource") or ""
        title = it["title"]
        if name and title.endswith(" - " + name):
            title = title[: -len(name) - 3]
        out.append({"name": name, "title": title, "link": it["link"], "time": it["time"]})
    return out


def finde(items, fetch, parse_items, tokens, caps, quality):
    try:
        import bruecke
        namen = bruecke.namen()
    except Exception:
        namen = set()
    cache, jetzt = _load(), datetime.now(timezone.utc)
    hh = [x for x in items if re.search(r"hoopshype", x.get("source") or "", re.I)]
    neu = [x for x in hh if x["id"] not in cache or (cache[x["id"]].get("leer") and jetzt.timestamp() - cache[x["id"]].get("t", 0) > 3 * 3600)][:MAX_SEARCH]

    def run(x):
        try:
            return x, _suche(_kern(x["title"]), fetch, parse_items, caps, tokens)
        except Exception:
            return x, []

    with cf.ThreadPoolExecutor(4) as ex:
        gefunden = dict((x["id"], r) for x, r in ex.map(run, neu))
    n = 0
    for x in hh:
        if x["id"] not in gefunden and x["id"] in cache:
            if cache[x["id"]].get("orig"):
                x["orig"] = cache[x["id"]]["orig"]; n += 1
            continue
        try:
            ht = datetime.fromisoformat(x["time"].replace("Z", "+00:00"))
        except Exception:
            ht = None
        kand = [s for s in x.get("sources") or [] if not AGG.search(s.get("name") or "")] + gefunden.get(x["id"], [])
        best = max(((bewerte(x["title"], ht, c, tokens, caps, quality, namen), c) for c in kand), key=lambda p: p[0] or -1, default=(None, None))
        if best[0]:
            c = best[1]
            x["orig"] = {"name": c["name"], "title": c["title"], "link": c["link"]}
            cache[x["id"]] = {"orig": x["orig"], "t": jetzt.timestamp()}; n += 1
        else:
            cache[x["id"]] = {"leer": True, "t": jetzt.timestamp()}
    # alte Einträge aufräumen
    cache = {k: v for k, v in cache.items() if jetzt.timestamp() - v.get("t", 0) < 5 * 86400}
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    return {"hoopshype": len(hh), "gesucht": len(neu), "mit_original": n}
