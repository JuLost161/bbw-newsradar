"""Ergebnisse für den BBW-Newsradar: holt Spiele der letzten ~36 Stunden, liest Boxscores
und bewertet jedes Spiel nach Relevanz für basketball-world.news.

Quellen: ESPN (NBA, NCAA, WNBA, mit Boxscore), EuroLeague-API (EuroLeague/EuroCup, mit Boxscore),
Spielkalender von basketball-world.news (BBL, ProA, ProB, BCL, FEC, Auslandsligen; nur Ergebnis).
"""
import json, os, re, html, time, unicodedata, urllib.request
import concurrent.futures as cf
import upcoming
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "box")
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
BERLIN = timezone(timedelta(hours=1))  # Winterzeit; für Datumsgrenzen genau genug


HOME_CLUBS = None  # unten gesetzt
LOGOS = {}  # Teamname -> Logo-URL, nebenbei aus dem BBW-Spielkalender gesammelt


def norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).replace("ß", "ss").lower().strip()


_DEK = None


def de_klub(team):
    """Deutscher Klub oder deutsches Nationalteam: dort braucht es in den Spielzeilen keinen deutschen Spieler als Beispiel."""
    global _DEK
    if _DEK is None:
        _DEK = [norm(k) for k in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"), encoding="utf-8"))["german_clubs"] if len(norm(k)) >= 5]
    t = norm(team)
    return "germany" in t or "deutschland" in t or any(k in t for k in _DEK)


def get(url, as_json=True):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
        b = r.read().decode("utf-8", "ignore")
    return json.loads(b) if as_json else b


def cached(key, final, fetch):
    """Boxscores beendeter Spiele ändern sich nicht mehr: einmal holen, danach aus dem Cache."""
    path = os.path.join(CACHE, re.sub(r"[^\w.-]", "_", key) + ".json")
    if os.path.exists(path):
        try:
            return json.load(open(path))
        except Exception:
            pass
    data = fetch()
    if final and data is not None:
        os.makedirs(CACHE, exist_ok=True)
        json.dump(data, open(path, "w"))
    return data


class Germans:
    def __init__(self, cfg):
        self.full = {norm(k): (k, v) for k, v in cfg["german_players"].items()}
        self.sur = {norm(k): k for k in cfg.get("unique_surnames", [])}

    def match(self, name):
        n = norm(name)
        if "," in n:  # EuroLeague-Format "THEIS, DANIEL"
            last, first = [x.strip() for x in n.split(",", 1)]
            n = first + " " + last
        if n in self.full:
            return self.full[n]
        last = n.split()[-1] if n else ""
        if last in self.sur:
            disp = " ".join(w.capitalize() for w in n.split())
            return disp, 0.6
        return None


def game_score(s):
    """Hollinger Game Score aus einer Statistikzeile."""
    return (s["pts"] + 0.4 * s["fgm"] - 0.7 * s["fga"] - 0.4 * (s["fta"] - s["ftm"]) + 0.7 * s["oreb"]
            + 0.3 * s["dreb"] + s["stl"] + 0.7 * s["ast"] + 0.7 * s["blk"] - 0.4 * s["pf"] - s["to"])


PERF_COMP = {"NBA": 1.0, "EuroLeague": 0.9, "Nationalteams": 0.85, "EuroCup": 0.75, "BBL": 0.75, "BBL-Pokal": 0.75, "BCL": 0.7, "WNBA": 0.6}
STAT_KEYS = ("min", "pts", "reb", "ast", "stl", "blk", "to", "fgm", "fga", "tpm", "tpa", "ftm", "fta")


def performance(gs, st, comp, star=False):
    """Rang einer Einzelleistung: Game Score plus Bonus für besondere Werte, gewichtet nach Wettbewerb und Starstatus.
    Gibt (Wert, Etikett) zurück, z. B. (52.3, "Triple-Double") oder (41.0, "42 PTS")."""
    pts, reb, ast, stl, blk, tpm = (st.get(k, 0) for k in ("pts", "reb", "ast", "stl", "blk", "tpm"))
    tens = sum(v >= 10 for v in (pts, reb, ast, stl, blk))
    bonus, tags = 0, []
    if tens >= 3: bonus += 10; tags.append("Triple-Double")
    if pts >= 50: bonus += 15
    elif pts >= 40: bonus += 8
    elif pts >= 30: bonus += 3
    if pts >= 20 and reb >= 20: bonus += 6; tags.append("20/20")
    if ast >= 15: bonus += 5; tags.append("%d AST" % ast)
    if reb >= 18 and "20/20" not in tags: bonus += 4; tags.append("%d REB" % reb)
    if blk >= 7: bonus += 5; tags.append("%d BLK" % blk)
    if stl >= 6: bonus += 4; tags.append("%d STL" % stl)
    if tpm >= 9: bonus += 5; tags.append("%d Dreier" % tpm)
    if pts >= 30 or not tags:
        tags.insert(0 if pts >= 40 else len(tags), "%d PTS" % pts)
    if tens == 2 and "Triple-Double" not in tags:
        tags.append("Double-Double")
    val = (gs + bonus) * PERF_COMP.get(comp, 0.6) * (1.15 if star else 1.0)
    if "Triple-Double" in tags and pts >= 30:  # „45 PTS · Triple-Double“
        tags.remove("%d PTS" % pts); tags.insert(0, "%d PTS" % pts)
    return round(val, 1), " · ".join(tags[:2])


def line_text(s):
    parts = ["%d Pkt" % s["pts"], "%d Reb" % s["reb"], "%d Ast" % s["ast"]]
    if s["stl"] >= 3: parts.append("%d Stl" % s["stl"])
    if s["blk"] >= 3: parts.append("%d Blk" % s["blk"])
    parts.append("%d/%d FG" % (s["fgm"], s["fga"]))
    if s["tpa"]: parts.append("%d/%d Dreier" % (s["tpm"], s["tpa"]))
    return ", ".join(parts) + " in %s Min." % s["min"]


# ---------- ESPN ----------
def split2(v):
    try:
        a, b = v.split("-"); return int(a), int(b)
    except Exception:
        return 0, 0


def espn_players(summary, team_by_id):
    out = []
    for team in summary.get("boxscore", {}).get("players", []):
        tname = team["team"]["displayName"]
        for st in team.get("statistics", []):
            keys = st.get("names") or st.get("labels") or []
            for a in st.get("athletes", []):
                if a.get("didNotPlay") or not a.get("stats"):
                    out.append({"name": a["athlete"]["displayName"], "team": tname, "dnp": True}); continue
                v = dict(zip(keys, a["stats"]))
                fgm, fga = split2(v.get("FG", "0-0")); tpm, tpa = split2(v.get("3PT", "0-0")); ftm, fta = split2(v.get("FT", "0-0"))
                i = lambda k: int(re.sub(r"[^\d-]", "", str(v.get(k, 0))) or 0)
                s = {"min": v.get("MIN", "0"), "pts": i("PTS"), "reb": i("REB"), "ast": i("AST"), "stl": i("STL"), "blk": i("BLK"),
                     "to": i("TO"), "pf": i("PF"), "oreb": i("OREB"), "dreb": i("DREB"), "fgm": fgm, "fga": fga, "tpm": tpm, "tpa": tpa, "ftm": ftm, "fta": fta}
                out.append({"name": a["athlete"]["displayName"], "team": tname, "dnp": False, "s": s})
    return out


def espn(sport, comp, dates, team_filter=None):
    games = []
    for d in dates:
        url = "https://site.api.espn.com/apis/site/v2/sports/basketball/%s/scoreboard?dates=%s&limit=400%s" % (
            sport, d, "&groups=50" if sport == "mens-college-basketball" else "")
        try:
            sb = get(url)
        except Exception:
            continue
        for e in sb.get("events", []):
            c = e["competitions"][0]
            teams = {t["homeAway"]: t for t in c["competitors"]}
            if team_filter and not any(t["team"]["displayName"] in team_filter for t in teams.values()):
                continue
            state = e["status"]["type"]["state"]
            if state == "pre":
                upcoming.add("espn-%s-%s" % (sport, e["id"]), comp, e["date"], teams["home"]["team"]["displayName"], teams["away"]["team"]["displayName"],
                             " · ".join(n.get("headline", "") for n in c.get("notes", []) if n.get("headline")),
                             next((l["href"] for l in e.get("links", []) if "summary" in l.get("rel", []) or "gamecast" in l.get("rel", [])), ""))
                continue
            side = lambda t: {"name": t["team"]["displayName"], "short": t["team"].get("shortDisplayName") or t["team"]["displayName"],
                              "score": int(t.get("score") or 0), "record": (t.get("records") or [{}])[0].get("summary", "")}
            link = next((l["href"] for l in e.get("links", []) if "summary" in l.get("rel", []) or "gamecast" in l.get("rel", [])), "")
            games.append({"key": "espn-%s-%s" % (sport, e["id"]), "src": "espn", "sport": sport, "eid": e["id"], "comp": comp,
                          "start": e["date"], "state": "live" if state == "in" else "final",
                          "ot": e["status"].get("period", 4) > (4 if sport != "mens-college-basketball" else 2),
                          "home": side(teams["home"]), "away": side(teams["away"]),
                          "note": " · ".join(n.get("headline", "") for n in c.get("notes", []) if n.get("headline")),
                          "link": link})
    def box(g):
        fetch = lambda: espn_players(get("https://site.api.espn.com/apis/site/v2/sports/basketball/%s/summary?event=%s" % (g["sport"], g["eid"])), None)
        try:
            g["players"] = cached(g["key"], g["state"] == "final", fetch)
        except Exception:
            g["players"] = []
        return g
    with cf.ThreadPoolExecutor(6) as ex:
        return list(ex.map(box, games))


# ---------- EuroLeague / EuroCup ----------
def euroleague(code, comp, season_year, since, until):
    season = "%s%d" % (code, season_year)
    try:
        data = get("https://api-live.euroleague.net/v2/competitions/%s/seasons/%s/games" % (code, season))["data"]
    except Exception:
        return []
    games = []
    for d in data:
        try:
            t = datetime.fromisoformat(d["utcDate"].replace("Z", "+00:00"))
        except Exception:
            continue
        if t.tzinfo is None: t = t.replace(tzinfo=timezone.utc)
        if t > datetime.now(timezone.utc) and not d.get("played"):
            upcoming.add("el-%s-%s" % (season, d["gameCode"]), comp, t, d["local"]["club"]["name"], d["road"]["club"]["name"], d.get("roundName") or "")
        if not (since <= t <= until) or t > datetime.now(timezone.utc):
            continue
        side = lambda x: {"name": x["club"]["name"], "short": x["club"].get("abbreviatedName") or x["club"]["name"], "score": int(x.get("score") or 0), "record": ""}
        games.append({"key": "el-%s-%s" % (season, d["gameCode"]), "src": "el", "code": d["gameCode"], "season": season, "comp": comp,
                      "start": t.isoformat(), "state": "final" if d.get("played") else "live", "ot": False,
                      "home": side(d["local"]), "away": side(d["road"]), "note": d.get("roundName") or "", "link": ""})
    def box(g):
        def fetch():
            b = get("https://live.euroleague.net/api/Boxscore?gamecode=%s&seasoncode=%s" % (g["code"], g["season"]))
            g["ot"] = len(b.get("ByQuarter", [{}])[0]) > 5 if b.get("ByQuarter") else False
            out = []
            for team in b.get("Stats", []):
                for p in team.get("PlayersStats", []):
                    if not p.get("Minutes") or p["Minutes"] in ("DNP", "0:00"):
                        continue
                    s = {"min": p["Minutes"].split(":")[0], "pts": p["Points"], "reb": p["TotalRebounds"], "ast": p["Assistances"], "stl": p["Steals"],
                         "blk": p["BlocksFavour"], "to": p["Turnovers"], "pf": p["FoulsCommited"], "oreb": p["OffensiveRebounds"], "dreb": p["DefensiveRebounds"],
                         "fgm": p["FieldGoalsMade2"] + p["FieldGoalsMade3"], "fga": p["FieldGoalsAttempted2"] + p["FieldGoalsAttempted3"],
                         "tpm": p["FieldGoalsMade3"], "tpa": p["FieldGoalsAttempted3"], "ftm": p["FreeThrowsMade"], "fta": p["FreeThrowsAttempted"], "pir": p.get("Valuation")}
                    out.append({"name": p["Player"], "team": team.get("Team", ""), "dnp": False, "s": s})
            return {"players": out, "ot": g["ot"], "live": bool(b.get("Live"))}
        try:
            r = cached(g["key"], g["state"] == "final", fetch)
            g["players"], g["ot"] = r["players"], r["ot"]
            if r.get("live"): g["state"] = "live"
        except Exception:
            g["players"] = []
        return g
    with cf.ThreadPoolExecutor(4) as ex:
        return list(ex.map(box, games))


# ---------- Spielkalender basketball-world.news ----------
def bbw_calendar(days):
    games, errs, sizes = [], [], []
    for day in days:
        try:
            h = get("https://www.basketball-world.news/matchkalender/" + day.strftime("%d-%m-%Y"), as_json=False)
        except Exception as e:
            errs.append(str(e)[:80])
            if "403" in str(e) or "429" in str(e):
                break  # Seite sperrt uns: nicht weiter anfragen
            continue
        sizes.append(len(h))
        body = re.sub(r"<script.*?</script>", "", h.split("<body", 1)[-1], flags=re.S)
        tok = re.compile(r'href="/spieltag/([^/"]+)/[^"]*"[^>]*>(.*?)</a>'
                         r'|<a href="/verein/[^"]+/info"[^>]*>(.*?)</a>\s*<a[^>]*href="(/spiel/[^"]+?-(\d+)/(\w+))"[^>]*>(.*?)</a>\s*<a href="/verein/[^"]+/info"[^>]*>(.*?)</a>', re.S)
        # Liga je Spiel über die Wettbewerbs-ID: das erste Spiel nach einer Überschrift legt ID -> Liga fest. Spiele, die die Seite
        # ohne eigene Überschrift nachschiebt (z. B. Israel, ABA hinter dem BBL-Block), erben so nicht mehr fälschlich die letzte Liga.
        cid = dict((mm.group(2), mm.group(1)) for mm in re.finditer(r'data-competition="(\d+)"[^>]*?data-match="(\d+)"', h))
        lig, frisch = {}, False
        for m in tok.finditer(body):
            if m.group(1):
                frisch = True
                lg_ = m.group(1)
            elif frisch:
                frisch = False
                if cid.get(m.group(5)):
                    lig.setdefault(cid[m.group(5)], lg_)
        league, label = None, ""
        for m in tok.finditer(body):
            if m.group(1):
                league = m.group(1)
                label = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip()
                continue
            for chunk in (m.group(3), m.group(8)):
                im = re.search(r'<img src="([^"]+)" alt="([^"]+)"', chunk or "")
                if im:
                    LOGOS[html.unescape(im.group(2)).strip()] = html.unescape(im.group(1)).replace("w_25,h_25", "w_48,h_48")
            def team(chunk):
                names = [html.unescape(x).strip() for x in re.findall(r"<span[^>]*>([^<]{2,})</span>", chunk)]
                return names[-1] if names else ""
            score_html = m.group(7)
            raw = "|".join(x.strip() for x in re.sub(r"<[^>]+>", "|", score_html).split("|") if x.strip())
            sm = re.match(r"(\d+)\|:\|(\d+)", raw)
            slug = re.sub(r"-\d+$", "", m.group(4).split("/")[2])
            sh, _, sa = slug.partition("-gegen-")
            nice = lambda x: " ".join(w.capitalize() for w in re.sub(r"-\d{4}-.*$", "", x).split("-"))
            def pick(chunk, sl):
                im = re.search(r'<img src="[^"]+" alt="([^"]+)"', chunk or "")
                t = html.unescape(im.group(1)).strip() if im else team(chunk)  # Name aus dem HTML nur, wenn er zum Slug passt (React-Platzhalter liefern sonst Fremdnamen)
                return t if t and any(w in sl for w in re.findall(r"[a-z]{3,}", norm(t) + " " + norm(t.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")))) else nice(sl)
            games.append({"league": league, "label": label, "home": pick(m.group(3), sh), "away": pick(m.group(8), sa),
                          "url": "https://www.basketball-world.news" + m.group(4), "fid": m.group(5), "tab": m.group(6),
                          "score": (int(sm.group(1)), int(sm.group(2))) if sm else None,
                          "zeit": (re.search(r"\b(\d{2}:\d{2})\b", raw) or [None, ""])[1] if not sm else "",
                          "live": "text-yellow" in score_html and bool(sm), "ot": bool(re.search(r"OT|n\.V\.", raw)), "day": day.isoformat()})
            c_ = cid.get(m.group(5))
            if c_ and lig.get(c_, games[-1]["league"]) != games[-1]["league"] or c_ and c_ not in lig:
                games[-1]["league"], games[-1]["label"] = lig.get(c_), ""
    if not games:
        raise RuntimeError("Kalender leer: %s / Seitengrößen %s" % ("; ".join(errs) or "keine Fehler", sizes))
    return games


BBW_COMP = {"bbl": "BBL", "pro-a": "ProA", "pro-b-nord": "ProB", "pro-b-sued": "ProB", "bbl-pokal": "BBL-Pokal",
            "dbbl": "DBBL", "frauen-bbl": "DBBL", "basketball-champions-league": "Champions League", "fiba-europe-cup": "FIBA Europe Cup",
            "euroleague": "EuroLeague", "eurocup": "EuroCup", "nba": "NBA",
            "nba-g-league": "G League", "nba-g-league-showcase-cup": "G League"}


def tokens(name):
    return set(w for w in re.findall(r"[a-z]{3,}", norm(name)) if w not in ("basketball", "club", "the", "bc", "kk", "aktor"))


# ---------- Bewertung ----------
def assess(g, cfg, G, now):
    W = cfg["comp_weights"].get(g["comp"], cfg["comp_weights"]["Ausland"])
    reasons, ger_lines = [], []
    # Deutsche Klubs / DBB
    D = 0
    names = g["home"]["name"] + " " + g["away"]["name"]
    if g["comp"] in ("BBL", "ProA", "ProB", "DBBL", "BBL-Pokal"):
        D = cfg["german_team_points"]["domestic"]
    for club, pts in cfg["german_clubs_abroad"].items():  # deutsche Klubs im Europapokal, DBB-Teams
        if norm(club) in norm(names):
            D = max(D, pts); reasons.append(club)
    for club, who in cfg["clubs_with_germans"].items():  # Auslandsklubs ohne Boxscore
        if norm(club) in norm(names) and not g.get("players"):
            D = max(D, 10); reasons.append("mit " + who)
    # Deutsche Spieler
    P, best = 0, None
    sides = set()
    for p in g.get("players") or []:
        m = G.match(p["name"])
        if not m:
            continue
        disp, prom = m
        if p.get("dnp"):
            ger_lines.append({"name": disp, "team": p["team"], "dnp": True, "gs": -1, "text": "nicht eingesetzt"})
            continue
        s = p["s"]
        gs = round(game_score(s), 1)
        sides.add(p["team"])
        bonus = (6 if s["pts"] >= 30 else 3 if s["pts"] >= 20 else 0)
        dd = sum(1 for k in ("pts", "reb", "ast", "stl", "blk") if s[k] >= 10)
        bonus += 8 if dd >= 3 else 3 if dd == 2 else 0
        val = (max(0, min(gs, 35)) * 0.9 + bonus) * (0.6 + 0.4 * prom)
        tags = (["Triple-Double"] if dd >= 3 else ["Double-Double"] if dd == 2 else [])
        ger_lines.append({"name": disp, "team": p["team"], "dnp": False, "gs": gs, "pts": s["pts"], "text": line_text(s), "tags": tags, "val": round(val, 1),
                          "st": {k: s.get(k, 0) for k in ("min", "pts", "reb", "ast", "stl", "blk", "to", "fgm", "fga", "tpm", "tpa", "ftm", "fta")}})
        if val > P:
            P, best = val, disp
    extra = sum(1 for l in ger_lines if not l["dnp"] and l["gs"] >= 10) - 1
    if extra > 0: P += 3 * extra
    if len(sides) >= 2 and g["comp"] not in DOMESTIC:  # in deutschen Ligen ist das der Normalfall
        P += 6; reasons.append("deutsches Duell")
    P = min(P, 40)
    if best: reasons.insert(0, best)
    # Spannung
    hs, as_ = g["home"]["score"], g["away"]["score"]
    margin = abs(hs - as_)
    S = (8 if margin <= 3 else 5 if margin <= 6 else 0) + (5 if g.get("ot") else 0)
    if margin <= 3: reasons.append("knapp")
    if g.get("ot"): reasons.append("Verlängerung")
    # Starleistung (alle Spieler)
    X, star = 0, None
    for p in g.get("players") or []:
        if p.get("dnp"): continue
        s = p["s"]
        dd = sum(1 for k in ("pts", "reb", "ast") if s[k] >= 10)
        x = 12 if s["pts"] >= 50 else 8 if s["pts"] >= 40 else 6 if dd >= 3 else 0
        if x > X:
            X, star = x, "%s %d Pkt" % (p["name"].title() if "," in p["name"] else p["name"], s["pts"]) + (" (Triple-Double)" if dd >= 3 and s["pts"] < 40 else "")
    if star: reasons.append(star)
    # Bedeutung: K.-o.-Spiel, Topspiel, Überraschung
    B = 0
    if re.search(r"Cup|Playoff|Final|Semifinal|Quarterfinal|Halbfinale|Viertelfinale|Pokal", g.get("note", ""), re.I):
        B += 8; reasons.append(g["note"])
    def pct(r):
        try:
            w, l = [int(x) for x in r.split("-")[:2]]; return w / max(1, w + l), w + l
        except Exception:
            return None, 0
    ph, nh = pct(g["home"].get("record", "")); pa, na = pct(g["away"].get("record", ""))
    if ph is not None and pa is not None and nh >= 8 and na >= 8:
        if ph >= 0.6 and pa >= 0.6: B += 4; reasons.append("Topspiel")
        win, lose = (ph, pa) if hs > as_ else (pa, ph)
        if lose - win >= 0.25: B += 5; reasons.append("Überraschung")
    raw = W + D + P + S + X + B
    # Frische und Abdeckung
    try:
        start = datetime.fromisoformat(g["start"].replace("Z", "+00:00"))
    except Exception:
        start = now
    hours = max(0.0, (now - start).total_seconds() / 3600 - 2)  # ~2 h Spieldauer
    F = 1.0 if hours <= 10 else max(0.4, 0.5 ** ((hours - 10) / 20))
    if g["state"] == "live": F = 0.85
    C = 0.7 if g.get("covered") else 1.0
    score = int(round(min(100, raw * 1.5) * F * C))
    if g["comp"] in ("BBL", "EuroLeague", "EuroCup", "Champions League", "FIBA Europe Cup", "Nationalteams") and D:
        skill = "/spielbericht"
    elif P >= 15:
        skill = "/spielbericht"
    elif g["comp"] == "NBA":
        skill = "/roundup"
    else:
        skill = "/news"
    ger_lines.sort(key=lambda l: -l["gs"])
    return {"score": score, "parts": {"W": W, "D": D, "P": round(P, 1), "S": S, "X": X, "B": B, "F": round(F, 2), "C": C},
            "reasons": list(dict.fromkeys(r for r in reasons if r))[:6], "germans": ger_lines, "skill": skill}


def top_lines(g, per_team=2):
    """Topscorer je Team (ohne die Deutschen, die extra stehen) für die Ergebnisliste."""
    out = []
    ps = [p for p in g.get("players") or [] if not p.get("dnp") and p.get("s")]
    for team in dict.fromkeys(p["team"] for p in ps):
        best = sorted((p for p in ps if p["team"] == team), key=lambda p: (-p["s"]["pts"], -game_score(p["s"])))[:per_team]
        for p in best:
            s = p["s"]
            n = p["name"]
            if "," in n:
                last, first = [x.strip() for x in n.split(",", 1)]
                n = (first.title() + " " + last.title()).strip()
            tag = "Triple-Double" if sum(v >= 10 for v in (s["pts"], s["reb"], s["ast"], s["stl"], s["blk"])) >= 3 else \
                  "Double-Double" if sum(v >= 10 for v in (s["pts"], s["reb"], s["ast"], s["stl"], s["blk"])) >= 2 else ""
            out.append({"name": n, "team": team, "pts": s["pts"], "text": line_text(s), "tag": tag, "gs": round(game_score(s), 1)})
    return out


# Modul -> Ligen im BBW-Kalender, die es ersetzt ("*" = alle Auslandsligen)
OFFICIAL = {"bbl": {"bbl", "bbl-pokal"},
            "zweite_liga": {"pro-a", "pro-b-nord", "pro-b-sued", "dbbl", "frauen-bbl"},
            "fiba": {"basketball-champions-league", "fiba-europe-cup", "nba-g-league", "nba-g-league-showcase-cup"},
            "europa": set()}

DOMESTIC = {"BBL", "BBL-Pokal", "ProA", "ProB", "DBBL"}
ONLY_GERMANS = {"G League", "NCAA", "Ausland"}


def run(cfg):
    global LEARN
    import feedback
    LEARN = feedback.Learner("res")
    rc = cfg["results"]
    import ncaa_scan
    ncaa = ncaa_scan.players(rc)  # deutsche College-Spieler (Redaktionsliste, Teamwechsel per Kader-Scan)
    for ns in ncaa.values():
        for n in ns:
            rc["german_players"].setdefault(n, 0.45)
    G = Germans(rc)
    now = datetime.now(timezone.utc)
    us_days = [(now - timedelta(days=k)).astimezone(timezone(timedelta(hours=-5))).strftime("%Y%m%d") for k in range(8, -4, -1)]  # bis in drei Tagen (US-Zeit), für die Vorschau
    us_days = list(dict.fromkeys(us_days))
    de_days = [(now - timedelta(days=k)).astimezone(BERLIN).date() for k in range(7, -1, -1)]
    since = now - timedelta(hours=rc["window_hours"])
    status = {}
    jobs = {
        "nba": lambda: espn("nba", "NBA", us_days),
        "ncaa": lambda: espn("mens-college-basketball", "NCAA", us_days, set(ncaa)),
        "wnba": lambda: espn("wnba", "WNBA", us_days),
        "el": lambda: euroleague("E", "EuroLeague", rc["season_year"], since, now),
        "ec": lambda: euroleague("U", "EuroCup", rc["season_year"], since, now),
        "bbw": lambda: bbw_calendar(de_days),
    }
    # Offizielle Ligaquellen (sources/*.py), jeweils mit fetch(since, until)
    import importlib
    for mod in OFFICIAL:
        try:
            m = importlib.import_module("sources." + mod)
            jobs[mod] = (lambda m=m: m.fetch(since, now))
        except Exception as e:
            status[mod] = "Fehler: %s" % str(e)[:60]
    res = {}
    with cf.ThreadPoolExecutor(8) as ex:
        futs = {k: ex.submit(f) for k, f in jobs.items()}
        for k, f in futs.items():
            try:
                res[k] = f.result(); status[k] = len(res[k])
            except Exception as e:
                res[k] = []; status[k] = "Fehler: %s" % str(e)[:60]
    games = res["nba"] + res["ncaa"] + res["wnba"] + res["el"] + res["ec"]
    official = set()
    for mod, leagues in OFFICIAL.items():
        if res.get(mod):
            games += res[mod]
            official |= leagues
    cal = res["bbw"]
    # Abdeckung: hat basketball-world.news schon einen Spielbericht (Link endet auf /bericht)?
    for g in games:
        th, ta = tokens(g["home"]["name"]), tokens(g["away"]["name"])
        for c in cal:
            if th & tokens(c["home"]) and ta & tokens(c["away"]):
                g["bbw"] = c["url"]; g["covered"] = c["tab"] == "bericht"; break
    # Kalenderspiele ohne eigene Quelle (BBL, ProA, BCL, FEC, Auslandsligen)
    own = {"nba", "euroleague", "eurocup"} | official
    reserve_raw = []  # weniger relevante Spiele (ohne Deutsche, ProA/ProB): füllen auf der Startseite die Kachel „Wichtigste Spiele“ auf
    for c in cal:
        if c["league"] in own or not c["score"]:
            continue
        comp = BBW_COMP.get(c["league"], "Ausland")
        reserve_only = comp in ("Ausland", "G League") and not any(norm(k) in norm(c["home"] + " " + c["away"]) for k in rc["clubs_with_germans"])
        # Auslandsligen nur, wenn ein Klub mit deutschem Spieler beteiligt ist – sonst nur als Reserve für die Startseite
        start = datetime.fromisoformat(c["day"]).replace(hour=19, tzinfo=BERLIN)
        (reserve_raw if reserve_only else games).append({"key": "bbw-" + c["fid"], "src": "bbw", "comp": comp, "start": start.isoformat(), "state": "live" if c["live"] else "final",
                      "ot": c["ot"], "home": {"name": c["home"], "short": c["home"], "score": c["score"][0], "record": ""},
                      "away": {"name": c["away"], "short": c["away"], "score": c["score"][1], "record": ""},
                      "note": c["label"].split(",", 1)[-1].strip() if comp == "Ausland" else "", "link": c["url"], "bbw": c["url"],
                      "covered": c["tab"] == "bericht", "players": []})
    global HOME_CLUBS
    HOME_CLUBS = [norm(k) for k in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"), encoding="utf-8"))["german_clubs"] if len(norm(k)) >= 5]
    out, germans, perfs, ger_team, star_team = [], [], [], {}, {}
    STARS = [k for k in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"), encoding="utf-8"))["stars"] if len(k) > 4]
    for g in games:
        try:
            start = datetime.fromisoformat(g["start"].replace("Z", "+00:00"))
        except Exception:
            continue
        if start < since:
            continue
        if g["comp"] in ("ProA", "ProB"):
            reserve_raw.append(g)
            continue  # ProA/ProB sind für die Ergebnisliste nicht relevant
        a = assess(g, rc, G, now)
        # G League, College und Auslandsligen: nur relevant, wenn ein Deutscher gespielt hat – und nur seine Leistung zählt
        if g["comp"] in ONLY_GERMANS:
            if not any(not l["dnp"] for l in a["germans"]):
                reserve_raw.append(g)
                continue
            a["parts"]["S"] = a["parts"]["X"] = a["parts"]["B"] = 0
            a["parts"]["W"] = 6  # Grundwert: ein Deutscher war im Einsatz
            a["reasons"] = [r for r in a["reasons"] if r not in ("knapp", "Topspiel", "Überraschung", "Verlängerung")]
        if g["comp"] == "Nationalteams" and not a["parts"]["D"] and not a["germans"]:
            a["parts"]["W"] = 4  # fremde Länderspiele nur am Rand
        feats = ["comp:" + g["comp"], "team:" + g["home"]["name"], "team:" + g["away"]["name"]] + ["ger:" + l["name"] for l in a["germans"] if not l["dnp"]]
        L, why = LEARN.adjust(feats)
        p = a["parts"]
        raw = p["W"] + p["D"] + p["P"] + p["S"] + p["X"] + p["B"]
        a["score"] = int(round(min(100, max(0, raw * 1.5 + L)) * p["F"] * p["C"]))
        p["L"] = L
        a.update({"feat": feats, "learn": why, "fb": LEARN.mark(g["key"])})
        if g["src"] == "bbw" and g["comp"] == "BBL" and a["score"] < 1:
            continue
        for side in ("home", "away"):  # Kürzel wie "FCB" durch den Namen ersetzen
            sd = g[side]
            if sd.get("name") and (not sd.get("short") or (len(sd["short"]) <= 4 and sd["short"].isupper())):
                sd["short"] = sd["name"]
        item = {"key": g["key"], "comp": g["comp"], "state": g["state"], "start": g["start"], "ot": g.get("ot", False),
                "home": {k: g["home"][k] for k in ("name", "short", "score", "record")}, "away": {k: g["away"][k] for k in ("name", "short", "score", "record")},
                "note": g.get("note", ""), "link": g.get("link") or g.get("bbw") or "", "bbw": g.get("bbw"), "covered": bool(g.get("covered")),
                "boxscore": bool(g.get("players")), "top": top_lines(g), **a}
        item["deKlub"] = [g[sd]["name"] for sd in ("home", "away") if g["comp"] in DOMESTIC or de_klub(g[sd]["name"])]
        out.append(item)
        for l in a["germans"]:  # wer zuletzt für welches Team gespielt hat -> erwartete Deutsche in der Vorschau
            if not l["dnp"]:
                ger_team.setdefault(norm(l["team"]), set()).add(l["name"])
        for pl in g.get("players") or []:
            if not pl.get("dnp") and any(k.lower() in pl["name"].lower() for k in STARS):
                star_team.setdefault(norm(pl["team"]), set()).add(pl["name"])
        # Besondere Leistungen nicht-deutscher Spieler (nur in Wettbewerben, in denen das ganze Spiel zählt)
        if g["comp"] not in ONLY_GERMANS and g["state"] in ("final", "live"):
            gnames = {norm(l["name"]) for l in a["germans"]}
            for pl in g.get("players") or []:
                if pl.get("dnp") or norm(pl["name"]) in gnames or not pl.get("s"):
                    continue
                st = {k: pl["s"].get(k, 0) for k in STAT_KEYS}
                star = any(k.lower() in pl["name"].lower() for k in STARS)
                val, tag = performance(game_score(pl["s"]), st, g["comp"], star)
                if val < 22:
                    continue
                home = norm(pl["team"])[:5] in norm(g["home"]["name"]) or norm(g["home"]["short"])[:5] in norm(pl["team"])
                perfs.append({"name": pl["name"], "team": pl["team"], "comp": g["comp"], "st": st, "gs": round(game_score(pl["s"]), 1),
                              "text": line_text(pl["s"]), "perf": val, "tag": tag, "star": star, "de": False,
                              "opp": g["away"]["short"] if home else g["home"]["short"],
                              "won": ((g["home"]["score"] > g["away"]["score"]) == home) if g["state"] == "final" else None,
                              "result": "%d:%d" % (g["home"]["score"], g["away"]["score"]), "start": g["start"], "key": g["key"], "link": item["link"]})
        for l in a["germans"]:
            if g["comp"] in DOMESTIC or l["team"] == "Germany" or any(c in norm(l["team"]) for c in HOME_CLUBS):
                continue  # nur Deutsche im Ausland
            if l["dnp"] and G.full.get(norm(l["name"]), ("", 0))[1] < 0.7:
                continue
            won = (g["home"]["score"] > g["away"]["score"]) == (norm(l["team"])[:5] in norm(g["home"]["name"]) or norm(g["home"]["short"])[:5] in norm(l["team"]))
            opp = g["away"]["short"] if norm(l["team"])[:5] in norm(g["home"]["name"]) or norm(g["home"]["short"])[:5] in norm(l["team"]) else g["home"]["short"]
            germans.append({**l, "comp": g["comp"], "opp": opp, "won": won if g["state"] == "final" else None,
                            "result": "%d:%d" % (g["home"]["score"], g["away"]["score"]), "start": g["start"], "key": g["key"], "link": item["link"]})
    out.sort(key=lambda x: -x["score"])
    germans.sort(key=lambda l: (l["dnp"], -l["gs"]))
    for l in germans:
        if not l["dnp"] and l.get("st"):
            l["perf"], l["tag"] = performance(l["gs"], l["st"], l["comp"])
            l["de"] = True
    # je Tag (deutsche Zeit) die 12 besten Leistungen behalten; die Seite zeigt davon die Top 10 plus alle Deutschen
    by_day = {}
    for p in sorted(perfs, key=lambda p: -p["perf"]):
        d = datetime.fromisoformat(p["start"].replace("Z", "+00:00")).astimezone(BERLIN).date().isoformat()
        if len(by_day.setdefault(d, [])) < 12:
            by_day[d].append(p)
    tops = sorted((p for v in by_day.values() for p in v), key=lambda p: -p["perf"])
    ger_team = remember_teams(ger_team)
    # Reserve: nur laufende und beendete Spiele der letzten 30 Stunden, nach Wettbewerb (Europa vor USA-Unterbau), höchstens 15
    rang = {"Ausland": 0, "ProA": 1, "G League": 2, "NCAA": 3, "ProB": 4}
    reserve = []
    # Dubletten raus (dasselbe Spiel aus Ligaquelle und BBW-Kalender, falsch einsortierte NBA-Spiele im Kalender): Ligaquelle gewinnt
    seen = [(tokens(x["home"]["name"]), tokens(x["away"]["name"])) for x in out]
    dup = lambda h, a: any((h & sh and a & sa) or (h & sa and a & sh) for sh, sa in seen)
    for g in sorted(reserve_raw, key=lambda g: g.get("src") == "bbw"):
        th, ta = tokens(g["home"]["name"]), tokens(g["away"]["name"])
        if not th or not ta or dup(th, ta):
            continue
        seen.append((th, ta))
        try:
            st = datetime.fromisoformat(g["start"].replace("Z", "+00:00"))
        except Exception:
            continue
        if st < now - timedelta(hours=30) or g.get("state") not in ("final", "live", "in"):
            continue
        reserve.append({"key": g["key"], "comp": g["comp"], "state": g["state"], "start": g["start"], "ot": g.get("ot", False), "reserve": True,
                        "home": {k: g["home"].get(k, "") for k in ("name", "short", "score")}, "away": {k: g["away"].get(k, "") for k in ("name", "short", "score")},
                        "note": g.get("note", ""), "link": g.get("link") or g.get("bbw") or "", "score": 0})
    reserve.sort(key=lambda g: (rang.get(g["comp"], 5), g["start"]))
    return {"results": out[: rc["max_games"]], "germanLines": germans, "topLines": tops, "upcoming": preview(rc, ger_team, star_team),
            "reserve": reserve[:15], "resultSources": status}


def remember_teams(ger_team, days=45):
    """Wer zuletzt für welches Team gespielt hat, dauerhaft (45 Tage seit dem letzten Einsatz) statt nur aus den Spielen
    der letzten Tage: So bleiben z. B. College-Teams mit Deutschen auch nach einer längeren Spielpause in der Vorschau."""
    path = os.path.join(HERE, ".cache", "ger_team.json")
    try:
        mem = json.load(open(path, encoding="utf-8"))
    except Exception:
        mem = {}
    now = time.time()
    for team, names in ger_team.items():
        for n in names:
            mem.setdefault(team, {})[n] = now
    mem = {t: {n: ts for n, ts in v.items() if now - ts < days * 86400} for t, v in mem.items()}
    mem = {t: v for t, v in mem.items() if v}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(mem, open(path, "w", encoding="utf-8"), ensure_ascii=False)
    return {t: set(v) for t, v in mem.items()}


FULL = {"Tilly": "Christoph Tilly"}  # Nachnamen aus clubs_with_germans ohne Eintrag in german_players


def preview(rc, ger_team, star_team, alle_el=False):
    """Spiele der nächsten 72 Stunden mit erwarteten Deutschen/Stars (aus den Einsätzen der letzten 7 Tage) und Vorschau-Score."""
    clubs = {norm(k): v for k, v in json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))["german_clubs"].items() if len(norm(k)) >= 5}
    rcfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))["results"]
    full = lambda n: next((k for k in rcfg["german_players"] if k.split()[-1] == n), FULL.get(n, n))
    fixed = {k: [full(n)] for k, n in rcfg["clubs_with_germans"].items()}
    import ncaa_scan
    fixed.update(ncaa_scan.players(rcfg))  # College-Teams mit deutschen Spielern
    def who(team, m, extra=False):
        # ganzer Teamname muss passen (nicht nur der Anfang: „Oklahoma City Blue“ ist nicht „Oklahoma City Thunder“,
        # „Golden State Warriors“ nicht „Marquette Golden Eagles“)
        t = norm(team)
        names = {n for k, ns in m.items() if k and len(min(k, t, key=len)) >= 5 and (k == t or k in t or t in k) for n in ns}
        names = {norm(n): n for n in names}
        if extra:  # feste Zuordnung (config: clubs_with_germans, ncaa_players), z. B. Tilly bei den Oklahoma City Blue; Schreibweise der Redaktion gewinnt
            names.update({norm(n): n for k, ns in fixed.items() if norm(k) in t for n in ns})
        return sorted(names.values())
    out = []
    for u in upcoming.UP.values():
        if u["comp"] in ("ProA", "ProB"):
            continue
        hg, ag = who(u["home"], ger_team, True), who(u["away"], ger_team, True)
        stars = who(u["home"], star_team) + who(u["away"], star_team)
        if u["comp"] in ONLY_GERMANS and not (hg or ag):
            continue
        names = norm(u["home"] + " " + u["away"])
        W = rc["comp_weights"].get(u["comp"], rc["comp_weights"]["Ausland"])
        D = 25 if "germany" in names or "deutschland" in names else round(max([v for k, v in clubs.items() if k in names] or [0]) * 0.6)
        # Nur Relevantes: deutsche Beteiligung (Spieler, Klub, Nationalteam, Ligen in DE), jedes NBA-Spiel, EuroLeague-Topspiele
        top = sum(any(norm(c) in norm(t) for c in rcfg.get("euroleague_top", [])) for t in (u["home"], u["away"])) == 2
        if not (hg or ag or D or u["comp"] in DOMESTIC or u["comp"] == "NBA" or (u["comp"] == "EuroLeague" and (top or alle_el))):
            continue
        score = min(100, round((W + D + min(24, 8 * len(hg + ag)) + min(10, 5 * len(stars))) * 1.5))
        # Deutsche nur nennen, wenn sie bei einem nicht-deutschen Klub spielen (bei ALBA, Vechta & Co. ist das selbstverständlich)
        dom = u["comp"] in DOMESTIC
        hg, ag = ([] if dom or de_klub(u["home"]) else hg), ([] if dom or de_klub(u["away"]) else ag)
        out.append({**u, "germans": {"home": hg[:3], "away": ag[:3]}, "stars": stars[:3], "score": score})
    return sorted(out, key=lambda x: x["start"])


if __name__ == "__main__":
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    t = time.time()
    r = run(cfg)
    print(r["resultSources"], "%.0fs" % (time.time() - t))
    for g in r["results"][:25]:
        print(g["score"], g["comp"], g["state"], "%s %d:%d %s" % (g["home"]["short"], g["home"]["score"], g["away"]["score"], g["away"]["short"]), g["reasons"], g["parts"], "COV" if g["covered"] else "")
    for l in r["germanLines"][:15]:
        print(" ", l["name"], l["comp"], l.get("text"), l.get("gs"), "vs", l["opp"], l["won"])
