"""Artikeltexte für die KI-Analyse: Beschreibung, präziser Titel, Bündelprüfung und Lernanalyse.

Für die oberen Themen und alle benoteten Themen wird die Artikelseite einmal geladen und der Anfang des Fließtexts
(höchstens 4.000 Zeichen) herausgelesen. Die Texte bleiben nur im internen Cache (.cache/articles.json) und landen
weder in feed.json noch im Repository – Ausnahme laut Redaktion: wörtliche Zitate deutscher Spieler (extras.py). Seiten mit Paywall oder Bot-Schutz liefern keinen Text; dann bleibt es bei der
Schlagzeile (kein Umgehen von Schutzmaßnahmen). Google-News-Links werden hier nicht aufgelöst.
"""
import html, json, os, re, urllib.request
import concurrent.futures as cf

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "articles.json")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
MAXLEN = 4000
CAPTION = re.compile(r"^[A-ZÄÖÜ .,'-]{3,40}\s[-–]\s[A-Z]+ \d{1,2}:|\((Photo|Foto) by|Getty Images|Imagn|USA TODAY Sports$")
SKIP = re.compile(r"cookie|newsletter|subscribe|abonn|javascript|advertis|anzeige|all rights reserved|©|sign up|log in|related:|read more|weiterlesen", re.I)


def _load():
    try:
        return json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        return {"url": {}, "id": {}}


def extract(page):
    """Anfang des Fließtexts aus den <p>-Absätzen einer Artikelseite."""
    page = re.sub(r"(?is)<(script|style|noscript|nav|footer|header|aside|form)\b.*?</\1>", " ", page)
    out, n = [], 0
    for p in re.findall(r"(?is)<p\b[^>]*>(.*?)</p>", page):
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", p))).strip()
        if len(t) < 60 or SKIP.search(t) or CAPTION.search(t):
            continue
        out.append(t); n += len(t) + 1
        if n >= MAXLEN:
            break
    text = " ".join(out)[:MAXLEN]
    return text if len(text) >= 200 else ""


def _fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        if "html" not in (r.headers.get("Content-Type") or "html"):
            return ""
        return extract(r.read(1500000).decode("utf-8", "ignore"))


def urls_of(x):
    """Direkte Links des Themas (kein Google News): erst der Hauptlink, dann die weiteren Quellen."""
    seen = []
    for u in [x.get("link", "")] + [s.get("link", "") for s in x.get("sources", [])]:
        if u.startswith("http") and "news.google." not in u and u not in seen:
            seen.append(u)
    return seen[:4]


def fetch(items):
    """Lädt fehlende Texte und hängt sie als x['_text'] an (privates Feld, wird vor dem Schreiben entfernt)."""
    db = _load()
    known = lambda x: next((db["url"][u] for u in urls_of(x) if db["url"].get(u)), "")
    todo = [x for x in items if not known(x) and any(u not in db["url"] for u in urls_of(x))][:120]
    ok = fail = 0
    def work(x):  # Quellen der Reihe nach, bis eine Text liefert (gesperrte Seiten werden nicht umgangen)
        got = {}
        for u in urls_of(x):
            if u in db["url"]:
                continue
            try:
                got[u] = _fetch(u)
            except Exception:
                got[u] = ""
            if got[u]:
                break
        return got
    with cf.ThreadPoolExecutor(8) as ex:
        for got in ex.map(work, todo):
            db["url"].update(got)
            t = any(got.values())
            ok += t; fail += not t
    have = 0
    for x in items:
        t = known(x)
        if t:
            x["_text"] = t
            db["id"][x["id"]] = {"title": x["title"], "text": t}
            have += 1
    db["url"] = dict(list(db["url"].items())[-4000:])
    db["id"] = dict(list(db["id"].items())[-4000:])
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(db, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    return {"neu_geladen": ok, "ohne_text": fail, "mit_text": have}


def anhaengen(items):
    """Hängt gespeicherte Texte an, ohne etwas zu laden."""
    ids = _load()["id"]
    for x in items:
        t = (ids.get(x["id"]) or {}).get("text")
        if t and not x.get("_text"): x["_text"] = t


def text_by_id(iid):
    return (_load()["id"].get(iid) or {}).get("text", "")


def texts_by_title():
    return {v["title"]: v["text"] for v in _load()["id"].values()}
