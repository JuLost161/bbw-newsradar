"""Prüft bei Google-News-Treffern das echte Veröffentlichungsdatum.

Google News meldet bei neu eingelesenen Altartikeln manchmal das Datum des Einlesens
statt des Erscheinens (Beispiel: NDR-Artikel vom Juni, der im Dezember als neu auftauchte).
Für die wichtigsten Themen wird deshalb der Google-Link zur Original-URL aufgelöst und das
Datum aus den Metadaten des Artikels gelesen. Ergebnisse werden in .cache/dates.json gespeichert.
"""
import html, json, os, re, urllib.request, urllib.parse
import concurrent.futures as cf
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "dates.json")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}


def _get(url, data=None, headers=None, limit=400000):
    req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.geturl(), r.read(limit).decode("utf-8", "ignore")


def gn_decode(link):
    """Google-News-Artikellink -> Original-URL (None, wenn es nicht klappt)."""
    m = re.search(r"/articles/([^?/]+)", link)
    if not m:
        return None
    gid = m.group(1)
    sg = ts = None
    for base in ("https://news.google.com/articles/%s", "https://news.google.com/rss/articles/%s"):
        final, page = _get(base % gid, limit=5000000)
        if "consent.google" in final:
            raise RuntimeError("Consent-Seite")
        sg = re.search(r'data-n-a-sg="([^"]+)"', page)
        ts = re.search(r'data-n-a-ts="([^"]+)"', page)
        if sg and ts:
            break
    if not (sg and ts):
        raise RuntimeError("keine Signatur, %d Bytes, %s" % (len(page), re.sub(r"\s+", " ", page[:80])))
    inner = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],"X","X",1,[1,1,1],1,1,null,0,0,null,0],'
             '"%s",%s,"%s"]' % (gid, ts.group(1), sg.group(1)))
    body = urllib.parse.urlencode({"f.req": json.dumps([[["Fbv4je", inner, None, "generic"]]])}).encode()
    _, resp = _get("https://news.google.com/_/DotsSplashUi/data/batchexecute", body,
                   {"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    data = json.loads(resp.split("\n\n", 1)[1])[:-2]
    return json.loads(data[0][2])[1]


DATE_RX = [r'"datePublished"\s*:\s*"([^"]+)"', r'property="article:published_time"\s+content="([^"]+)"',
           r'content="([^"]+)"\s+property="article:published_time"', r'name="date"\s+content="([^"]+)"',
           r'itemprop="datePublished"[^>]*content="([^"]+)"', r'<time[^>]+datetime="([^"]+)"']


def article_meta(url):
    """(Erscheinungsdatum, Anrisstext) aus den Metadaten der Artikelseite."""
    _, page = _get(url)
    m = re.search(r'<meta[^>]+(?:property="og:description"|name="description")[^>]+content="([^"]{20,})"', page)
    desc = html.unescape(m.group(1))[:400] if m else ""
    return _date(page), desc


def _date(page):
    for rx in DATE_RX:
        m = re.search(rx, page)
        if m:
            try:
                d = datetime.fromisoformat(m.group(1).strip().replace("Z", "+00:00"))
                return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
            except Exception:
                continue
    return None


FEHL = set()  # in diesem Lauf gescheiterte Links: nicht zweimal versuchen


def check(items, now, min_score=30, limit=60, max_age_h=96):
    """Löst Google-Links der wichtigsten Themen auf, ersetzt sie durch die Original-URL
    und gibt die Themen zurück, deren Artikel tatsächlich älter als max_age_h ist."""
    try:
        cache = json.load(open(CACHE))
    except Exception:
        cache = {}
    todo = [x for x in items if x["score"] >= min_score and "news.google.com" in x["link"] and x["link"].split("?")[0] not in FEHL][:limit]

    def work(x):
        key = x["link"].split("?")[0]
        if key in cache:
            return x, cache[key]
        try:
            url = gn_decode(x["link"])
            d, desc = article_meta(url) if url else (None, "")
            r = {"url": url, "date": d.isoformat() if d else None, "desc": desc} if url else {"fail": True, "err": "keine URL"}
        except Exception as e:
            r = {"url": None, "date": None, "fail": True, "err": str(e)[:120]}
        return x, r

    stale, resolved, errs = [], 0, []
    with cf.ThreadPoolExecutor(6) as ex:
        for x, r in ex.map(work, todo):
            if r.get("err") and len(errs) < 2:
                errs.append(r["err"])
            if r.get("fail"):
                FEHL.add(x["link"].split("?")[0])
            else:
                cache[x["link"].split("?")[0]] = r
            if r.get("url"):
                resolved += 1
                old = x["link"].split("?")[0]
                x["link"] = r["url"]
                for s in x.get("sources", []):
                    if s["link"].split("?")[0] == old:
                        s["link"] = r["url"]
            if r.get("desc"):
                x["articleDesc"] = r["desc"]
            if r.get("date"):
                d = datetime.fromisoformat(r["date"])
                x["published"] = r["date"]
                if (now - d).total_seconds() / 3600 > max_age_h:
                    stale.append(x)
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    cache = dict(list(cache.items())[-3000:])
    json.dump(cache, open(CACHE, "w"))
    return stale, {"checked": len(todo), "resolved": resolved, "stale": len(stale), "errors": errs}
