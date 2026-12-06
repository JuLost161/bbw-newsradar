"""Deutsche Spieler in ausländischen europäischen Ligen (nationale Ligaspiele).

Offizielle Ligaquellen (nur stdlib, normaler Browser-User-Agent):
  Liga ACB (ESP)      acb.com/es/liga/partidos + live.acb.com/partidos/<slug>-<id>/estadisticas
                      (Next.js-Seiten, Daten stecken im eingebetteten RSC-JSON)
  LBA Serie A (ITA)   legabasket.it (Startseite -> /game/<id>/<slug>, __NEXT_DATA__ mit Boxscore)
  LKL (LTU)           lkl.lt/rezultatai + lkl.lt/rungtynes/<id> + JSON lkl.lt/api/livestream/boxscore/<id>
  ABA League          aba-liga.com (Startseite: Spielplan-Tracker; /match/<id>/<season>/1/Overview = HTML-Boxscore)
  GBL (GRE)           esake.gr/el/action/EsakeResults?idteam=.. + EsakegameView?idgame=..&mode=3 (HTML-Boxscore)
  Winner League (ISR) basket.co.il/results.asp + game-zone.asp?GameId=.. (HTML, hebräische Namen)
Nicht abgedeckt: Türkei BSL (tbf.org.tr antwortet 403), Frankreich LNB (Daten nur per
clientseitiger API api-prod.lnb.fr, nicht umgesetzt).
"""
import json, re, html, unicodedata, urllib.request
import concurrent.futures as cf
from datetime import datetime, timezone, timedelta

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.8"}
TIMEOUT = 25

# Stand 6.12.2026 (Saison 2026/27): DBB-Spieler bei Klubs in Auslandsligen (ohne NBA/NCAA, ohne Deutschland)
GERMANS = {
    "Isaac Bonga": "Panathinaikos",
    "Daniel Theis": "Maccabi Tel Aviv",
    "Maodo Lo": "Zalgiris Kaunas",
    "Kay Bruhnke": "Rytas Vilnius",
    "David Krämer": "Crvena zvezda",
    "Nick Weiler-Babb": "Crvena zvezda",
    "Dylan Osetkowski": "Valencia Basket",
    "Simonas Lukosius": "Unicaja Malaga",
    "Christian Sengfelder": "San Pablo Burgos",
    "Louis Olinde": "Reyer Venezia",
    "Karim Jallow": "Derthona Tortona",
    "Len Schoormann": "Nanterre 92",
    "Ismet Akpinar": "Bahcesehir Koleji",
    "Tim Schneider": "Türk Telekom",
    "Kevin Yebo": "Esenler Erokspor",
    "Mahir Agva": "Denizli Basket",
}
LEAGUE_OF_CLUB = {
    "Panathinaikos": "GBL",
    "Maccabi Tel Aviv": "Winner League",
    "Zalgiris Kaunas": "LKL",
    "Rytas Vilnius": "LKL",
    "Crvena zvezda": "ABA League",
    "Valencia Basket": "Liga ACB",
    "Unicaja Malaga": "Liga ACB",
    "San Pablo Burgos": "Liga ACB",
    "Reyer Venezia": "LBA Serie A",
    "Derthona Tortona": "LBA Serie A",
    "Nanterre 92": "LNB Elite",         # nicht abgedeckt
    "Bahcesehir Koleji": "BSL",         # nicht abgedeckt (tbf.org.tr 403)
    "Türk Telekom": "BSL",
    "Esenler Erokspor": "BSL",
    "Denizli Basket": "BSL",
}
# Namensformen, die nicht aus dem lateinischen Namen ableitbar sind
ALIASES = {"טייס": "Daniel Theis", "תייס": "Daniel Theis"}


# ---------------- Hilfsfunktionen ----------------
def _get(url, as_json=False):
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            b = r.read().decode("utf-8", "ignore")
        return json.loads(b) if as_json else b
    except Exception as e:
        print("[europa] Fehler bei %s: %s" % (url, e))
        return None


def _norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).replace("ß", "ss").lower()
    return re.sub(r"[^a-z0-9֐-׿]+", " ", s).strip()


_GER = []
for _n in GERMANS:
    _t = _norm(_n).split()
    _GER.append((_n, _t[0], _t[1:]))


def german(name):
    """Gibt den kanonischen Namen zurück, wenn `name` ein deutscher Spieler ist (Formate:
    'First Last', 'Last F.', 'LAST FIRST', 'F. Last')."""
    for a, full in ALIASES.items():
        if a in (name or ""):
            return full
    toks = _norm(name).split()
    if not toks:
        return None
    for full, first, last in _GER:
        if all(t in toks for t in last):
            rest = [t for t in toks if t not in last]
            if not rest or any(t == first or (len(t) == 1 and t == first[0]) for t in rest):
                return full
    return None


def _tz(name, hours):
    if ZoneInfo:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return timezone(timedelta(hours=hours))


TZ_CET = _tz("Europe/Belgrade", 1)
TZ_LT = _tz("Europe/Vilnius", 2)
TZ_GR = _tz("Europe/Athens", 2)
TZ_IL = _tz("Asia/Jerusalem", 2)


def _guess_year(month, day, now):
    """Datum ohne Jahr: das Jahr wählen, das am nächsten an `now` liegt."""
    best = None
    for y in (now.year - 1, now.year, now.year + 1):
        try:
            d = datetime(y, month, day, tzinfo=now.tzinfo)
        except ValueError:
            continue
        if best is None or abs(d - now) < abs(best - now):
            best = d
    return best.year


def _i(v):
    try:
        return int(float(str(v).strip() or 0))
    except Exception:
        return 0


def _mm(v):
    """'25:31' / '00:25:31' / Sekunden -> '25'"""
    v = str(v or "").strip()
    if not v or v.startswith("-"):
        return "0"
    p = v.split(":")
    if len(p) == 3:
        return str(int(p[0]) * 60 + int(p[1]))
    return str(_i(p[0]))


def _ma(v):
    """'4/7' oder '4 - 7' -> (4, 7)"""
    m = re.match(r"\s*(\d+)\s*[/-]\s*(\d+)", str(v))
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def _player(name, team, s):
    g = german(name)
    s["reb"] = s.get("reb", s["oreb"] + s["dreb"])
    dnp = s["min"] in ("0", "") and not any(s[k] for k in ("pts", "reb", "ast", "fga", "fta", "pf"))
    return {"name": g or name, "team": team, "dnp": dnp, "s": s}


def _stats(mn, pts, reb, ast, stl, blk, to, pf, oreb, dreb, fgm, fga, tpm, tpa, ftm, fta):
    return {"min": mn, "pts": pts, "reb": reb, "ast": ast, "stl": stl, "blk": blk, "to": to, "pf": pf,
            "oreb": oreb, "dreb": dreb, "fgm": fgm, "fga": fga, "tpm": tpm, "tpa": tpa, "ftm": ftm, "fta": fta}


def _cells(row):
    return [html.unescape(re.sub(r"<[^>]+>", " ", c)).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]


def _game(key, start, state, ot, home, away, note, link, players):
    return {"key": key, "src": "europa", "comp": "Ausland", "start": start.isoformat(), "state": state, "ot": ot,
            "home": home, "away": away, "note": note, "link": link, "players": players}


def _team(name, short, score):
    return {"name": name, "short": short, "score": int(score or 0), "record": ""}


def _in(start, since, until):
    return start is not None and since <= start <= until


# ---------------- Liga ACB ----------------
ACB_TEAMS = ("valencia-basket", "unicaja", "san-pablo-burgos")


def _acb_rsc(raw):
    chunks = re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', raw)
    try:
        return "".join(json.loads(c) for c in chunks)
    except Exception:
        return raw.replace('\\"', '"')


def acb(since, until):
    listing = _get("https://www.acb.com/es/liga/partidos") or ""
    s = _acb_rsc(listing)
    meta = {m.group(1): m.group(2) for m in re.finditer(
        r'"id":(\d+),"homeTeam":[^{}]*?"startDateTime":"([^"]+)"', s)}
    slugs = dict((i, sl) for sl, i in re.findall(r'live\.acb\.com/partidos/([a-z0-9-]+)-(\d{5,})/', listing))
    cand = []
    for gid, sl in slugs.items():
        if not any(t in sl for t in ACB_TEAMS):
            continue
        st = meta.get(gid)
        if st:
            d = datetime.fromisoformat(st.replace("Z", "+00:00"))
            if _in(d, since, until):
                cand.append((gid, sl))
    # Montag & Co.: Liste zeigt schon die nächste Woche -> Ergebnisseite (Vorrunde) dazunehmen
    starts = [datetime.fromisoformat(v.replace("Z", "+00:00")) for v in meta.values()]
    if not starts or min(starts) > since:
        old = _get("https://www.acb.com/resultados-clasificacion/ver") or ""
        for sl, gid in re.findall(r'live\.acb\.com/partidos/([a-z0-9-]+)-(\d{5,})/resumen', old):
            if gid not in meta and any(t in sl for t in ACB_TEAMS) and (gid, sl) not in cand:
                cand.append((gid, sl))
    out = []
    for gid, sl in cand:
        g = _acb_game(gid, sl, since, until)
        if g:
            out.append(g)
    return out


def _acb_game(gid, slug, since, until):
    url = "https://live.acb.com/partidos/%s-%s/estadisticas" % (slug, gid)
    raw = _get(url)
    if not raw:
        return None
    s = _acb_rsc(raw)
    dec = json.JSONDecoder()
    i = s.find('"initialMatchHeader":')
    if i < 0:
        return None
    h, _ = dec.raw_decode(s, i + len('"initialMatchHeader":'))
    start = datetime.fromisoformat(h["start"].replace("Z", "+00:00"))
    if not _in(start, since, until):
        return None
    hs, as_ = h.get("currentHomeScore") or 0, h.get("currentAwayScore") or 0
    if h.get("status") == "FINALIZED":
        state = "final"
    elif h.get("status") in ("STARTED", "LIVE", "IN_PROGRESS") or hs or as_:
        state = "live"
    else:
        return None
    th, ta = h["teams"]["home"], h["teams"]["away"]
    players = []
    for m in re.finditer(r'"statsByPeriods":', s):
        try:
            arr, _ = dec.raw_decode(s, m.end())
        except Exception:
            continue
        names = re.findall(r'"fullName":"([^"]*)"', s[max(0, m.start() - 4000):m.start()])
        team = names[-1] if names else ""
        q0 = [x for x in arr if x.get("quarter") == 0]
        if not q0:
            continue
        for p in q0[0]["stats"].get("players", []):
            pl = p["player"]
            name = (pl.get("nickname") or "%s %s" % (pl.get("firstName", ""), pl.get("lastName", ""))).strip()
            fgm = p["twoPointersMade"] + p["threePointersMade"]
            fga = p["twoPointersAttempted"] + p["threePointersAttempted"]
            st = _stats(_mm(p.get("playTime")), p["points"], p["totalRebounds"], p["assists"], p["steals"],
                        p["blocks"], p["turnovers"], p["personalFouls"], p["offRebounds"], p["defRebounds"],
                        fgm, fga, p["threePointersMade"], p["threePointersAttempted"],
                        p["freeThrowsMade"], p["freeThrowsAttempted"])
            players.append(_player(name, team, st))
    ot = len(h.get("quarterScores") or []) > 4 or (h.get("currentQuarter") or 0) > 4
    return _game("acb-%s" % gid, start, state, ot,
                 _team(th["fullName"], th.get("abbreviatedName", ""), hs),
                 _team(ta["fullName"], ta.get("abbreviatedName", ""), as_),
                 "Liga ACB", "https://live.acb.com/partidos/%s-%s/resumen" % (slug, gid), players)


# ---------------- LBA Serie A ----------------
LBA_TEAMS = ("reyer-venezia", "derthona")
LBA_TEAM_NAMES = ("Reyer Venezia", "Derthona")


def _lba_page(gid, slug=""):
    raw = _get("https://www.legabasket.it/game/%s/%s" % (gid, slug))
    m = raw and re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', raw, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))["props"]["pageProps"]["game"]
    except Exception:
        return None


def lba(since, until):
    home = _get("https://www.legabasket.it/") or ""
    cand = {}
    for gid, sl in re.findall(r'href="/game/(\d+)/([a-z0-9-]+)"', home):
        if any(t in sl for t in LBA_TEAMS):
            cand[gid] = sl
    out, seen = [], set()
    todo = list(cand.items())
    while todo:
        gid, sl = todo.pop(0)
        if gid in seen:
            continue
        seen.add(gid)
        g = _lba_page(gid, sl)
        if not g:
            continue
        # Vorrunde(n) aus prev_matches nachziehen, falls im Zeitfenster
        for pm in g.get("prev_matches") or []:
            try:
                d = datetime.fromisoformat(pm["match_datetime"].replace("Z", "+00:00"))
            except Exception:
                continue
            if _in(d, since, until) and str(pm.get("match_id")) not in seen:
                todo.append((str(pm["match_id"]), ""))
        r = _lba_game(gid, g, since, until)
        if r and (any(n in r["home"]["name"] or n in r["away"]["name"] for n in LBA_TEAM_NAMES)):
            out.append(r)
    return out


def _lba_game(gid, g, since, until):
    m = g["match"]
    start = datetime.fromisoformat(m["match_datetime"].replace("Z", "+00:00"))
    if not _in(start, since, until):
        return None
    hs, as_ = m.get("home_final_score") or 0, m.get("visitor_final_score") or 0
    if str(m.get("game_status")) == "2":
        state = "final"
    elif hs or as_:
        state = "live"
    else:
        return None
    players = []
    for side, team in (("ht", m["h_team_name"]), ("vt", m["v_team_name"])):
        for r in ((g.get("scores") or {}).get(side) or {}).get("rows") or []:
            name = "%s %s" % (r.get("player_name", ""), (r.get("player_surname") or "").title())
            st = _stats(str(_i(r.get("sec")) // 60), _i(r.get("pun")), _i(r.get("rimbalzi_t")), _i(r.get("ass")),
                        _i(r.get("palle_r")), _i(r.get("stoppate_dat")), _i(r.get("palle_p")), _i(r.get("falli_c")),
                        _i(r.get("rimbalzi_o")), _i(r.get("rimbalzi_d")),
                        _i(r.get("t2_r")) + _i(r.get("t3_r")), _i(r.get("t2_t")) + _i(r.get("t3_t")),
                        _i(r.get("t3_r")), _i(r.get("t3_t")), _i(r.get("tl_r")), _i(r.get("tl_t")))
            players.append(_player(name.strip(), team, st))
    ot = bool(m.get("ot_hs") or m.get("ot_vs")) or len(g.get("quarters") or []) > 4 and _i(m.get("quarter")) > 4
    slug = (m["h_team_name"] + " " + m["v_team_name"]).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", _norm(slug)).strip("-")
    return _game("lba-%s" % gid, start, state, ot, _team(m["h_team_name"], "", hs), _team(m["v_team_name"], "", as_),
                 "LBA Serie A", "https://www.legabasket.it/game/%s/%s" % (gid, slug), players)


# ---------------- LKL ----------------
LKL_TEAMS = ("zalgiris", "rytas")
LT_MONTHS = {"sausio": 1, "vasario": 2, "kovo": 3, "balandzio": 4, "geguzes": 5, "birzelio": 6, "liepos": 7,
             "rugpjucio": 8, "rugsejo": 9, "spalio": 10, "lapkricio": 11, "gruodzio": 12}


def _lkl_scan(page, now):
    """Folge von Datumsüberschriften, Teamlinks und Spiellinks -> {id: (home, away, date|None)}"""
    tokens = []
    for m in re.finditer(r'(?:(\d{4}) m\. )?([A-Za-zĄČĘĖĮŠŲŪŽąčęėįšųūž]+) (\d{1,2}) ?d\.'
                         r'|komandos/([a-z0-9-]+)"|rungtynes/(\d+)"', page):
        if m.group(2):
            mon = LT_MONTHS.get(_norm(m.group(2)))
            if mon:
                y = int(m.group(1)) if m.group(1) else _guess_year(mon, int(m.group(3)), now)
                tokens.append(("d", (y, mon, int(m.group(3)))))
        elif m.group(4):
            tokens.append(("t", m.group(4)))
        else:
            tokens.append(("g", m.group(5)))
    res, day = {}, None
    for i, (k, v) in enumerate(tokens):
        if k == "d":
            day = v
        elif k == "g" and v not in res:
            h = next((x[1] for x in reversed(tokens[:i]) if x[0] == "t"), None)
            a = next((x[1] for x in tokens[i + 1:] if x[0] == "t"), None)
            res[v] = (h, a, day)
    return res


def lkl(since, until):
    now = datetime.now(TZ_LT)
    games = {}
    for url in ("https://lkl.lt/rezultatai", "https://lkl.lt/"):
        games.update({k: v for k, v in _lkl_scan(_get(url) or "", now).items() if k not in games})
    out = []
    for gid, (h, a, day) in games.items():
        if not ({h, a} & set(LKL_TEAMS)):
            continue
        if day:
            d0 = datetime(day[0], day[1], day[2], tzinfo=TZ_LT)
            if d0 + timedelta(days=1) < since or d0 > until:
                continue
        g = _lkl_game(gid, since, until)
        if g:
            out.append(g)
    return out


def _attr(page, name):
    m = re.search(r'%s="([^"]*)"' % re.escape(name), page)
    if not m:
        return None
    v = html.unescape(m.group(1))
    try:
        return json.loads(v)
    except Exception:
        return v


def _lkl_game(gid, since, until):
    page = _get("https://lkl.lt/rungtynes/%s" % gid)
    if not page:
        return None
    status = _attr(page, "game-status") or ""
    if "Neprasid" in status:
        return None
    info = _attr(page, ":game-info") or {}
    m = re.search(r"(\d{4})\s*m\.\s*(\w+)\s+(\d+)\s*d\.,\s*(\d+):(\d+)", info.get("time", "") if isinstance(info, dict) else "")
    if not m:
        return None
    mon = LT_MONTHS.get(_norm(m.group(2)))
    start = datetime(int(m.group(1)), mon, int(m.group(3)), int(m.group(4)), int(m.group(5)), tzinfo=TZ_LT)
    if not _in(start, since, until):
        return None
    teams = _attr(page, ":teams-info") or {}
    roster = _attr(page, ":players") or {}
    full = {p["slug"]: p["name"] for side in ("home", "away") for p in (roster.get(side) or [])}
    box = _get("https://lkl.lt/api/livestream/boxscore/%s" % gid, as_json=True) or {}
    gs = box.get("gameStatistics") or {}
    sc = {str(k): v for k, v in gs.items()}

    def tscore(side):
        t = teams.get(side) or {}
        return (sc.get(str(t.get("id"))) or {}).get("points", 0)

    players = []
    for side in ("home", "away"):
        tname = (teams.get(side) or {}).get("name", "")
        for p in ((box.get("boxscore") or {}).get(side) or {}).get("players") or []:
            val = lambda k: (p.get(k) or {}).get("value", 0)
            fgm, fga = _ma(val("fg"))
            tpm, tpa = _ma(val("fg3"))
            ftm, fta = _ma(val("ft"))
            name = full.get(p.get("slug")) or val("name")
            st = _stats(_mm(val("time")), _i(val("points")), _i(val("total_rebounds")), _i(val("assists")),
                        _i(val("steals")), _i(val("blocks")), _i(val("turnovers")), _i(val("fouls")),
                        _i(val("offensive_rebounds")), _i(val("defensive_rebounds")), fgm, fga, tpm, tpa, ftm, fta)
            players.append(_player(name, tname, st))
    q = next(iter(sc.values()), {}).get("quarter_scores") or {}
    ot = len(q) > 4
    state = "final" if "Pasibaig" in status else "live"
    th, ta = teams.get("home") or {}, teams.get("away") or {}
    return _game("lkl-%s" % gid, start, state, ot, _team(th.get("name", ""), th.get("short_name", ""), tscore("home")),
                 _team(ta.get("name", ""), ta.get("short_name", ""), tscore("away")), "LKL",
                 "https://lkl.lt/rungtynes/%s" % gid, players)


# ---------------- ABA League ----------------
ABA_TEAMS = ("CZV",)


def aba(since, until):
    page = _get("https://www.aba-liga.com/") or ""
    names = {tid: html.unescape(n).strip() for tid, n in
             re.findall(r'aba-liga\.com/team/(\d+)/\d+/1/0/[a-z0-9-]+/">([^<]+)<', page)}
    now = datetime.now(TZ_CET)
    out = []
    for b in page.split('class="tracker-game ')[1:]:
        href = re.search(r'href="https://www\.aba-liga\.com/match(?:-live)?/(\d+)/(\d+)/(\d+)/', b)
        hd = re.search(r'tracker-game-header">\s*<span>\s*([^<]*?)\s*</span>\s*<span class="tracker-game-status">\s*([^<]*?)\s*</span>', b, re.S)
        codes = re.findall(r'club/50x50/(\d+)\.png[^"]*" alt="([A-Z]+)"', b)
        scores = re.findall(r'tracker-team-score[^>]*>\s*(\d*)\s*<', b)
        if not (href and hd and len(codes) == 2) or not set(c for _, c in codes) & set(ABA_TEAMS):
            continue
        when, status = hd.group(1), hd.group(2).upper()
        if "LIVE" in when.upper() or (status and "FINISH" not in status and re.search(r"Q\d|OT|'", status)):
            state, start = "live", None
        elif "FINISH" in status:
            state, start = "final", None
        else:
            continue
        m = re.search(r"(\d{1,2})\.(\d{1,2})\.\s*(\d{1,2}):(\d{2})", when)
        if m:
            day, mon = int(m.group(1)), int(m.group(2))
            y = _guess_year(mon, day, now)
            start = datetime(y, mon, day, int(m.group(3)), int(m.group(4)), tzinfo=TZ_CET)
        elif state == "live":
            start = until - timedelta(minutes=1)  # Tracker zeigt bei Live-Spielen keine Zeit
        if not _in(start, since, until):
            continue
        gid, season, comp = href.groups()
        link = "https://www.aba-liga.com/match/%s/%s/%s/Overview" % (gid, season, comp)
        (hid, hcode), (aid, acode) = codes
        hn, an = names.get(hid, hcode), names.get(aid, acode)
        players, ot = _aba_box(link, hn, an)
        out.append(_game("aba-%s-%s" % (season, gid), start, state, ot,
                         _team(hn, hcode, scores[0] if scores else 0),
                         _team(an, acode, scores[1] if len(scores) > 1 else 0), "ABA League", link, players))
    return out


def _aba_box(url, hn, an):
    page = _get(url) or ""
    tables = re.findall(r'<table[^>]*(?:match_boxscore_team_table|id="live-fullstats_(?:home|t)")[^>]*>(.*?)</table>', page, re.S)
    players = []
    for tbl, team in zip(tables[:2], (hn, an)):
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, re.S):
            pm = re.search(r"/player/\d+/\d+/\d+/([a-z0-9-]+)/'?>([^<]*)<", row)
            c = _cells(row)
            if not pm or len(c) < 23:
                continue
            slugname = " ".join(w.capitalize() for w in pm.group(1).split("-"))
            short = pm.group(2)
            name = german(short) or german(slugname) or slugname
            f2m, f2a, f3m, f3a = _i(c[5]), _i(c[6]), _i(c[8]), _i(c[9])
            st = _stats(_mm(c[2]), _i(c[3]), _i(c[16]), _i(c[17]), _i(c[18]), _i(c[20]), _i(c[19]), _i(c[22]),
                        _i(c[15]), _i(c[14]), f2m + f3m, f2a + f3a, f3m, f3a, _i(c[11]), _i(c[12]))
            players.append(_player(name, team, st))
    ot = bool(re.search(r">\s*OT\s*1?\s*<", page))
    return players, ot


# ---------------- GBL (Griechenland) ----------------
GBL_TEAMS = {"00000001": "Panathinaikos"}
GR_MONTHS = {"ιαν": 1, "φεβ": 2, "μαρ": 3, "απρ": 4, "μαι": 5, "μαΐ": 5, "ιουν": 6, "ιουλ": 7, "αυγ": 8,
             "σεπ": 9, "οκτ": 10, "νοε": 11, "δεκ": 12}


def _gr_date(txt, now):
    m = re.search(r"(\d{1,2})\s+([^\s\d-]+)\s*-\s*(\d{1,2}):(\d{2})", txt)
    if not m:
        return None
    w = m.group(2).lower()
    mon = next((v for k, v in sorted(GR_MONTHS.items(), key=lambda x: -len(x[0])) if w.startswith(k)), None)
    if not mon:
        return None
    day = int(m.group(1))
    return datetime(_guess_year(mon, day, now), mon, day, int(m.group(3)), int(m.group(4)), tzinfo=TZ_GR)


GR_TEAMS = [("ΠΑΝΑΘΗΝΑ", "Panathinaikos"), ("ΟΛΥΜΠΙΑΚ", "Olympiacos"), ("ΑΕΚ", "AEK Athen"), ("ΠΑΟΚ", "PAOK"),
            ("ΑΡΗΣ", "Aris"), ("ΠΕΡΙΣΤΕΡΙ", "Peristeri"), ("ΠΡΟΜΗΘΕΑΣ", "Promitheas Patras"),
            ("ΚΟΛΟΣΣΟΣ", "Kolossos Rhodos"), ("ΜΑΡΟΥΣΙ", "Maroussi"), ("ΜΥΚΟΝΟΣ", "Mykonos"),
            ("ΗΡΑΚΛΗΣ", "Iraklis"), ("ΚΑΡΔΙΤΣΑ", "Karditsa"), ("ΔΟΞΑ", "Doxa Lefkadas"), ("VIKOS", "Vikos Falcons")]


def _gr_name(txt):
    t = re.sub(r"<br\s*/?>", " ", txt, flags=re.I)
    t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t))).strip()
    up = t.upper()
    return next((lat for gr, lat in GR_TEAMS if up.startswith(gr)), t)


def gbl(since, until):
    now = datetime.now(TZ_GR)
    out = []
    for tid in GBL_TEAMS:
        base = "https://www.esake.gr/el/action/EsakeResults?idteam=%s" % tid
        page = _get(base) or ""
        blocks = page.split('<div class="esake-program-game">')[1:]
        ser = re.search(r"\$j\('#series'\)\.val\('(\d+)'\);\s*\$j\('#series'\)\.selectric", page)
        starts = [_gr_date(b, now) for b in blocks]
        if ser and (not starts or not starts[0] or starts[0] > since):
            prev = "%02d" % (int(ser.group(1)) - 1)
            if int(prev) > 0:
                p2 = _get(base + "&series=" + prev) or ""
                blocks += p2.split('<div class="esake-program-game">')[1:]
        seen = set()
        for b in blocks:
            gm = re.search(r"idgame=(\w+)", b)
            sc = re.search(r"<span>(\d+)&nbsp;-&nbsp;(\d+)</span>", b)
            start = _gr_date(b, now)
            if not gm or gm.group(1) in seen or not sc or not _in(start, since, until):
                continue
            seen.add(gm.group(1))
            tn = re.findall(r'col-ms-4 text-(?:right|left)">(.*?)</div>', b, re.S)
            hn = _gr_name(re.sub(r"<img[^>]*>", "", tn[0])) if tn else ""
            an = _gr_name(re.sub(r"<img[^>]*>", "", tn[1])) if len(tn) > 1 else ""
            state = "final" if now - start > timedelta(hours=2, minutes=30) else "live"
            link = "https://www.esake.gr/el/action/EsakegameView?idgame=%s&mode=3" % gm.group(1)
            players, ot = _gbl_box(link, hn, an)
            ot = ot or len(re.findall(r"<td>Q\d</td>|<td>OT\d?</td>", b)) > 4
            out.append(_game("gbl-%s" % gm.group(1), start, state, ot, _team(hn, "", sc.group(1)),
                             _team(an, "", sc.group(2)), "GBL", link, players))
    return out


def _gbl_box(url, hn, an):
    page = _get(url) or ""
    tables = re.findall(r'<table class="table table-esake table-center table-sorter">(.*?)</table>', page, re.S)
    players = []
    for tbl, team in zip(tables[:2], (hn, an)):
        for row in re.findall(r"<tr>(.*?)</tr>", tbl, re.S):
            nm = re.search(r"<SPAN>([^<]*)</SPAN>\s*([^<]*)</a>", row, re.I)
            if not nm:
                continue
            c = _cells(row)
            if len(c) < 17:
                continue
            last, first = nm.group(1).strip().title(), nm.group(2).strip().title()
            f2m, f2a = _ma(c[2])
            f3m, f3a = _ma(c[3])
            ftm, fta = _ma(c[4])
            st = _stats(_mm(c[15]), _i(c[1]), _i(c[5]), _i(c[8]), _i(c[13]), _i(c[9]), _i(c[14]), _i(c[12]),
                        _i(c[7]), _i(c[6]), f2m + f3m, f2a + f3a, f3m, f3a, ftm, fta)
            players.append(_player(("%s %s" % (first, last)).strip(), team, st))
    ot = bool(re.search(r"<td>OT\d?</td>", page))
    return players, ot


# ---------------- Winner League (Israel) ----------------
IL_TEAMS = {"2111": "Maccabi Tel Aviv", "2112": "Hapoel Tel Aviv", "2113": "Maccabi Ramat Gan",
            "2114": "Hapoel Jerusalem", "2115": "Hapoel Holon", "2116": "Ironi Kiryat Ata", "2117": "Hapoel Emek",
            "2118": "Ironi Ness Ziona", "2119": "Hapoel Beer Sheva/Dimona", "2120": "Bnei Herzliya",
            "2121": "Hapoel Galil Elyon", "2122": "Maccabi Rishon LeZion", "2123": "Maccabi Ashdod",
            "2124": "Hapoel Eilat"}
IL_TARGET = ("2111",)


def winner(since, until):
    page = _get("https://basket.co.il/results.asp") or ""
    now = datetime.now(TZ_IL)
    out = []
    for r in page.split('<tr class="row ')[1:]:
        tids = re.findall(r'team\.asp\?TeamId=(\d+)', r)
        if not set(tids) & set(IL_TARGET):
            continue
        d = re.search(r'da_ltr_center">(\d{1,2})/(\d{1,2})/(\d{4})', r)
        t = re.search(r'deskOnly">(\d{1,2}):(\d{2})', r)
        g = re.search(r'game-zone\.asp\?GameId=(\d+)">\s*(\d+)-(\d+)\s*</a>', r)
        if not (d and t and g):
            continue
        start = datetime(int(d.group(3)), int(d.group(2)), int(d.group(1)), int(t.group(1)), int(t.group(2)), tzinfo=TZ_IL)
        if not _in(start, since, until):
            continue
        uniq = list(dict.fromkeys(tids))
        hid, aid = uniq[0], uniq[1] if len(uniq) > 1 else ""
        gid = g.group(1)
        link = "https://basket.co.il/game-zone.asp?GameId=%s" % gid
        players, scores = _il_box(link, page)
        hn, an = IL_TEAMS.get(hid, hid), IL_TEAMS.get(aid, aid)
        for p in players:
            p["team"] = IL_TEAMS.get(p["team"], p["team"])
        state = "final" if now - start > timedelta(hours=2, minutes=30) else "live"
        out.append(_game("isr-%s" % gid, start, state, False, _team(hn, "", scores.get(hid, 0)),
                         _team(an, "", scores.get(aid, 0)), "Winner League", link, players))
    return out


def _il_box(url, results_page):
    page = _get(url) or ""
    hebrew = {html.unescape(n).replace("\xa0", " "): tid for tid, n in re.findall(
        r'team\.asp\?TeamId=(\d+)">\s*<div class="game_item"><img [^>]*alt="([^"]*)"', results_page)}
    players, scores = [], {}
    for m in re.finditer(r'<table class="stats_tbl">(.*?)</table>', page, re.S):
        tbl = m.group(1)
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, re.S)
        if not rows:
            continue
        head = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", rows[0]))).replace("\xa0", " ")
        tid = next((v for k, v in hebrew.items() if k and k in head), None)
        if not tid or "שם שחקן" not in tbl:
            continue
        for row in rows:
            c = _cells(row)
            if len(c) < 23:
                continue
            if c[1].startswith('סה"כ') or c[1].startswith("סה״כ"):
                scores[tid] = _i(c[4])
                continue
            if not re.match(r"^\d+$", c[0]):
                continue
            f2m, f2a = _ma(c[5])
            f3m, f3a = _ma(c[7])
            ftm, fta = _ma(c[9])
            st = _stats(_mm(c[3]), _i(c[4]), _i(c[13]), _i(c[17]), _i(c[16]), _i(c[19]), _i(c[18]), _i(c[14]),
                        _i(c[12]), _i(c[11]), f2m + f3m, f2a + f3a, f3m, f3a, ftm, fta)
            players.append(_player(c[1], tid, st))
    return players, scores


# ---------------- Einstieg ----------------
LEAGUES = [("Liga ACB", acb), ("LBA Serie A", lba), ("LKL", lkl), ("ABA League", aba), ("GBL", gbl),
           ("Winner League", winner)]


def fetch(since, until):
    """Liste von Spiel-Dicts für nationale Ligaspiele (begonnen zwischen since und until, live oder beendet)
    von Klubs mit deutschem Spieler."""
    out = []
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(fn, since, until): name for name, fn in LEAGUES}
        for f in cf.as_completed(futs):
            try:
                out.extend(f.result() or [])
            except Exception as e:
                print("[europa] %s fehlgeschlagen: %s" % (futs[f], e))
    seen, res = set(), []
    for g in sorted(out, key=lambda g: g["start"]):
        if g["key"] not in seen:
            seen.add(g["key"])
            res.append(g)
    return res


if __name__ == "__main__":
    import sys, time
    now = datetime.now(timezone.utc)
    days = float(sys.argv[1]) if len(sys.argv) > 1 else 3
    t0 = time.time()
    games = fetch(now - timedelta(days=days), now)
    for g in games:
        print("%s  %-13s %-6s %s %d - %d %s%s  [%d Spieler]  %s" % (
            g["start"][:16], g["note"], g["state"], g["home"]["name"], g["home"]["score"], g["away"]["score"],
            g["away"]["name"], " (OT)" if g["ot"] else "", len(g["players"]), g["link"]))
        for p in g["players"]:
            if p["name"] in GERMANS:
                s = p["s"]
                print("    %-22s %-28s %s Min, %d Pkt, %d Reb, %d Ast, %d/%d FG, %d/%d 3P, %d/%d FT, %d Stl, %d Blk, %d TO%s" % (
                    p["name"], p["team"], s["min"], s["pts"], s["reb"], s["ast"], s["fgm"], s["fga"], s["tpm"], s["tpa"],
                    s["ftm"], s["fta"], s["stl"], s["blk"], s["to"], "  (DNP)" if p["dnp"] else ""))
    print("%d Spiele, %.1f s" % (len(games), time.time() - t0))
