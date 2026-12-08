"""Ereignis-Radar: wichtige Ereignisse der nächsten Wochen und passende Slideshow-Ideen.

Quellen (alle ohne Schlüssel, Claude nur für die Ideen):
- Meilensteine NBA: ewige Bestenlisten aus Wikipedia, für aktive Spieler mit den Karrierewerten von ESPN
  aufgefrischt. Steht ein Überholvorgang oder eine runde Marke bevor (oder ist gerade passiert), wird die
  passende Slide aus data/slides.json vorgeschlagen („Update von 1062729“).
- Geburtstage: DBB-Kalender und Legenden (NBA-75-Team, EuroLeague All-25) aus data/slides.json;
  runde Geburtstage zählen mehr, vorhandene Legendenartikel werden zum Aufwärmen vorgeschlagen.
- Jahrestage und Saison-Termine aus config.json („jahrestage“, „termine“).
- Ideen: Claude schlägt alle drei Tage Updates, Wiederverwertungen und neue Slideshows vor, die zum
  bisherigen Bestand passen (zwischengespeichert in .cache/ereignis_ideen.json).

Bewertet wird wie im News-Reiter (Note 1–6 plus Kommentar, Feedback-Art „event“); feedback.Learner("event")
lernt daraus und verschiebt den Score einzelner Merkmale. Ergebnis: site/ereignisse.json.
"""
import json, math, os, re, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
SLIDES = os.path.join(HERE, "data", "slides.json")
STATE = os.path.join(HERE, "data", "ereignisse_state.json")
OUT = os.path.join(HERE, "site", "ereignisse.json")
CACHE = os.path.join(HERE, ".cache")
UA = {"User-Agent": "bbw-newsradar/1.0 (redaktionelles Werkzeug)"}
TODAY = datetime.now(ZoneInfo("Europe/Berlin")).date()
HORIZONT = 45  # Tage Vorschau

# Metrik -> (Wikipedia-Seite, Index der Zahlenspalte nach dem Namen, Schritt für runde Marken, ESPN-Feld, deutsch)
METRIKEN = {
    "pts": ("List_of_National_Basketball_Association_career_scoring_leaders", 0, 1000, "PTS", "Punkte"),
    "reb": ("List_of_National_Basketball_Association_career_rebounding_leaders", 0, 500, "REB", "Rebounds"),
    "ast": ("List_of_National_Basketball_Association_career_assists_leaders", 0, 500, "AST", "Assists"),
    "stl": ("List_of_National_Basketball_Association_career_steals_leaders", 0, 100, "STL", "Steals"),
    "blk": ("List_of_National_Basketball_Association_career_blocks_leaders", 0, 100, "BLK", "Blocks"),
    "3pm": ("List_of_National_Basketball_Association_career_3-point_scoring_leaders", 0, 100, "3PT", "Dreier"),
    "gp": ("List_of_National_Basketball_Association_career_games_played_leaders", 1, 100, "GP", "Spiele"),
    "tripdbl": ("List_of_National_Basketball_Association_career_triple-double_leaders", 0, 10, None, "Triple-Doubles"),
}
REICHWEITE = 12  # Spiele: so weit voraus wird ein Meilenstein gemeldet


def get(url, tries=3):
    for k in range(tries):
        try:
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30))
        except urllib.error.HTTPError as e:
            if e.code != 429 or k == tries - 1:
                raise
            time.sleep(min(int(e.headers.get("Retry-After") or 10), 30))


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", "", s.replace("-", " ")).strip()


# ---------------------------------------------------------------- Meilensteine
def leaders(metric):
    page, col = METRIKEN[metric][:2]
    j = get("https://en.wikipedia.org/w/api.php?action=parse&page=%s&prop=wikitext&format=json&formatversion=2&redirects=1" % page)
    out, carry = [], [0, 0]  # Gleichstand: Wert steht per rowspan nur in der ersten Zeile
    for row in j["parse"]["wikitext"].split("\n|-"):
        m = re.search(r"\{\{sortname\|([^|}]+)\|([^|}]+)[^}]*\}\}(\S*)", row)
        if not m:
            continue
        name = (m.group(1) + " " + m.group(2)).strip()
        after = re.sub(r"<!--.*?-->", "", row[m.end():])
        nums = []
        for c in re.split(r"\n\||\|\|", after):
            rs = re.match(r"^\s*rowspan=\"?(\d+)\"?\s*\|", c)
            c = re.sub(r"^\s*(rowspan|colspan|style|align|bgcolor)[^|]*\|", "", c).strip()
            if re.fullmatch(r"[\d,]+", c):
                nums.append((int(c.replace(",", "")), int(rs.group(1)) if rs else 1))
        if carry[1] > 0:
            val = carry[0]; carry[1] -= 1
        elif len(nums) > col:
            val, span = nums[col]
            if span > 1:
                carry = [val, span - 1]
        else:
            continue
        active = "^" in m.group(3)  # ^ = aktiver Spieler
        if any(x["name"] == name for x in out):  # weitere Tabellen (Playoffs o. ä.) ignorieren
            continue
        out.append({"name": name, "val": val, "active": active})
    out.sort(key=lambda x: -x["val"])
    return out


def espn_id(name, ids):
    if name in ids:
        return ids[name]
    j = get("https://site.web.api.espn.com/apis/common/v3/search?" + urllib.parse.urlencode({"query": name, "type": "player", "limit": 3}))
    hit = next((i["id"] for i in j.get("items", []) if i.get("league") == "nba" and norm(i.get("displayName", "")) == norm(name)), None)
    ids[name] = hit
    return hit


def season_start():
    return TODAY.year if TODAY.month >= 8 else TODAY.year - 1


def espn_career(pid):
    """Karrierewerte und Saisonschnitt (nur wenn der Spieler in der laufenden Saison spielt)."""
    s = get("https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/%s/stats" % pid)
    cat = {c["name"]: c for c in s.get("categories", [])}
    av, to = cat.get("averages"), cat.get("totals")
    if not av or not to:
        return None
    lab_a, lab_t = av["labels"], to["labels"]
    tot = dict(zip(lab_t, to["totals"]))
    car = {"GP": int(dict(zip(lab_a, av["totals"]))["GP"])}
    for k in ("PTS", "REB", "AST", "STL", "BLK"):
        car[k] = int(float(tot[k]))
    car["3PT"] = int(tot["3PT"].split("-")[0])
    last = av["statistics"][-1]
    cur = dict(zip(lab_a, last["stats"]))
    rate = None
    if last["season"]["displayName"].startswith(str(season_start())) and int(cur["GP"]) >= 3:
        rate = {k: float(cur[k]) for k in ("PTS", "REB", "AST", "STL", "BLK")}
        rate["3PT"] = float(cur["3PT"].split("-")[0]); rate["GP"] = 1.0
    return {"car": car, "rate": rate, "pid": pid}


TEAMS, TEAM_OF = {}, {}
def next_games(pid):
    """Kommende Spiele des Teams (Datum in deutscher Zeit, Gegner, Heim/Auswärts) aus dem ESPN-Spielplan."""
    if pid not in TEAM_OF:
        try:
            TEAM_OF[pid] = get("https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/%s" % pid)["athlete"]["team"]["id"]
        except Exception:
            TEAM_OF[pid] = None
    tid = TEAM_OF[pid]
    if not tid:
        return []
    if tid not in TEAMS:
        games = []
        try:
            for e in get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/%s/schedule" % tid).get("events", []):
                c = e["competitions"][0]
                if c["status"]["type"]["state"] != "pre":
                    continue
                me = next(x for x in c["competitors"] if str(x["team"]["id"]) == str(tid))
                opp = next(x for x in c["competitors"] if str(x["team"]["id"]) != str(tid))
                dt = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/Berlin"))
                link = next((l["href"] for l in e.get("links", []) if "gamecast" in (l.get("rel") or []) or "summary" in (l.get("rel") or [])), "")
                games.append({"datum": dt.date().isoformat(), "start": dt.isoformat(timespec="minutes"), "key": "espn-nba-%s" % e["id"],
                              "gegner": opp["team"].get("shortDisplayName") or opp["team"]["displayName"],
                              "heim": me.get("homeAway") == "home", "link": link or "https://www.espn.com/nba/game/_/gameId/%s" % e["id"]})
        except Exception as ex:
            print("Spielplan", tid, "nicht lesbar:", ex)
        TEAMS[tid] = sorted(games, key=lambda g: g["datum"])
    return TEAMS[tid]


def own_slide(sid):
    """Platzierungen samt Zahl aus einer eigenen Slide lesen („3. Dennis Schröder: 12.454 Punkte (12 Jahre) - aktiv“)."""
    path = os.path.join(CACHE, "slide_%s.json" % sid)
    c = load(path, {})
    if c.get("t", 0) > time.time() - 7 * 86400:
        return c["rows"]
    req = urllib.request.Request("https://www.basketball-world.news/slideshow/x-%s" % sid, headers=UA)
    t = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore").replace('\\"', '"')
    rows = {}
    for m in re.finditer(r'"headlineWriting":"(\d+)\.\s*([^:"]+?):\s*([\d.]+)\s*(?:Punkte|Pkt)([^"]*)"', t):
        rows[m.group(2).strip()] = {"name": m.group(2).strip(), "val": int(m.group(3).replace(".", "")), "aktiv": "aktiv" in m.group(4)}
    rows = sorted(rows.values(), key=lambda r: -r["val"])
    json.dump({"t": time.time(), "rows": rows}, open(path, "w", encoding="utf-8"), ensure_ascii=False)
    return rows


# ---------------------------------------------------------------- EuroLeague (offizielle Statistik-Schnittstelle)
EL_API = "https://api-live.euroleague.net"
EL_MET = {"pts": ("pointsScored", 1000, "Punkte", "Pkt"), "reb": ("totalRebounds", 500, "Rebounds", "Reb"),
          "ast": ("assists", 500, "Assists", "Ast"), "stl": ("steals", 100, "Steals", "Stl"), "blk": ("blocks", 100, "Blocks", "Blk"),
          "3pm": ("threePointersMade", 100, "Dreier", "Dreier"), "gp": ("gamesPlayed", 100, "Spiele", "Spiele")}
EL_SLIDE_TITLES = {"pts": "Meiste Punkte in der EuroLeague", "reb": "Meiste Rebounds in der EuroLeague", "ast": "Meiste Assists in der EuroLeague",
                   "stl": "Meiste Steals in der EuroLeague", "blk": "Meiste Blocks in der EuroLeague", "3pm": "Meiste Dreier in der EuroLeague",
                   "gp": "Meiste Spiele in der EuroLeague"}


PARTIKEL = {"da", "de", "di", "van", "von", "der", "del", "la", "le"}


def el_name(s):
    """„JAMES, MIKE“ -> „Mike James“, „BALDWIN IV, WADE“ -> „Wade Baldwin IV“, „DE COLO, NANDO“ -> „Nando de Colo“."""
    if "," in s:
        last, first = [x.strip() for x in s.split(",", 1)]
        s = first + " " + last
    out = []
    for i, w in enumerate(s.lower().split()):
        if w in ("ii", "iii", "iv", "jr", "jr."):
            out.append(w.upper() if w.startswith("i") else "Jr.")
        elif w in PARTIKEL and i > 0:
            out.append(w)
        else:
            out.append("-".join(x[:1].upper() + x[1:] for x in w.split("-")))
    return " ".join(out)


def lastname(n):
    w = [x for x in n.split() if x not in ("II", "III", "IV", "Jr.")]
    return " ".join(w[-2:]) if len(w) > 2 and w[-2].lower() in PARTIKEL else w[-1]


def el_boards(slides):
    sc = "E%d" % season_start()
    q = "/v3/competitions/E/statistics/players/traditional?statisticMode=accumulated&limit=1000&sortField=pointsScored&sortDirection=descending"
    alltime = get(EL_API + q + "&seasonMode=Range&fromSeasonCode=E2000&toSeasonCode=" + sc)["players"]
    season = {p["player"]["code"]: p for p in get(EL_API + q + "&seasonMode=Single&seasonCode=" + sc)["players"]}
    by_title = {s["titel"]: s for s in slides if s.get("liga") == "EuroLeague"}
    boards = []
    for m, (field, step, de, ab) in EL_MET.items():
        entries = []
        for p in alltime:
            cur = season.get(p["player"]["code"])
            rate = (cur[field] / cur["gamesPlayed"]) if cur and cur.get("gamesPlayed", 0) >= 2 else None
            entries.append({"name": el_name(p["player"]["name"]), "val": int(p[field]), "active": bool(cur), "rate": rate, "code": p["player"]["code"]})
        entries.sort(key=lambda x: -x["val"])
        s = by_title.get(EL_SLIDE_TITLES[m])
        has = bool(s and s["ids"])
        boards.append({"key": "el-" + m, "liga": "EuroLeague", "de": de, "ab": ab, "step": step, "top": 20 if has else 10, "entries": entries,
                       "liste": "ewigen EuroLeague-%s-Liste" % de, "slide": s if s and s["ids"] else None,
                       "neu": EL_SLIDE_TITLES[m] if not (s and s["ids"]) else None, "tage_pro_spiel": 4})
    # Deutsche in der EuroLeague: Namen aus der eigenen Slide 1077406 plus aktuelle deutsche Kaderspieler
    try:
        ger = {norm(r["name"]) for r in own_slide("1077406")}
        for d in get(EL_API + "/v2/competitions/E/seasons/%s/people?personType=J" % sc).get("data", []):
            if (d.get("person", {}).get("country") or {}).get("code") == "GER":
                ger.add(norm(el_name(d["person"]["name"])))
        pts = next(b for b in boards if b["key"] == "el-pts")
        de_entries = [dict(e) for e in pts["entries"] if norm(e["name"]) in ger]
        s = next((x for x in slides if "1077406" in x["ids"]), None)
        boards.append({"key": "el-pts-de", "liga": "EuroLeague", "de": "Punkte", "ab": "Pkt", "step": 250, "top": None, "entries": de_entries,
                       "liste": "Liste der besten deutschen EuroLeague-Scorer", "slide": s, "tage_pro_spiel": 4, "deutsch": True})
    except Exception as e:
        print("Deutsche EuroLeague-Liste nicht möglich:", e)
    return boards


# ---------------------------------------------------------------- NBA
def nba_boards(slides):
    ids = load(os.path.join(CACHE, "espn_ids.json"), {})
    slide_by_metric = {s["metrik"]: s for s in slides if s.get("metrik")}
    careers, boards = {}, []

    def career(name):
        if name not in careers:
            try:
                pid = espn_id(name, ids)
                careers[name] = espn_career(pid) if pid else None
            except Exception:
                careers[name] = None
        return careers[name]

    for metric, (page, col, step, field, de) in METRIKEN.items():
        try:
            board = leaders(metric)
        except Exception as e:
            print("Bestenliste", metric, "nicht lesbar:", e)
            continue
        if len(board) < 20 or field is None:
            continue
        for p in board:
            if p["active"]:
                c = career(p["name"])
                if c:
                    p["val"] = max(p["val"], c["car"][field]); p["rate"] = (c["rate"] or {}).get(field); p["pid"] = c["pid"]
        board.sort(key=lambda x: -x["val"])
        ab = {"pts": "Pkt", "reb": "Reb", "ast": "Ast", "stl": "Stl", "blk": "Blk", "3pm": "Dreier", "gp": "Spiele"}[metric]
        boards.append({"key": metric, "liga": "NBA", "de": de, "ab": ab, "step": step, "top": 20, "entries": board,
                       "liste": "ewigen %s-Liste" % de, "slide": slide_by_metric.get(metric)})
    # Deutsche NBA-Scorer: Stand aus der eigenen Slide 1207395, aktive Spieler live von ESPN
    try:
        rows = own_slide("1207395")
        extra = [n for n in ("Franz Wagner", "Moritz Wagner", "Dennis Schröder", "Isaiah Hartenstein", "Daniel Theis", "Maxi Kleber", "Tristan da Silva", "Ariel Hukporti", "Christian Anderson")
                 if norm(n) not in {norm(r["name"]) for r in rows}]
        entries = [{"name": r["name"], "val": r["val"], "active": r["aktiv"]} for r in rows] + [{"name": n, "val": 0, "active": True} for n in extra]
        for p in entries:
            if p["active"]:
                c = career(p["name"])
                if c:
                    p["val"] = max(p["val"], c["car"]["PTS"]); p["rate"] = (c["rate"] or {}).get("PTS"); p["pid"] = c["pid"]
                elif p["val"] == 0:
                    p["drop"] = True
        entries = sorted([p for p in entries if not p.get("drop")], key=lambda x: -x["val"])
        s = next((x for x in slides if "1207395" in x["ids"]), None)
        boards.append({"key": "pts-de", "liga": "NBA", "de": "Punkte", "ab": "Pkt", "step": 1000, "top": None, "entries": entries,
                       "liste": "Liste der besten deutschen NBA-Scorer", "slide": s, "deutsch": True})
    except Exception as e:
        print("Deutsche NBA-Liste nicht möglich:", e)
    json.dump(ids, open(os.path.join(CACHE, "espn_ids.json"), "w"), ensure_ascii=False)
    return boards


def board_events(b, prev):
    """Überholvorgänge und runde Marken. Allgemeine Listen nur in den Top 20, deutsche Listen komplett."""
    events, top, step, E = [], b["top"] or 10 ** 6, b["step"], b["entries"]
    for rank, p in enumerate(E, 1):
        if not p.get("active"):
            continue
        key, rate = b["key"] + ":" + p["name"], p.get("rate")
        old = prev.get(key)
        prev[key] = p["val"]
        if old is not None and old < p["val"] and rate and rank <= top:
            passed = [q for q in E if old < q["val"] <= p["val"] and q["name"] != p["name"]]
            mark = (p["val"] // step) * step if old < (p["val"] // step) * step else None
            if passed or mark:
                events.append(ms_event(b, p, rank, None, passed[0] if passed else None, mark, done=True))
        if not rate:
            continue
        above = E[rank - 2] if rank > 1 else None
        nxt = ((p["val"] // step) + 1) * step
        cand = []
        for target, mark in ((above, None), (None, nxt)):
            if (target and rank - 1 > top) or (mark and (rank > top or target)) or (not target and not mark):
                continue
            gap = (target["val"] + 1 - p["val"]) if target else nxt - p["val"]
            if gap <= 0 or gap > rate * (8 if b["liga"] == "EuroLeague" else REICHWEITE):
                continue
            cand.append(ms_event(b, p, rank, max(1, math.ceil(gap / rate)), target, mark, gap=gap))
        if cand:  # pro Spieler und Liste nur der wichtigste Meilenstein, damit der Kalender übersichtlich bleibt
            events.append(max(cand, key=lambda e: e["score"]))
    return events


def fmt(n):
    return f"{n:,}".replace(",", ".")


def ms_event(b, p, rank, games, target, mark, done=False, gap=None):
    de, liga, last = b["de"], b["liga"], lastname(p["name"])
    newrank = rank if done else rank - 1
    if target:
        titel = ("%s hat %s überholt, jetzt Platz %d der %s" if done else "%s überholt %s (Platz %d der %s)") % (p["name"], target["name"], newrank, b["liste"])
        anlass = "%s überholt %s" % (last, lastname(target["name"]))
        kurz = "%s → Pl. %d %s" % (last, newrank, b["ab"])
    else:
        titel = ("%s hat die %s-%s-Marke geknackt" if done else "%s knackt die %s-%s-Marke") % (p["name"], fmt(mark), de)
        anlass = "%s knackt die %s" % (last, fmt(mark))
        kurz = "%s %s %s" % (last, fmt(mark), b["ab"])
    kurz = ("DE-EL: " if b.get("deutsch") else "EL: ") + kurz if liga == "EuroLeague" else ("DE: " + kurz if b.get("deutsch") else kurz)
    detail = "Aktuell %s %s" % (fmt(p["val"]), de)
    day, spiel = TODAY, None
    if games:
        detail += ", fehlen %d bei %.1f pro Spiel" % (gap, p["rate"])
        g = next_games(p["pid"])[games - 1:games] if p.get("pid") else []
        if g:
            g = g[0]; day = date.fromisoformat(g["datum"]); spiel = g
            detail += " · voraussichtlich im %d. Spiel ab heute (%s %s)" % (games, "gegen" if g["heim"] else "bei", g["gegner"]) if games > 1 else " · schon im nächsten Spiel möglich (%s %s)" % ("gegen" if g["heim"] else "bei", g["gegner"])
        else:
            day = TODAY + timedelta(days=round(games * b.get("tage_pro_spiel", 2.1)))
            detail += " · in ca. %d Spielen" % games if games > 1 else " · schon im nächsten Spiel möglich"
    e = {"id": ("ms-%s-%s-%s" % (b["key"], norm(p["name"]).replace(" ", "_"), norm(str((target or {}).get("name", mark))).replace(" ", "_")))[:60],
         "typ": "Meilenstein", "datum": day.isoformat(), "kurz": kurz, "titel": titel, "detail": detail, "jetzt": done, "spiele": games,
         "liga": liga, "anlass": anlass,
         "feat": ["typ:Meilenstein", "liste:" + b["key"], "art:" + ("platz" if target else "marke"), "spieler:" + p["name"], "liga:" + liga]
                 + (["deutsch"] if b.get("deutsch") else []) + (["top10"] if newrank <= 10 else [])}
    if spiel:
        e["spiel"] = spiel
    s = b.get("slide")
    if s:
        e["slide"] = {"art": "update", "id": s["ids"][0], "titel": s["titel"], "zuletzt": (s.get("zuletzt") or {}).get("datum"), "web_titel": s.get("web_titel")}
    elif b.get("neu"):
        e["slide"] = {"art": "neu", "titel": b["neu"] + " (geplant, noch ohne ID)"}
    sc = 50 + (25 if done else max(0, 12 - (games or 0))) + (5 if s else 0) + (15 if b.get("deutsch") else 0)
    if target:
        sc += 25 if newrank <= 5 else 18 if newrank <= 10 else 10
    else:
        sc += 15 if mark % (b["step"] * 10) == 0 else 8 if mark % (b["step"] * 5) == 0 else 0
    e["score"] = sc
    return e


def milestones(slides, state):
    prev = state.setdefault("werte", {})
    boards = nba_boards(slides)
    try:
        boards += el_boards(slides)
    except Exception as e:
        print("EuroLeague-Statistik nicht erreichbar:", e)
    events = [e for b in boards for e in board_events(b, prev)]
    return events, boards


# ---------------------------------------------------------------- Geburtstage, Jahrestage, Termine
def upcoming(month_day, horizon=HORIZONT):
    m, d = map(int, month_day.split("-"))
    for y in (TODAY.year, TODAY.year + 1):
        try:
            x = date(y, m, d)
        except ValueError:
            x = date(y, 3, 1)
        if 0 <= (x - TODAY).days <= horizon:
            return x
    return None


def round_age(n):
    return n % 10 == 0 or (n >= 20 and n % 5 == 0)


def birthdays(inv):
    out = []
    for p in inv.get("geburtstage_dbb", []):
        if p.get("pruefen"):
            continue
        d = upcoming(p["datum"])
        if not d:
            continue
        age = d.year - p["jahr"]
        rnd = round_age(age)
        out.append({"id": "gb-%s-%d" % (norm(p["name"]).replace(" ", "_"), d.year), "typ": "Geburtstag", "datum": d.isoformat(), "kurz": "%s %d" % (p["name"].split()[-1], age),
                    "titel": "%s wird %d" % (p["name"], age), "detail": "DBB-Kalender" + (" · runder Geburtstag" if rnd else ""),
                    "feat": ["typ:Geburtstag", "quelle:DBB"] + (["rund"] if rnd else []), "score": 40 + (25 if rnd else 0) + (10 if (d - TODAY).days <= 3 else 0)})
    for p in inv.get("legenden", []):
        d = upcoming(p["geboren"][5:])
        if not d:
            continue
        age = d.year - int(p["geboren"][:4])
        rnd = round_age(age)
        dead = p.get("verstorben")
        e = {"id": "lg-%s-%d" % (norm(p["name"]).replace(" ", "_"), d.year), "typ": "Geburtstag", "datum": d.isoformat(), "kurz": "%s %d" % (p["name"].split()[-1], age),
             "titel": ("%s wäre %d geworden" if dead else "%s wird %d") % (p["name"], age),
             "detail": "Legende · " + p["liga"] + (" · runder Geburtstag" if rnd else ""),
             "feat": ["typ:Legende", "liga:" + p["liga"]] + (["rund"] if rnd else []),
             "score": 35 + (25 if rnd else 0) + (10 if (d - TODAY).days <= 3 else 0) + (10 if p.get("artikel") else 0) + (8 if "All-25" in p["liga"] else 0)}
        if p.get("artikel"):
            e["slide"] = {"art": "aufwärmen", "id": p["artikel"], "titel": "Legendenartikel %s" % p["name"]}
        elif "All-25" in p["liga"] or rnd:
            e["slide"] = {"art": "neu", "titel": "Legendenartikel %s" % p["name"]}
        out.append(e)
    return out


def anniversaries(cfg):
    out = []
    for j in cfg.get("jahrestage", []):
        if j.get("bestaetigt") is False:
            continue
        d = upcoming(j["datum"][5:], 90)
        if not d:
            continue
        n = d.year - int(j["datum"][:4])
        if n <= 0:
            continue
        rnd = n % 5 == 0
        if not rnd and not j.get("immer"):
            continue
        e = {"id": "jt-%s-%d" % (j["datum"], d.year), "typ": "Jahrestag", "datum": d.isoformat(), "kurz": j.get("kurz") or " ".join(j["text"].split()[:3]) + " (%d J.)" % n,
             "titel": "Vor %d Jahren: %s" % (n, j["text"]), "detail": j.get("liga", ""),
             "feat": ["typ:Jahrestag", "liga:" + j.get("liga", "")] + (["rund"] if rnd else []), "score": 35 + (30 if rnd else 0)}
        if j.get("slide"):
            e["slide"] = {"art": "aufwärmen", "id": j["slide"], "titel": j.get("slide_titel", "")}
        out.append(e)
    for t in cfg.get("termine", []):
        d = date.fromisoformat(t["datum"])
        if 0 <= (d - TODAY).days <= HORIZONT:
            out.append({"id": "tm-" + t["datum"], "typ": "Termin", "datum": t["datum"], "kurz": t.get("kurz") or t["text"].split(":")[-1].strip()[:24], "titel": t["text"], "detail": "Saison",
                        "feat": ["typ:Termin"], "score": 66})
    return out


# ---------------------------------------------------------------- Saison-Fahrplan, überfällige Slides
def fahrplan(cfg, titles):
    """Feste Saison-Termine mit den Slides, die dazu jedes Jahr wieder laufen (config.json „fahrplan“).
    Erscheint am Termin selbst und als Erinnerung „vorlauf“ Tage vorher."""
    out = []
    for f in cfg.get("fahrplan", []):
        d = date.fromisoformat(f["datum"])
        sl = [{"art": "update", "id": i, "titel": titles[i]["titel"], "zuletzt": (titles[i].get("zuletzt") or {}).get("datum"),
               "web_titel": titles[i].get("web_titel")} for i in f.get("slides", []) if i in titles]
        base = {"typ": "Termin", "detail": f.get("ort", ""), "slides": sl, "feat": ["typ:Fahrplan", "liga:" + f.get("liga", "")]}
        if 0 <= (d - TODAY).days <= HORIZONT + 30:
            out.append(dict(base, id="fp-" + f["datum"], datum=f["datum"], kurz=f["kurz"], titel=f["text"], score=68))
        r = d - timedelta(days=f.get("vorlauf", 14))
        if 0 <= (r - TODAY).days <= HORIZONT:
            out.append(dict(base, id="fpv-" + f["datum"], datum=r.isoformat(), kurz="Vorbereiten: " + f["kurz"],
                            titel="In %d Tagen: %s – passende Slides jetzt aktualisieren" % ((d - r).days, f["text"]), score=72))
    return out


def board_snapshot(b):
    top = b["top"] or len(b["entries"])
    return [p["name"] for p in b["entries"][:top]]


def overdue(boards, state):
    """Slides, deren Liste sich seit dem letzten Erscheinen verändert hat (Platzwechsel/neue Namen) und die
    länger nicht liefen. Vergleich mit dem Stand, den das Tool am Erscheinungstag (oder danach) gespeichert hat."""
    snaps = state.setdefault("snapshots", {})
    out = []
    for b in boards:
        s = b.get("slide")
        cur = board_snapshot(b)
        hist = snaps.setdefault(b["key"], {})
        hist[TODAY.isoformat()] = cur
        for k in [k for k in hist if k < (TODAY - timedelta(days=200)).isoformat()]:
            del hist[k]
        if not s or not s.get("zuletzt"):
            continue
        z = date.fromisoformat(s["zuletzt"]["datum"])
        days = (TODAY - z).days
        if days < 30:
            continue
        ref = next((hist[k] for k in sorted(hist) if k >= z.isoformat() and k != TODAY.isoformat()), None)
        if ref:
            neu = [n for n in cur if n not in ref]
            moved = [n for i, n in enumerate(cur) if n in ref and ref.index(n) > i]
            if not neu and not moved:
                continue
            why = "; ".join(x for x in ["neu dabei: " + ", ".join(neu[:3]) if neu else "", "aufgerückt: " + ", ".join(moved[:3]) if moved else ""] if x)
        else:
            act = [p["name"] for p in b["entries"][:len(cur)] if p.get("active") and p.get("rate")]
            if days < 60 or not act:
                continue
            why = "aktive Spieler in der Liste: " + ", ".join(act[:3])
        out.append({"id": "af-%s-%s" % (b["key"], s["ids"][0]), "typ": "Auffrischen", "datum": TODAY.isoformat(),
                    "kurz": "Auffrischen: " + s["titel"][:20], "titel": "%s (%s) lief zuletzt vor %d Tagen" % (s["titel"], s["ids"][0], days),
                    "detail": "Seitdem verändert – " + why, "liga": b["liga"],
                    "slide": {"art": "update", "id": s["ids"][0], "titel": s["titel"], "zuletzt": s["zuletzt"]["datum"], "web_titel": s.get("web_titel")},
                    "feat": ["typ:Auffrischen", "liste:" + b["key"], "liga:" + b["liga"]], "score": 52 + min(20, days // 10)})
    return out


# ---------------------------------------------------------------- Doppel-Check und Headlines
STOP = set("die der das den dem des und mit von vor nach bei aus fuer für ein eine einer aller allen alle meiste meisten besten beste bester "
           "spieler nba geschichte zeiten neu jetzt noch nur mehr wie wer was diese dieser in im am an auf zu zum zur seit ist sind".split())


def toks(s):
    return {w for w in norm(s or "").split() if len(w) > 2 and w not in STOP}


def similar(title, slides):
    """Ähnlichste vorhandene Slide (Wortüberschneidung), damit keine Idee als „neu“ kommt, die es schon gibt."""
    t = toks(title.split(":", 1)[-1])
    best, score = None, 0.0
    for s in slides:
        if not s["ids"]:
            continue
        o = toks(s["titel"]) | toks((s.get("web_titel") or "").split(":", 1)[-1])
        if not t or not o:
            continue
        j = len(t & o) / len(t | o)
        if j > score:
            best, score = s, j
    return (best, score) if score >= 0.45 else (None, score)


def thema(slide):
    w = (slide.get("web_titel") or "").replace("NBA - ", "").replace("NBA: ", "")
    return w.split(":", 1)[1].strip() if ":" in w else slide.get("titel", "")


def template_headline(e):
    s = e.get("slide") or {}
    if s.get("art") == "update" and e.get("anlass") and s.get("web_titel"):
        return "%s: %s" % (e["anlass"], thema(s))
    return None


# ---------------------------------------------------------------- Ideen per Claude
IDEEN_SYSTEM = """Du planst Slideshows für basketball-world.news (deutsches Basketball-Portal). Slideshows (Bestenlisten,
Rekorde, Rückblicke, Legenden, deutscher Bezug) bringen viele Page Views. Doppelnutzung nur in Ausnahmefällen:
Bestehende Slides werden bei neuen Anlässen aktualisiert und bekommen dann eine neue Headline mit dem Anlass.
Aufgabe 1 (ideen): höchstens 8 Ideen, gemischt aus
- update: eine vorhandene Slide (ID aus dem Bestand) wegen eines konkreten Anlasses aktualisieren,
- neu: eine Slideshow, die es im Bestand wirklich noch nicht gibt (prüfe Titel UND bisherige Headlines), die aber zum Stil passt,
- aufwärmen: einen älteren Artikel/Legendenartikel zu einem Anlass wieder hochholen.
Aufgabe 2 (headlines): Für jedes Ereignis unter "headline_auftraege" eine Headline im Stil der Redaktion.
Stil (siehe "stil_beispiele"): "Anlass mit Namen: Thema der Liste", knapp, aktiv, ohne Ausrufezeichen, Nachnamen genügen bei Stars.
Nur belastbare Anlässe aus der Eingabe oder allgemein bekannte, sicher datierte Ereignisse; nichts erfinden."""
IDEEN_SCHEMA = {"type": "object", "properties": {
    "ideen": {"type": "array", "items": {"type": "object", "properties": {
        "art": {"type": "string", "enum": ["update", "neu", "aufwärmen"]}, "headline": {"type": "string"},
        "slide_id": {"type": "string"}, "anlass": {"type": "string"}, "datum": {"type": "string"},
        "begruendung": {"type": "string"}}, "required": ["art", "headline", "anlass", "begruendung"]}},
    "headlines": {"type": "array", "items": {"type": "object", "properties": {"id": {"type": "string"}, "headline": {"type": "string"}},
                                             "required": ["id", "headline"]}}}, "required": ["ideen"]}


def ideas(inv, events):
    path = os.path.join(CACHE, "ereignis_ideen.json")
    c = load(path, {})
    todo = [e for e in events if (e.get("slide") or {}).get("art") == "update"][:15]
    fresh = c.get("t", 0) > time.time() - 3 * 86400 and all(e["id"] in c.get("headlines", {}) for e in todo[:5])
    import llm
    if not fresh and llm.available():
        bestand = {}
        for s in inv["slides"]:
            bestand.setdefault(s["kategorie"], []).append(s["titel"] + (" [%s]" % s["ids"][0] if s["ids"] else " [noch keine]")
                                                          + (" – zuletzt: \"%s\"" % s["web_titel"] if s.get("web_titel") else ""))
        payload = {"heute": TODAY.isoformat(), "bestand": bestand,
                   "stil_beispiele": [s["web_titel"] for s in inv["slides"] if s.get("web_titel") and ":" in s["web_titel"]][:40],
                   "anlaesse": [{"datum": e["datum"], "typ": e["typ"], "titel": e["titel"]} for e in events[:40]],
                   "headline_auftraege": [{"id": e["id"], "anlass": e["titel"], "slide": e["slide"]["titel"],
                                           "bisherige_headline": e["slide"].get("web_titel")} for e in todo]}
        try:
            r = llm.ask_json(IDEEN_SYSTEM, json.dumps(payload, ensure_ascii=False), IDEEN_SCHEMA)
            c = {"t": time.time(), "ideen": r.get("ideen", [])[:8],
                 "headlines": dict(c.get("headlines", {}), **{h["id"]: h["headline"][:160] for h in r.get("headlines", []) if h.get("id")})}
        except Exception as e:
            print("Ideen nicht möglich:", e)
    known = {i for s in inv["slides"] for i in s["ids"]}
    out = []
    for x in c.get("ideen", []):
        sid = re.sub(r"\D", "", x.get("slide_id") or "")
        art, why = x["art"], x["begruendung"]
        if art == "neu":  # Doppel-Check gegen den Bestand
            hit, _ = similar(x["headline"], inv["slides"])
            if hit:
                art, sid, why = "update", hit["ids"][0], why + " (gibt es schon als %s „%s“, daher als Update)" % (hit["ids"][0], hit["titel"])
        if art == "update" and sid not in known:
            continue
        out.append({"art": art, "headline": x["headline"][:160], "slide_id": sid or None, "anlass": x["anlass"][:160],
                    "datum": (x.get("datum") or "")[:10], "begruendung": why[:300]})
    json.dump(c, open(path, "w", encoding="utf-8"), ensure_ascii=False)
    return out, c.get("headlines", {})


def track_slides(inv, state):
    """Merkt sich, wann eine Slide zuletzt erschienen/aktualisiert wurde (BBW-Schlagzeilen-Schnittstelle; vom
    GitHub-Server aus derzeit gesperrt, dann bleibt der bekannte Stand)."""
    seen = state.setdefault("zuletzt", {})
    for p in (1, 2, 3):
        try:
            j = get("https://www.basketball-world.news/api/headlines/%d/100" % p, tries=1)
        except Exception:
            break
        for h in j.get("headlines", []):
            if h.get("type") == "Slideshow":
                d = datetime.strptime(h["datePublished"][4:15], "%b %d %Y").date().isoformat()
                if d > seen.get(str(h["id"]), {}).get("datum", ""):
                    seen[str(h["id"])] = {"datum": d, "headline": h["title"]}
    for h in load(os.path.join(HERE, "data", "bbw_headlines.json"), []):  # vom Radar gesammelt (läuft auch auf GitHub)
        m = re.search(r"/slideshow/.*-(\d+)$", h.get("url", ""))
        if m:
            d = h["time"][:10]
            if d > seen.get(m.group(1), {}).get("datum", ""):
                seen[m.group(1)] = {"datum": d, "headline": h["title"]}
    for s in inv["slides"]:
        for i in s["ids"]:
            z = seen.get(i)
            if z and z["datum"] > (s.get("zuletzt") or {}).get("datum", ""):
                s["zuletzt"] = z


# ---------------------------------------------------------------- Lauf
def run():
    os.makedirs(CACHE, exist_ok=True)
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    inv = load(SLIDES, {"slides": []})
    state = load(STATE, {})
    first = "werte" not in state
    track_slides(inv, state)
    events, boards = milestones(inv["slides"], state)
    if first:  # Startstand: noch keine „gerade passiert“-Meldungen
        events = [e for e in events if not e.get("jetzt")]
    # „Gerade passiert“ 36 Stunden lang zeigen (auch für den Push am Morgen, wenn es nachts passiert ist)
    keep = state.setdefault("jetzt", {})
    for e in events:
        if e.get("jetzt"):
            e["datum"] = TODAY.isoformat()
            keep[e["id"]] = {"t": time.time(), "e": e}
    for k in [k for k, v in keep.items() if v["t"] < time.time() - 36 * 3600]:
        del keep[k]
    have = {e["id"] for e in events}
    events += [dict(v["e"], datum=TODAY.isoformat()) for k, v in keep.items() if k not in have]
    titles = {i: s for s in inv["slides"] for i in s["ids"]}
    events += birthdays(inv) + anniversaries(cfg) + fahrplan(cfg, titles)
    # Überfällige Slides stehen nicht im Kalender, sondern im Themen-Reiter (themen.py liest „auffrischen“)
    auff = overdue(boards, state)
    for e in auff:
        h = template_headline(e)
        if h:
            e["headline"] = h
    # (4) Gewichtung nach Liga und deutschem Bezug; zu schwache Meilensteine fliegen raus
    gw = cfg.get("ereignis_gewichte", {})
    for e in events:
        if e["typ"] == "Meilenstein":
            e["score"] += gw.get("liga", {}).get(e.get("liga"), 0) + (gw.get("deutsch", 0) if "deutsch" in e["feat"] else 0)
    events = [e for e in events if e["typ"] != "Meilenstein" or e.get("jetzt") or "deutsch" in e["feat"] or e["score"] >= gw.get("min_meilenstein", 0)]
    # (2) automatisch „umgesetzt“: Slide des Ereignisses ist erschienen, seit das Ereignis zum ersten Mal auftauchte
    seit = state.setdefault("seit", {})
    for e in events:
        seit.setdefault(e["id"], TODAY.isoformat())
        sid = (e.get("slide") or {}).get("id")
        z = (titles.get(sid) or {}).get("zuletzt") if sid else None
        if z and z.get("datum", "") >= seit[e["id"]]:
            e["auto_done"] = {"datum": z["datum"], "headline": z.get("headline", "")}
            e["slide"]["zuletzt"] = z["datum"]
    for k in [k for k, v in seit.items() if v < (TODAY - timedelta(days=150)).isoformat()]:
        del seit[k]
    try:
        import feedback
        L = feedback.Learner("event")
    except Exception:
        L = None
    for e in events:
        if L:
            pts, why = L.adjust(e["feat"], e["titel"])
            e["score"] = round(e["score"] + pts)
            e["mark"] = L.mark(e["id"])
            if why:
                e["lernen"] = why
        e["score"] = max(0, min(99, e["score"]))
    events.sort(key=lambda e: (e["datum"], -e["score"]))
    # Slide-Ideen direkt in die Ereignisse einbauen: passende Slide -> an das stärkste Ereignis dazu hängen,
    # sonst als eigenes Ereignis am Anlass-Datum (ohne Datum: Liste „ohne festes Datum“)
    idee, heads = ideas(inv, sorted(events, key=lambda e: -e["score"]))
    for e in events:  # Headline im Stil der Redaktion: Claude, sonst Vorlage „Anlass: Thema der bisherigen Headline“
        h = heads.get(e["id"]) or template_headline(e)
        if h:
            e["headline"] = h
    by_slide = {}
    for e in sorted(events, key=lambda e: -e["score"]):
        if e.get("slide", {}).get("id"):
            by_slide.setdefault(e["slide"]["id"], e)
    for x in idee:
        vorschlag = {"art": x["art"], "headline": x["headline"], "begruendung": x["begruendung"]}
        host = by_slide.get(x.get("slide_id") or "")
        if not host:  # gleicher Tag und gleiche Person, z. B. Geburtstag
            host = next((e for e in events if e["datum"] == x.get("datum") and " ".join(e["titel"].split()[:2]) in x["anlass"]), None)
        if host and "idee" not in host:
            host["idee"] = vorschlag
            continue
        d = x.get("datum") or ""
        try:
            d = date.fromisoformat(d).isoformat() if date.fromisoformat(d) >= TODAY else ""
        except ValueError:
            d = ""
        e = {"id": ("id-" + re.sub(r"[^a-z0-9]", "", norm(x["headline"])))[:40], "typ": "Slide-Idee", "datum": d, "kurz": x["headline"].split(":")[0][:26],
             "titel": x["anlass"], "detail": "", "idee": vorschlag, "feat": ["typ:Idee", "art:" + x["art"]], "score": 70}
        if x.get("slide_id") in titles:
            s0 = titles[x["slide_id"]]
            e["slide"] = {"art": x["art"], "id": x["slide_id"], "titel": s0["titel"], "zuletzt": (s0.get("zuletzt") or {}).get("datum")}
        if L:
            e["mark"] = L.mark(e["id"])
            e["score"] = max(0, min(99, round(e["score"] + L.adjust(e["feat"], e["titel"])[0])))
        events.append(e)
    events.sort(key=lambda e: (e["datum"] or "9999", -e["score"]))
    json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    out = {"stand": datetime.now(ZoneInfo("Europe/Berlin")).isoformat(timespec="minutes"), "horizont": HORIZONT,
           "ereignisse": events, "auffrischen": auff,
           "bestand": {"slides": len(inv["slides"]), "legenden": len(inv.get("legenden", [])),
                       "luecken": [{"titel": s["titel"], "kategorie": s["kategorie"]} for s in inv["slides"] if not s["ids"]]}}
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print("Ereignisse:", len(events), "davon Meilensteine", sum(e["typ"] == "Meilenstein" for e in events), "· Ideen", len(idee))


if __name__ == "__main__":
    run()
