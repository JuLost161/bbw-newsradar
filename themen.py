"""Themen-Radar: Vorschläge für eigene Geschichten (Analyse, Interview, Porträt/Feature, Kommentar, Slide-Update).

Jedes Thema bekommt vier Teilwerte (je 0–100), die im Reiter „Themen“ als Balken erscheinen:
- daten:       sportliche Entwicklung (Formkurve der letzten Spiele gegen den eigenen Schnitt, Spitzenspiele,
               anstehende Meilensteine aus dem Ereignis-Kalender)
- nachrichten: Nachrichtenlage im Radar (Zahl der Meldungen und Quellen der letzten Tage, Wachstum gegenüber vorher)
- luecke:      eigene Abdeckung bei basketball-world.news (Tage seit dem letzten eigenen Artikel, Zahl der Artikel
               in 21 Tagen; oft Behandeltes bekommt Abzug, gar nicht Behandeltes Bonus)
- timing:      Anlass im Kalender und Vorlauf des Formats (Interview-Anfrage ca. 10 Tage, Feature 5, Slide 1)
Gesamt = gewichtete Summe plus Lernwert aus den Noten der Redaktion (feedback.Learner("thema"), Note 1–6,
Kommentar, „Umgesetzt“ – wie in den anderen Reitern). Blickwinkel und Headline formuliert Claude (falls verfügbar),
sonst eine Vorlage. Ergebnis: site/themen.json; Gedächtnis (Spielerwerte, eigene Schlagzeilen 60 Tage,
Nachrichtenverlauf): data/themen_state.json.
"""
import json, os, re, time, unicodedata, urllib.request
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
FEED = os.path.join(HERE, "site", "feed.json")
EREIG = os.path.join(HERE, "site", "ereignisse.json")
HEADL = os.path.join(HERE, "data", "bbw_headlines.json")
STATE = os.path.join(HERE, "data", "themen_state.json")
OUT = os.path.join(HERE, "site", "themen.json")
CACHE = os.path.join(HERE, ".cache", "themen_ideen.json")
BER = ZoneInfo("Europe/Berlin")
NOW = datetime.now(BER)
TODAY = NOW.date()
GEWICHT = {"daten": 0.30, "nachrichten": 0.25, "luecke": 0.25, "timing": 0.20}
VORLAUF = {"Interview": 10, "Porträt": 5, "Analyse": 2, "Kommentar": 1, "Slide-Update": 1, "Slide": 2}
LIGEN = {"NBA": r"\bNBA\b|Lakers|Celtics|Knicks|Warriors|Magic|Mavs|Mavericks|Thunder|Nuggets|Bucks|Sixers|76ers|Hornets|Spurs|Rockets|Pistons|Cavaliers|Doncic|LeBron|Curry|Jokic|Giannis|Flagg|Wembanyama",
         "BBL": r"\bBBL\b|Alba|Bonn|Ulm|Ludwigsburg|Oldenburg|Würzburg|Bamberg|Chemnitz|Rostock|Göttingen|Braunschweig|Hamburg|Heidelberg|Vechta|Trier|Weißenfels|MBC|Bayern|Pokal",
         "EuroLeague": r"EuroLeague|Euroleague|EuroCup|Real Madrid|Fenerbahce|Panathinaikos|Olympiakos|Barcelona|Partizan|Zalgiris|Monaco|Unicaja",
         "DBB": r"\bDBB\b|Nationalmannschaft|Nationalteam|WM-Quali|Bundestrainer|Weltmeister",
         "NCAA": r"NCAA|College|March Madness",
         "Frauen": r"WNBA|DBBL|Damen|Frauen|Sabally|Fiebich"}
FORMAT_RX = {"Interview": r"interview|im gespräch|exklusiv", "Analyse": r"analyse|warum|wieso|weshalb|was hinter|so funktioniert|die gründe",
             "Kommentar": r"kommentar|meinung|pro und contra|ein zwischenruf"}


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def norm(s):
    s = (s or "").replace("ß", "ss")
    s = unicodedata.normalize("NFKD", s)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", "".join(c for c in s if not unicodedata.combining(c)).lower())).strip()


def days_ago(iso):
    try:
        return (TODAY - date.fromisoformat(iso[:10])).days
    except Exception:
        return 999


# ---------------------------------------------------------------- eigene Artikel (60 Tage)
def own_headlines(st):
    """Eigene Schlagzeilen: BBW-Schnittstelle (lokal erreichbar, vom GitHub-Server gesperrt) plus die Schlagzeilen,
    die newsradar.py ohnehin sammelt. Gemerkt werden 60 Tage."""
    arch = {h["url"]: h for h in st.get("eigene", []) if h["url"].startswith(("https://www.basketball-world.news/", "bbw:"))}
    for h in load(HEADL, []):
        if "basketball-world.news/" not in h.get("url", ""):
            continue  # newsradar.py merkt sich auch Vereins- und Ligaseiten; hier zählen nur eigene Artikel
        arch.setdefault(h["url"], {"url": h["url"], "title": h["title"], "datum": h["time"][:10],
                                   "typ": "Slideshow" if "/slideshow/" in h["url"] else "Article", "text": ""})
    for p in range(1, 6):
        try:
            req = urllib.request.Request("https://www.basketball-world.news/api/headlines/%d/100" % p, headers={"User-Agent": "bbw-newsradar"})
            hs = json.load(urllib.request.urlopen(req, timeout=15)).get("headlines", [])
        except Exception:
            break
        if not hs:
            break
        for h in hs:
            path = {"Slideshow": "slideshow", "Article": "artikel"}.get(h.get("type"))
            url = "https://www.basketball-world.news/%s/%s-%s" % (path, h.get("urlFriendly", ""), h["id"]) if path else "bbw:%s" % h["id"]
            d = datetime.strptime(h["datePublished"][4:15], "%b %d %Y").date().isoformat()
            arch[url] = {"url": url, "title": h["title"], "datum": d, "typ": h.get("type", "Article"), "text": (h.get("textLiveBlog") or "")[:300]}
    cut = (TODAY - timedelta(days=60)).isoformat()
    by_id = {}
    for h in arch.values():  # gleiche BBW-ID aus Schnittstelle und Radar-Liste nur einmal (Schnittstelle bevorzugt: hat Typ und Teaser)
        m = re.search(r"(\d{6,})$", h["url"])
        k = m.group(1) if m else h["url"]
        if k not in by_id or h.get("text"):
            by_id[k] = h
    seen_t, uniq = {}, {}
    for k, h in sorted(by_id.items(), key=lambda kv: (not kv[1].get("text"), kv[0])):  # Google-News-Links: gleiche Schlagzeile = gleicher Artikel
        t = norm(re.sub(r"\s+[-|–]\s+basketball-world.*$", "", h["title"], flags=re.I))[:70]
        if t not in seen_t:
            seen_t[t] = k; uniq[k] = h
    by_id = uniq
    st["eigene"] = sorted([h for h in by_id.values() if h["datum"] >= cut], key=lambda h: h["datum"])
    return st["eigene"]


def mentions(own, name, ambiguous):
    """Eigene Artikel zu einer Person: Nachname im Titel/Teaser; bei mehrdeutigen Nachnamen (Wagner, da Silva …) mit Vorname."""
    parts = norm(name).split()
    last, first = parts[-1], parts[0]
    hits = []
    for h in own:
        t = " " + norm(h["title"] + " " + h.get("text", "")) + " "
        if " %s " % last in t and (last not in ambiguous or " %s " % first in t):
            hits.append(h)
    return hits


# ---------------------------------------------------------------- Spielerwerte (Formkurve)
def track_players(st, feed):
    games = st.setdefault("spiele", {})
    for l in feed.get("germanLines", []):
        if l.get("dnp") or l.get("gs") is None or not l.get("key"):
            continue
        g = games.setdefault(l["name"], {})
        g[l["key"]] = {"datum": (l.get("start") or "")[:10], "gs": l["gs"], "pts": l.get("pts") or (l.get("st") or {}).get("pts"),
                       "comp": l.get("comp"), "team": l.get("team"), "text": l.get("text", "")}
    cut = (TODAY - timedelta(days=120)).isoformat()
    for n in list(games):
        games[n] = {k: v for k, v in games[n].items() if v["datum"] >= cut}
        if not games[n]:
            del games[n]
    return games


def form(gs):
    """(Daten-Wert 0–100, Beschreibung) aus der Reihe der Game Scores, älteste zuerst."""
    if not gs:
        return 0, ""
    last = gs[-5:]
    avg_l = sum(last) / len(last)
    if len(gs) >= 6:
        avg_all = sum(gs[:-len(last)]) / len(gs[:-len(last)])
        ratio = avg_l / max(4.0, avg_all)
        val = max(0, min(100, 40 + (ratio - 1) * 80 + avg_l * 1.5))
        txt = "Form: Game Score %.1f in den letzten %d Spielen, vorher %.1f" % (avg_l, len(last), avg_all)
    else:
        val = max(0, min(100, avg_l * 3.2))
        txt = "Game Score %.1f im Schnitt der letzten %d Spiele" % (avg_l, len(last))
    return round(val), txt


# ---------------------------------------------------------------- Nachrichtenlage
def news_by_entity(feed, st, begriffe=()):
    """Meldungen und Quellen je deutscher Person/Star/Begriff in den aktuellen Radar-Themen; Verlauf für das Wachstum.
    Namensvarianten (Banchero / Paolo Banchero) laufen unter dem längsten Namen zusammen."""
    cur = defaultdict(lambda: {"n": 0, "q": 0, "titel": [], "covered": 0, "comp": Counter(), "typen": Counter()})
    longest = {}
    for x in feed.get("items", []):
        for ent in (x.get("german") or []) + (x.get("stars") or []):
            k = norm(ent).split()[-1] if ent.strip() else ent
            if len(ent) > len(longest.get(k, "")):
                longest[k] = ent
    for x in feed.get("items", []):
        if (x.get("firstSeenH") or 0) > 72:
            continue
        txt = norm(x["title"] + " " + (x.get("desc") or ""))
        ents = {longest.get(norm(e).split()[-1], e) for e in (x.get("german") or []) + (x.get("stars") or []) if e.strip()}
        ents |= {b for b in begriffe if norm(b) in txt}
        for ent in ents:
            c = cur[ent]
            c["n"] += 1; c["q"] += len(x.get("sources") or []) or 1
            c["titel"].append((x["score"], x.get("aiTitle") or x["title"], x.get("type", "")))
            c["covered"] += 1 if x.get("covered") else 0
            c["comp"][x.get("comp")] += 1
            c["typen"][x.get("type", "")] += 1
    hist = st.setdefault("nachrichten", {})
    day = TODAY.isoformat()
    for ent, c in cur.items():
        hist.setdefault(ent, {})[day] = max(hist.get(ent, {}).get(day, 0), c["q"])
    cut = (TODAY - timedelta(days=21)).isoformat()
    for ent in list(hist):
        hist[ent] = {d: v for d, v in hist[ent].items() if d >= cut}
        if not hist[ent]:
            del hist[ent]
    return cur, hist


def growth(hist_ent):
    """Wachstum: Quellen heute/gestern gegen den Schnitt der Tage davor."""
    if not hist_ent:
        return 1.0
    ds = sorted(hist_ent)
    recent = [hist_ent[d] for d in ds if days_ago(d) <= 1]
    before = [hist_ent[d] for d in ds if 2 <= days_ago(d) <= 10]
    if not before:
        return 1.0
    return max(recent or [0]) / max(1.0, sum(before) / len(before))


# ---------------------------------------------------------------- Kandidaten
def person_topics(cfg, feed, own, games, news, hist, ereig):
    people = cfg.get("german_people", {})
    lastnames = Counter(norm(n).split()[-1] for n in set(list(people) + list(games)) if " " in n)
    ambiguous = {k for k, v in lastnames.items() if v > 1}
    ms = defaultdict(list)
    for e in ereig.get("ereignisse", []):
        for f in e.get("feat", []):
            if f.startswith("spieler:"):
                ms[f[8:]].append(e)
    out = []
    names = {n for n in games} | {n for n in people if " " in n and not n.lower().endswith(("brüder", "brothers"))}
    for name in names:
        rel = people.get(name, 15)
        g = sorted(games.get(name, {}).values(), key=lambda v: v["datum"])
        dat, ftxt = form([v["gs"] for v in g])
        dat_form = dat
        best = max(g, key=lambda v: v["gs"]) if g else None
        hits = mentions(own, name, ambiguous)
        n21 = sum(1 for h in hits if days_ago(h["datum"]) <= 21)
        last = max((h["datum"] for h in hits), default=None)
        gap_days = days_ago(last) if last else 61
        # Lücke: lange nichts = hoch, sehr oft = Sättigung
        luecke = max(0, min(100, gap_days * 3.3 - max(0, n21 - 4) * 6))
        key = name.split()[-1]
        nw = news.get(key) or news.get(name) or {"n": 0, "q": 0, "titel": [], "covered": 0}
        gr = growth(hist.get(key) or hist.get(name))
        nach = min(100, nw["q"] * 9 + (15 if gr >= 1.8 and nw["q"] >= 3 else 0))
        anl = sorted(ms.get(name, []), key=lambda e: e["datum"])
        timing, anlass = 20, None
        if anl:
            anlass = anl[0]
            d = days_ago(anlass["datum"]) * -1
            timing = 95 if 0 <= d <= VORLAUF["Interview"] else 60 if d <= 21 else 30
            dat = max(dat, 70)
        if not g and not nw["n"] and not anl:
            continue
        team = g[-1]["team"] if g else ""
        comp = g[-1]["comp"] if g else (max(nw["comp"], key=nw["comp"].get) if nw.get("comp") else "")
        # Format: kaum behandelt und gute Form -> Interview/Porträt; viel behandelt, aber keine Einordnung -> Analyse
        analysen = [h for h in hits if re.search(FORMAT_RX["Analyse"], h["title"], re.I)]
        if n21 >= 5 and not analysen and (dat >= 50 or nach >= 40):
            fmt = "Analyse"
            titel = "%s: Was hinter der Entwicklung steckt" % name
        elif gap_days >= 14 and (dat >= 45 or anl):
            fmt = "Interview" if comp in ("BBL", "EuroLeague", "EuroCup", "NCAA", "ProA", "DBBL") or rel <= 30 else "Porträt"
            titel = ("%s im Gespräch" if fmt == "Interview" else "Porträt: %s") % name
        elif dat >= 60 and gap_days >= 7:
            fmt = "Porträt"
            titel = "Porträt: %s" % name
        else:
            continue
        why = []
        if ftxt and (dat_form >= 40 or len(g) >= 4):
            why.append(ftxt)
        if best and best["gs"] >= 15 and days_ago(best["datum"]) <= 14:
            why.append("Bestes Spiel zuletzt: %s (%s)" % (best["text"], best["datum"][8:10] + "." + best["datum"][5:7] + "."))
        if anlass:
            why.append("Anlass: %s am %s" % (anlass["titel"], anlass["datum"][8:10] + "." + anlass["datum"][5:7] + "."))
        why.append("Bei uns: %s" % ("in 60 Tagen kein Artikel" if not hits else "%d Artikel in 21 Tagen, zuletzt vor %d Tagen" % (n21, gap_days)))
        if nw["n"]:
            why.append("Im Radar: %d Meldungen aus %d Quellen%s" % (nw["n"], nw["q"], ", Tendenz steigend" if gr >= 1.8 else ""))
        parts = {"daten": dat, "nachrichten": round(nach), "luecke": round(luecke), "timing": timing}
        feat = ["typ:person", "fmt:" + fmt, "ger:" + name, "comp:" + (comp or "?")] + (["anlass"] if anlass else []) \
               + (["luecke:hoch"] if gap_days >= 21 else []) + (["form:stark"] if dat >= 65 else [])
        out.append({"id": ("th-%s-%s" % (norm(name).replace(" ", "")[:16], fmt[:3].lower())), "art": "person", "format": fmt,
                    "titel": titel, "person": name, "team": team, "liga": comp, "relevanz": rel, "warum": why, "parts": parts, "feat": feat,
                    "anlass": {"datum": anlass["datum"], "titel": anlass["titel"]} if anlass else None,
                    "zuletzt": {"datum": last, "titel": hits[-1]["title"]} if hits else None, "deutsch": True})
    return out


ROUTINE = {"Verletzung", "Spiel", "Ergebnis", "Leistung"}


def story_topics(cfg, feed, own, news, hist):
    """Große Nachrichtenlagen (Stars, Klubs, Ligathemen), die wachsen und bei uns nur als Meldung liefen."""
    out = []
    people = cfg.get("german_people", {})
    for ent, c in news.items():
        begr = cfg.get("themen_begriffe", {}).get(ent)
        if c["q"] < 4 or ent in people or any(ent in p for p in people):
            continue
        if sum(v for k, v in c["typen"].items() if k in ROUTINE) > 0.5 * c["n"]:
            continue  # vor allem Verletzungs- und Spielmeldungen: Nachricht, keine Geschichte
        hits = [h for h in own if norm(ent) in norm(h["title"] + " " + h.get("text", "")) and days_ago(h["datum"]) <= 10]
        einordnung = [h for h in hits if re.search(FORMAT_RX["Analyse"] + "|" + FORMAT_RX["Kommentar"], h["title"], re.I) or h.get("typ") == "Slideshow"]
        if einordnung:
            continue
        gr = growth(hist.get(ent))
        nach = min(100, c["q"] * 7 + (20 if gr >= 1.8 else 0))
        luecke = 85 if not hits else 60
        top = sorted(c["titel"], key=lambda t: -t[0])[:3]
        typen = Counter(t[2] for t in c["titel"])
        fmt = "Kommentar" if (isinstance(begr, dict) and begr.get("debatte")) or typen.get("Meinung") or typen.get("Kontroverse") else "Analyse"
        out.append({"id": "th-st-%s" % norm(ent).replace(" ", "")[:20], "art": "geschichte", "format": fmt,
                    "titel": "%s: %s" % (ent, "Einordnung der Lage" if fmt == "Analyse" else "Meinung zur Debatte"),
                    "person": ent, "liga": max(c["comp"], key=c["comp"].get) if c["comp"] else "",
                    "warum": ["Im Radar: %d Meldungen aus %d Quellen in 72 Stunden%s" % (c["n"], c["q"], ", Tendenz steigend" if gr >= 1.8 else ""),
                              "Bei uns: " + ("%d Meldung(en), keine Einordnung" % len(hits) if hits else "noch nichts")]
                             + ["Schlagzeile: " + t[1] for t in top[:2]],
                    "parts": {"daten": 30, "nachrichten": round(nach), "luecke": luecke, "timing": 70 if gr >= 1.5 else 45},
                    "feat": ["typ:geschichte", "fmt:" + fmt, "star:" + ent, "comp:" + (max(c["comp"], key=c["comp"].get) if c["comp"] else "?")],
                    "zuletzt": {"datum": hits[-1]["datum"], "titel": hits[-1]["title"]} if hits else None, "deutsch": False})
    return out


def slide_topics(ereig):
    """Slide-Pflege: überfällige Slides aus ereignisse.py (früher „Auffrischen“ im Kalender)."""
    out = []
    for e in ereig.get("auffrischen", []):
        s = e.get("slide") or {}
        alter = days_ago(s.get("zuletzt") or "")
        out.append({"id": "th-sl-%s" % s.get("id"), "art": "slide", "format": "Slide-Update", "titel": "%s (%s) auffrischen" % (s.get("titel"), s.get("id")),
                    "liga": e.get("liga", ""), "warum": [e.get("detail", ""), "Zuletzt vor %d Tagen" % alter],
                    "parts": {"daten": 45, "nachrichten": 10, "luecke": max(0, min(100, alter // 4)), "timing": 50},
                    "feat": ["typ:slide", "fmt:Slide-Update"] + [f for f in e.get("feat", []) if f.startswith(("liste:", "liga:"))],
                    "slide": s, "headline": e.get("headline"), "zuletzt": {"datum": s.get("zuletzt"), "titel": s.get("web_titel") or ""}, "deutsch": False})
    return out


# ---------------------------------------------------------------- Teams: Krise, Wende, Höhenflug
TEAMS_CACHE = os.path.join(HERE, ".cache", "teams.json")
KRISE_RX = r"krise|crisis|slump|struggl|niederlagenserie|pleite|fehlstart|hot seat|entlass|fired|turmoil|chaos|losing streak|skid|tiefpunkt|absturz|desolat|ratlos|alarm"
ALIAS_DE = {"Milan": "Mailand", "Milano": "Mailand", "Munich": "München", "Belgrade": "Belgrad", "Athens": "Athen", "Piraeus": "Piräus",
            "Istanbul": "Istanbul", "Kaunas": "Kaunas", "Valencia": "Valencia", "Barcelona": "Barcelona", "Paris": "Paris"}
GENERIC = {"basket", "basketball", "club", "athens", "piraeus", "belgrade", "istanbul", "kaunas", "the", "rapyd", "meridianbet", "mozzart", "bet",
           "aktor", "armani", "exchange", "baskets", "vitoria", "gasteiz", "kosner", "pamesa", "unicaja", "kutxa"}


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(req, timeout=25))


def team_tables(cfg):
    """Bilanzen: NBA aus der ESPN-Tabelle, EuroLeague/EuroCup aus dem Spielplan der Liga (Ergebnisfolge). 3 Stunden zwischengespeichert."""
    cache = load(TEAMS_CACHE, {})
    if cache.get("t", 0) > time.time() - 3 * 3600:
        return cache["teams"]
    teams = []
    try:
        d = _get("https://site.api.espn.com/apis/v2/sports/basketball/nba/standings")
        for c in d.get("children", []):
            for e in c["standings"]["entries"]:
                st = {x["name"]: x.get("displayValue") for x in e["stats"]}
                l10 = (st.get("Last Ten Games") or "0-0").split("-")
                sk = st.get("streak") or ""
                teams.append({"name": e["team"]["displayName"], "kurz": e["team"].get("name") or e["team"]["displayName"].split()[-1], "comp": "NBA",
                              "w": int(st.get("wins") or 0), "l": int(st.get("losses") or 0), "l10": int(l10[0] or 0),
                              "streak": (int(sk[1:]) if sk[1:].isdigit() else 0) * (1 if sk[:1] == "W" else -1)})
    except Exception as e:
        print("NBA-Tabelle nicht abrufbar:", str(e)[:80])
    year = cfg.get("results", {}).get("season_year", TODAY.year)
    for code, comp in (("E", "EuroLeague"), ("U", "EuroCup")):
        try:
            data = _get("https://api-live.euroleague.net/v2/competitions/%s/seasons/%s%d/games" % (code, code, year))["data"]
        except Exception as e:
            print(comp, "nicht abrufbar:", str(e)[:80]); continue
        seq = defaultdict(list)
        for g in sorted((g for g in data if g.get("played")), key=lambda g: g.get("utcDate", "")):
            hs, rs = int(g["local"].get("score") or 0), int(g["road"].get("score") or 0)
            seq[g["local"]["club"]["name"]].append(hs > rs)
            seq[g["road"]["club"]["name"]].append(rs > hs)
        for name, r in seq.items():
            k = 0
            for x in reversed(r):
                if k == 0 or (k > 0) == x:
                    k += 1 if x else -1
                else:
                    break
            teams.append({"name": name, "kurz": name, "comp": comp, "w": sum(r), "l": len(r) - sum(r), "l10": sum(r[-10:]), "streak": k})
    if teams:
        os.makedirs(os.path.dirname(TEAMS_CACHE), exist_ok=True)
        json.dump({"t": time.time(), "teams": teams}, open(TEAMS_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    return teams or cache.get("teams", [])


def team_keys(t):
    """Suchbegriffe für Nachrichten und eigene Artikel: NBA-Spitzname, bei europäischen Klubs markante Namensteile (+ deutsche Stadtnamen)."""
    if t["comp"] == "NBA":
        return [t["kurz"]] + (["Blazers"] if t["kurz"] == "Trail Blazers" else [])
    ks = [w for w in re.split(r"[\s\-]+", t["name"]) if len(w) >= 4 and norm(w) not in GENERIC and not w.isupper()]
    return ks[:2] + [ALIAS_DE[w] for w in ks if w in ALIAS_DE]


def team_topics(cfg, feed, own, games, st):
    favs = cfg.get("team_favoriten", {})
    lage_st = st.setdefault("team_lage", {})
    ger_by_team = defaultdict(set)
    for name, g in games.items():
        for v in g.values():
            if days_ago(v["datum"]) <= 30 and v.get("team"):
                ger_by_team[norm(v["team"])].add(name)
    out = []
    for t in team_tables(cfg):
        n = t["w"] + t["l"]
        if n < 6:
            continue
        keys = team_keys(t)
        if not keys:
            continue
        rx = r"\b(%s)\b" % "|".join(re.escape(k) for k in keys)
        pct, l10 = t["w"] / n, t["l10"]
        fav = any(re.search(r"\b%s\b" % re.escape(f), t["name"], re.I) for f in favs.get(t["comp"], []))
        ger = sorted(ger_by_team.get(norm(t["name"]), set()) | {p for k, ps in ger_by_team.items() for p in ps if any(norm(x) in k for x in keys[:1])})
        items = [x for x in feed.get("items", []) if re.search(rx, x["title"] + " " + (x.get("desc") or ""), re.I)]
        krise_n = sum(1 for x in items if re.search(KRISE_RX, x["title"] + " " + (x.get("desc") or ""), re.I))
        prev = lage_st.get(t["name"], {})
        lage = None
        if t["streak"] <= -4 or (fav and pct < 0.5 and (l10 <= 4 or t["streak"] <= -2)) or (fav and l10 <= 3) or (krise_n >= 2 and (pct < 0.5 or l10 <= 4)):
            lage = "krise"
        elif (prev.get("krise") and days_ago(prev["krise"]) <= 45 and t["streak"] >= 4) or (t["streak"] >= 3 and n - t["streak"] >= 5 and (t["w"] - t["streak"]) / (n - t["streak"]) <= 0.4):
            lage = "wende"
        elif t["streak"] >= 7 or (not fav and n >= 10 and pct >= 0.7):
            lage = "hoch"
        if lage == "krise":
            lage_st[t["name"]] = {"krise": TODAY.isoformat()}
        if not lage or (t["comp"] == "EuroCup" and not ger):
            continue
        hits = [h for h in own if re.search(rx, h["title"], re.I) and days_ago(h["datum"]) <= 14]
        if any(re.search(FORMAT_RX["Analyse"] + r"|krise|höhenflug|lauf", h["title"], re.I) for h in hits if days_ago(h["datum"]) <= 10):
            continue  # gerade erst eingeordnet
        daten = {"krise": min(95, 45 + 6 * max(0, -t["streak"]) + (15 if fav else 0) + (10 if l10 <= 3 else 0)),
                 "wende": min(95, 55 + 6 * t["streak"]), "hoch": min(95, 40 + 5 * max(0, t["streak"]) + (10 if not fav else 0))}[lage]
        if t["comp"] == "EuroCup":
            daten -= 20  # EuroCup-Klubs nur mit deutschem Spieler und weniger gewichtig
        nach = min(100, krise_n * 15 + len(items) * 4)
        luecke = 85 if not hits else 55
        timing = 75 if abs(t["streak"]) >= 4 else 55
        art = "den " if t["comp"] == "NBA" else ""
        titel = {"krise": "Die Krise bei %s%s" % (art, t["name"]), "wende": "Wie %s aus der Krise fand" % t["name"],
                 "hoch": "Höhenflug: Was %s so stark macht" % t["name"]}[lage]
        sk = ("%d Siege in Folge" % t["streak"]) if t["streak"] >= 2 else ("%d Niederlagen in Folge" % -t["streak"]) if t["streak"] <= -2 else ""
        why = ["Bilanz %d-%d%s, %d %s aus den letzten %d" % (t["w"], t["l"], (", " + sk) if sk else "", l10, "Sieg" if l10 == 1 else "Siege", min(10, n))]
        if fav:
            why.append("Vor der Saison zu den Favoriten gezählt" if lage == "krise" else "Favorit")
        if items:
            why.append("Im Radar: %d Meldungen%s" % (len(items), ", %d davon zur Krise" % krise_n if krise_n else ""))
        why.append("Bei uns: " + ("in 14 Tagen nichts dazu" if not hits else "%d Meldung(en), keine Einordnung" % len(hits)))
        if ger:
            why.append("Deutsche: " + ", ".join(ger[:3]))
        out.append({"id": ("th-tm-%s-%s" % (norm(t["name"]).replace(" ", "")[:18], lage[:2])), "art": "team", "format": "Analyse", "titel": titel,
                    "person": t["name"], "team": t["name"], "liga": t["comp"], "warum": why,
                    "parts": {"daten": daten, "nachrichten": nach, "luecke": luecke, "timing": timing},
                    "feat": ["typ:team", "fmt:Analyse", "team:" + t["name"], "comp:" + t["comp"], "lage:" + lage] + ["ger:" + p for p in ger[:2]],
                    "relevanz": 30 if ger else 0, "deutsch": bool(ger),
                    "zuletzt": {"datum": hits[-1]["datum"], "titel": hits[-1]["title"]} if hits else None})
    out.sort(key=lambda x: -(sum(GEWICHT[k] * x["parts"][k] for k in GEWICHT)))
    return out[:5]


# ---------------------------------------------------------------- neue Slides (nicht nur auffrischen)
IDEEN = [  # Auslöser in der Nachrichtenlage -> Slide-Idee
    ("hotseat", r"entlass|gefeuert|\bfired\b|hot seat|coach.{0,30}(job|seat|future|zukunft)|trainer.{0,20}(wackelt|steht vor dem aus)", 2,
     "Coaches auf dem Hot Seat: Welcher Trainer als Nächstes gehen könnte", "NBA"),
    ("trades", r"\btrade\b|trades|getradet|tradebar|trade-gerüchte|trade rumor", 5, "Die heißesten Trade-Kandidaten der NBA", "NBA"),
    ("verletzt", r"verletz|injur|fällt .{0,20}aus|out for|sidelined", 8, "Verletzungsmonitor: Diese Stars fehlen gerade", "NBA"),
    ("rookies", r"rookie|neuling|draft-pick|first-year", 3, "Rookie-Ranking: Die besten Neulinge der Saison", "NBA"),
    ("mvp", r"\bmvp\b", 3, "MVP-Ranking: Wer im Rennen vorne liegt", "NBA"),
    ("tripdbl", r"triple-double|triple double", 2, "Die meisten Triple-Doubles der Saison", "NBA"),
    ("vertraege", r"vertragsverlängerung|extension|verlängert|max-vertrag|supermax", 3, "Die teuersten Vertragsverlängerungen der Saison", "NBA"),
    ("ueberrasch", r"überraschung|surprise team|überraschungsteam|sensation", 2, "Die Überraschungsteams der Saison", None),
]
TERMIN_IDEEN = [(r"tradebar|trade-saison", "Ab jetzt tradebar: Die interessantesten Namen", "NBA"),
                (r"trade-deadline", "Vor der Trade-Deadline: Die heißesten Kandidaten", "NBA"),
                (r"final four", "Alle Sieger: Die Final-Four-Geschichte in Zahlen", None),
                (r"all-star", "Die deutschen All-Stars und ihre Auftritte", "NBA")]
IDEEN_SYSTEM = """Du bist Slideshow-Planer von basketball-world.news. Schlage neue Slideshows vor (Rankings, Bestenlisten, Rückblicke, Monitore),
die zur aktuellen Nachrichtenlage passen und die es im Bestand noch nicht gibt. Titel im Stil der Redaktion, maximal 80 Zeichen.
Nur Themen, die sich mit öffentlich verfügbaren Daten verlässlich umsetzen lassen. Nichts erfinden, was nicht aus der Eingabe folgt."""
IDEEN_SCHEMA = {"type": "object", "properties": {"ideen": {"type": "array", "items": {"type": "object", "properties": {
    "titel": {"type": "string"}, "begruendung": {"type": "string"}, "liga": {"type": "string"}},
    "required": ["titel", "begruendung", "liga"], "additionalProperties": False}}}, "required": ["ideen"], "additionalProperties": False}


def _similar(a, b):
    wa, wb = {w for w in norm(a).split() if len(w) > 3}, {w for w in norm(b).split() if len(w) > 3}
    return len(wa & wb) / max(1, min(len(wa), len(wb))) >= 0.5


def slide_ideas(feed, own, ereig, news):
    """Neue Slideshows: Auslöser in der Nachrichtenlage, anstehende Termine und (mit Claude) freie Ideen; ohne Dubletten zum Bestand."""
    bestand = [s.get("titel", "") + " " + (s.get("web_titel") or "") for s in load(os.path.join(HERE, "data", "slides.json"), {}).get("slides", [])]
    bestand += [h["title"] for h in own if h.get("typ") == "Slideshow" and days_ago(h["datum"]) <= 45]
    txt = [(x["title"] + " " + (x.get("desc") or "")) for x in feed.get("items", [])]
    out = []
    def add(key, titel, liga, why, nach, timing):
        if any(_similar(titel, b) for b in bestand) or any(o["titel"] == titel for o in out):
            return
        out.append({"id": "th-ni-%s" % key[:20], "art": "slide", "format": "Slide", "titel": titel, "liga": liga or "", "warum": why,
                    "parts": {"daten": 40, "nachrichten": nach, "luecke": 80, "timing": timing},
                    "feat": ["typ:slide", "fmt:Slide", "idee:neu", "idee:" + key] + (["comp:" + liga] if liga else []), "deutsch": False})
    for key, rx, mind, titel, liga in IDEEN:
        hits = [t for t in txt if re.search(rx, t, re.I)]
        if len(hits) >= mind:
            add(key, titel, liga, ["Im Radar: %d passende Meldungen in 72 Stunden" % len(hits), "Beispiel: " + hits[0][:110]],
                min(100, len(hits) * 8), 60)
    for e in ereig.get("ereignisse", []):
        if e.get("typ") == "Termin" and e.get("datum") and 0 <= -days_ago(e["datum"]) <= 14:
            for rx, titel, liga in TERMIN_IDEEN:
                if re.search(rx, e["titel"], re.I):
                    add("t" + norm(titel).replace(" ", "")[:18], titel, liga, ["Anlass: %s am %s" % (e["titel"], e["datum"][8:10] + "." + e["datum"][5:7] + ".")],
                        20, 90 if -days_ago(e["datum"]) <= 7 else 65)
                    out[-1:] and out[-1].setdefault("anlass", {"datum": e["datum"], "titel": e["titel"]})
    cache = load(os.path.join(HERE, ".cache", "slide_ideen.json"), {"t": 0, "ideen": []})
    if time.time() - cache.get("t", 0) > 24 * 3600:
        try:
            import llm
            if llm.available():
                lage = [{"thema": k, "meldungen": v["n"], "schlagzeilen": [t[1] for t in sorted(v["titel"], key=lambda t: -t[0])[:2]]}
                        for k, v in sorted(news.items(), key=lambda kv: -kv[1]["q"])[:15]]
                res = llm.ask_json(IDEEN_SYSTEM, json.dumps({"nachrichtenlage": lage, "bestand": [b[:80] for b in bestand][:150]}, ensure_ascii=False), IDEEN_SCHEMA)
                cache = {"t": time.time(), "ideen": res.get("ideen", [])[:5]}
                json.dump(cache, open(os.path.join(HERE, ".cache", "slide_ideen.json"), "w", encoding="utf-8"), ensure_ascii=False)
        except Exception as e:
            print("Slide-Ideen ohne Claude:", str(e)[:100])
    for i in cache.get("ideen", []):
        add("ki" + norm(i["titel"]).replace(" ", "")[:16], i["titel"], i.get("liga") if i.get("liga") in LIGEN else None, ["KI-Idee: " + i["begruendung"]], 45, 55)
    return out


# ---------------------------------------------------------------- Überblick rechts
def overview(own, feed, games):
    recent = [h for h in own if days_ago(h["datum"]) <= 21]
    ours, lage = Counter(), Counter()
    for h in recent:
        t = h["title"] + " " + h.get("text", "")
        for k, rx in LIGEN.items():
            if re.search(rx, t):
                ours[k] += 1
    for x in feed.get("items", []):
        t = x["title"] + " " + (x.get("desc") or "")
        for k, rx in LIGEN.items():
            if re.search(rx, t) or x.get("comp") == k:
                lage[k] += 1
    so, sl = sum(ours.values()) or 1, sum(lage.values()) or 1
    cov = [{"liga": k, "wir": round(100 * ours[k] / so), "lage": round(100 * lage[k] / sl)} for k in LIGEN]
    fm = {}
    for f, rx in FORMAT_RX.items():
        hs = [h for h in recent if re.search(rx, h["title"], re.I)]
        fm[f] = {"n": len(hs), "zuletzt": max((h["datum"] for h in hs), default=None)}
    sl_ = [h for h in recent if h.get("typ") == "Slideshow"]
    fm["Slideshow"] = {"n": len(sl_), "zuletzt": max((h["datum"] for h in sl_), default=None)}
    return {"abdeckung": cov, "formate": fm, "artikel_21": len(recent), "basis_tage": min(60, max((days_ago(h["datum"]) for h in own), default=0))}


def blind_spots(topics, games, own):
    out = []
    for name, g in games.items():
        gs = [v["gs"] for v in g.values()]
        if not gs or sum(gs) / len(gs) < (10 if len(gs) == 1 else 8):
            continue
        hits = [h for h in own if norm(name.split()[-1]) in norm(h["title"]) and days_ago(h["datum"]) <= 21]
        if len(hits) <= 1:
            last = sorted(g.values(), key=lambda v: v["datum"])[-1]
            out.append({"name": name, "team": last["team"], "artikel": len(hits), "gs": round(sum(gs) / len(gs), 1)})
    return sorted(out, key=lambda x: (x["artikel"], -x["gs"]))[:6]


# ---------------------------------------------------------------- Blickwinkel und Headline
SYSTEM = """Du bist Themenplaner der Redaktion von basketball-world.news (deutsches Basketball-Portal).
Für jedes Thema bekommst du Format, Person/Thema und die Begründung aus Daten, Nachrichtenlage und eigener Abdeckung.
Formuliere je Thema:
- blickwinkel: ein konkreter Satz, welche Geschichte erzählt wird und mit welchem Dreh (Zahlen, Gesprächspartner, Fragestellung).
- headline: eine Schlagzeile im Stil der Redaktion (Muster: Aufhänger + Doppelpunkt + Einordnung; maximal 90 Zeichen).
Nur Fakten aus der Eingabe, nichts erfinden (keine Zahlen, Zitate oder Vereine, die nicht in der Eingabe stehen)."""
SCHEMA = {"type": "object", "properties": {"themen": {"type": "array", "items": {"type": "object", "properties": {
    "id": {"type": "string"}, "blickwinkel": {"type": "string"}, "headline": {"type": "string"}},
    "required": ["id", "blickwinkel", "headline"], "additionalProperties": False}}}, "required": ["themen"], "additionalProperties": False}

VORLAGE = {"Interview": "Gespräch über die aktuelle Entwicklung – Anfrage jetzt stellen, damit es zum Anlass fertig ist",
           "Porträt": "Porträt mit Zahlen zur Form und Stimmen aus dem Umfeld",
           "Analyse": "Einordnung mit Zahlen: Was steckt hinter der Entwicklung, und wie geht es weiter?",
           "Kommentar": "Meinungsstück: klare Position zur Debatte, mit den wichtigsten Argumenten",
           "Slide-Update": "Liste aktualisieren und mit dem jüngsten Aufsteiger aufmachen"}


def angles(topics):
    cache = load(CACHE, {"t": 0, "x": {}})
    want = [t for t in topics[:14] if t["format"] not in ("Slide-Update", "Slide")]
    if time.time() - cache.get("t", 0) > 6 * 3600 or any(t["id"] not in cache["x"] for t in want[:8]):
        try:
            import llm
            if llm.available() and want:
                payload = [{"id": t["id"], "format": t["format"], "thema": t.get("person") or t["titel"], "team": t.get("team", ""),
                            "liga": t.get("liga", ""), "begruendung": t["warum"]} for t in want]
                res = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA)
                cache = {"t": time.time(), "x": {r["id"]: r for r in res.get("themen", [])}}
                os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                json.dump(cache, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception as e:
            print("Blickwinkel ohne Claude:", str(e)[:100])
    for t in topics:
        x = cache["x"].get(t["id"])
        t["blickwinkel"] = (x or {}).get("blickwinkel") or VORLAGE.get(t["format"], "")
        if x and x.get("headline"):
            t["headline"] = x["headline"]


# ---------------------------------------------------------------- Lauf
def run():
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    feed = load(FEED, {})
    ereig = load(EREIG, {})
    st = load(STATE, {})
    own = own_headlines(st)
    games = track_players(st, feed)
    news, hist = news_by_entity(feed, st, [b for b in cfg.get("themen_begriffe", {}) if not b.startswith("_")])
    topics = person_topics(cfg, feed, own, games, news, hist, ereig) + team_topics(cfg, feed, own, games, st) + story_topics(cfg, feed, own, news, hist) \
        + slide_topics(ereig) + slide_ideas(feed, own, ereig, news)
    try:
        import feedback
        L = feedback.Learner("thema")
    except Exception:
        L = None
    for t in topics:
        base = sum(GEWICHT[k] * t["parts"][k] for k in GEWICHT)
        base += min(10, (t.get("relevanz") or 0) / 4) if t.get("deutsch") else 0
        t["score_basis"] = round(base)
        pts, why = (L.adjust(t["feat"], t["titel"]) if L else (0, []))
        t["score"] = max(0, min(99, round(base + pts)))
        if why:
            t["lernen"] = why
        if L:
            t["mark"] = L.mark(t["id"])
        t["faellig"] = (date.fromisoformat(t["anlass"]["datum"]) - timedelta(days=VORLAUF.get(t["format"], 2))).isoformat() if t.get("anlass") else None
    topics.sort(key=lambda t: -t["score"])
    angles(topics)
    out = {"stand": NOW.isoformat(timespec="minutes"), "themen": topics, "ueberblick": overview(own, feed, games),
           "blinde_flecken": blind_spots(topics, games, own), "gewichte": GEWICHT}
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print("Themen:", len(topics), dict(Counter(t["format"] for t in topics)), "· eigene Artikel im Gedächtnis:", len(own))


if __name__ == "__main__":
    run()
