"""Results + box scores for ProA, ProB (Nord/Sued) and the women's 1. DBBL.

Sources (all official, stdlib only):
  ProA/ProB  schedule   https://api.2basketballbundesliga.de/cal/{proa,prob}   (iCal, game ids + UTC start)
             box score  live ticker https://live.2basketballbundesliga.de: /init/<id> (teams, player names)
                        + socket.io (EIO=4, HTTP long-polling) event "history" -> score, periods, player stats
  DBBL       https://toyota-dbbl.de/wp/wp-admin/admin-ajax.php (the site's own AJAX):
             fetch_gameday_games (list per matchday), fetch_game_stats (score/status),
             fetch_detail_game_stats (player box score)
"""
import html
import json
import re
import urllib.parse
import urllib.request
import http.cookiejar
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    BERLIN = ZoneInfo("Europe/Berlin")
except Exception:  # no tzdata
    BERLIN = timezone(timedelta(hours=1))

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/124 Safari/537.36"
TIMEOUT = 25
SRC = "zweite_liga"

CAL = "https://api.2basketballbundesliga.de/cal/{}"
LIVE = "https://live.2basketballbundesliga.de"
DBBL = "https://toyota-dbbl.de"
DBBL_AJAX = DBBL + "/wp/wp-admin/admin-ajax.php"
DBBL_PAGE = DBBL + "/1-bundesliga/spielplaene/hauptrunde/"
DBBL_LEAGUE = "1. DBBL"


def _get(url, data=None, opener=None, ctype=None):
    headers = {"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9"}
    if ctype:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(url, data=data, headers=headers)
    with (opener or urllib.request.build_opener()).open(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "replace")


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as e:  # one failing request must not kill the run
        print(f"[{SRC}] {fn.__name__}{a[:1]}: {e}")
        return None


def _iso(dt):
    return dt.astimezone(BERLIN).isoformat()


def _stat(sec, pts, reb, ast, stl, blk, to, pf, oreb, dreb, fgm, fga, tpm, tpa, ftm, fta):
    return {"min": str(round((sec or 0) / 60)), "pts": pts, "reb": reb, "ast": ast, "stl": stl,
            "blk": blk, "to": to, "pf": pf, "oreb": oreb, "dreb": dreb, "fgm": fgm, "fga": fga,
            "tpm": tpm, "tpa": tpa, "ftm": ftm, "fta": fta}


# ---------------------------------------------------------------- ProA / ProB

def _calendar(comp):
    txt = _get(CAL.format(comp.lower())).replace("\r\n", "\n").replace("\n ", "")
    out = []
    for ev in txt.split("BEGIN:VEVENT")[1:]:
        uid = re.search(r"UID:liga2-(\d+)@", ev)
        st = re.search(r"DTSTART:(\d{8}T\d{6})Z", ev)
        summ = re.search(r"SUMMARY:\S+ Spiel (.*?) vs (.*)", ev)
        if not (uid and st):
            continue
        start = datetime.strptime(st.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        home, away = (summ.group(1).strip(), summ.group(2).strip()) if summ else ("", "")
        out.append({"id": uid.group(1), "comp": comp, "start": start, "home": home, "away": away})
    return out


def _socket_history(gid):
    """Replay the live ticker's socket.io history via HTTP long-polling; returns list of event arrays."""
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    base = f"{LIVE}/socket.io/?EIO=4&transport=polling&game={gid}"
    hs = _get(base, opener=op)
    sid = json.loads(hs[hs.index("{"):])["sid"]
    url = base + "&sid=" + sid
    ct = "text/plain;charset=UTF-8"
    _get(url, b"40", op, ct)          # connect namespace
    _get(url, opener=op)              # namespace ack
    _get(url, ("42" + json.dumps(["history", str(gid)])).encode(), op, ct)
    events, ends = [], 0
    for _ in range(6):
        got = _get(url, opener=op)
        for pkt in got.split("\x1e"):
            if pkt == "2":            # ping -> pong
                _get(url, b"3", op, ct)
                continue
            if not pkt.startswith("42"):
                continue
            try:
                name, data = json.loads(pkt[2:])
            except Exception:
                continue
            if name != str(gid) or not isinstance(data, list) or not data:
                continue
            if data[0] == 20:
                ends += 1
            else:
                events.append(data)
        if ends >= 5:                 # five history blocks delivered
            break
    try:
        _get(url, b"1", op, ct)       # close
    except Exception:
        pass
    return events


def _liga2_game(g):
    gid = g["id"]
    init = _safe(lambda i: json.loads(_get(f"{LIVE}/init/{i}")), gid) or {}
    events = _safe(_socket_history, gid) or _safe(_socket_history, gid) or []  # one retry (resets happen)
    ta, tb = init.get("teamA") or {}, init.get("teamB") or {}
    home = {"name": ta.get("caption") or g["home"], "short": ta.get("letter") or "", "score": 0, "record": ""}
    away = {"name": tb.get("caption") or g["away"], "short": tb.get("letter") or "", "score": 0, "record": ""}

    score, max_q, ended, stats = None, 0, False, {}
    for d in events:
        t = d[0]
        if t == 0 and len(d) >= 6:                       # [0, id, quarter, time, ptsA, ptsB]
            score = (d[4], d[5])
            max_q = max(max_q, d[2])
        elif t == 3 and len(d) >= 5:                     # [3, id, quarter, time, action, ptsA, ptsB]
            max_q = max(max_q, d[2])
            if d[4] == 2:                                # action 2 = end of game
                ended = True
        elif t == 4 and len(d) >= 28:                    # player stats row (latest wins)
            stats[d[1]] = d
        elif t == 8 and len(d) >= 2:                     # delete player row
            stats.pop(d[1], None)

    if score is None:
        return None                                      # not started
    if not ended and score == (0, 0) and not stats:
        return None
    home["score"], away["score"] = int(score[0]), int(score[1])

    names = init.get("player") or {}
    players = []
    for d in sorted(stats.values(), key=lambda x: (x[2], -x[6])):
        p = names.get(str(d[3])) or {}
        team = home["name"] if d[2] == 1 else away["name"]
        sec = d[24] or 0
        # [4,id,team,player,playcode,nr,pts,ftm,fta,ftr,2pm,2pa,2pr,3pm,3pa,3pr,pf,reb,ast,blk,stl,to,i1,i2,sec,time,dreb,oreb]
        s = _stat(sec, d[6], d[17], d[18], d[20], d[19], d[21], d[16], d[27], d[26],
                  d[10] + d[13], d[11] + d[14], d[13], d[14], d[7], d[8])
        played = sec > 0 or any(s[k] for k in ("pts", "reb", "ast", "pf", "fga", "fta", "to", "stl", "blk"))
        players.append({"name": " ".join((p.get("name") or f"#{d[5]}").split()), "team": team, "dnp": not played, "s": s})

    return {"key": f"{SRC}-{gid}", "src": SRC, "comp": g["comp"], "start": _iso(g["start"]),
            "state": "final" if ended else "live", "ot": max_q > 4,
            "home": home, "away": away, "note": "", "link": f"{LIVE}/g/{gid}?s=boxscore",
            "players": players}


def _fetch_liga2(since, until, pool):
    comps = ["ProA", "ProB"]
    cals = list(pool.map(lambda c: _safe(_calendar, c) or [], comps))
    todo = [g for cal in cals for g in cal if since <= g["start"] <= until]
    return [x for x in pool.map(lambda g: _safe(_liga2_game, g), todo) if x]


# ---------------------------------------------------------------- DBBL

def _dbbl_ajax(**params):
    body = urllib.parse.urlencode(params).encode()
    d = json.loads(_get(DBBL_AJAX, body, ctype="application/x-www-form-urlencoded; charset=UTF-8"))
    return d.get("data") if d.get("success") else None


def _dbbl_matchday_games(season, md):
    blocks = _dbbl_ajax(action="fetch_gameday_games", season=season, league=DBBL_LEAGUE,
                        competition="DBBL", matchDay=md, pageSize=20, page=1) or []
    out = []
    for blk in blocks:
        date = re.search(r"(\d\d)\.(\d\d)\.(\d{4})", blk)
        for m in re.finditer(r'href="/spiel/(\d+)/?">\s*<div[^>]*>\s*<strong>(\d\d):(\d\d)', blk):
            if date:
                dd, mm, yy = map(int, date.groups())
                local = datetime(yy, mm, dd, int(m.group(2)), int(m.group(3)), tzinfo=BERLIN)
                out.append((m.group(1), local))
    return out


def _dbbl_game(gid, season):
    st = (_dbbl_ajax(action="fetch_game_stats", season=season, league=DBBL_LEAGUE, post_slug=gid) or {}).get("stats")
    if not st:
        return None
    r = st.get("result") or {}
    hs, gs = r.get("homeTeamFinalScore"), r.get("guestTeamFinalScore")
    status = (st.get("status") or "").upper()
    prog = (st.get("gameProgress") or "").upper()
    final = status in ("OFFICIAL", "ENDED", "FINISHED", "FINAL", "CLOSED") or prog == "E"
    if not isinstance(hs, int) or not isinstance(gs, int):
        return None
    if not final and hs == 0 and gs == 0:
        return None                                       # not started
    ot = str(r.get("latestPeriod") or "").upper().startswith("OT") or any(
        (r.get(f"{s}TeamOT{i}Score") or 0) for s in ("home", "guest") for i in range(1, 10))
    ht, gt = st.get("homeTeam") or {}, st.get("guestTeam") or {}
    home = {"name": (ht.get("name") or "").strip(), "short": ht.get("tlc") or "", "score": hs, "record": ""}
    away = {"name": (gt.get("name") or "").strip(), "short": gt.get("tlc") or "", "score": gs, "record": ""}

    players = []
    det = _safe(lambda: (_dbbl_ajax(action="fetch_detail_game_stats", season=season,
                                    league=DBBL_LEAGUE, post_slug=gid) or {}).get("stats"))
    for side, team in (("homeTeam", home), ("guestTeam", away)):
        for p in ((det or {}).get(side) or {}).get("playerStats") or []:
            sp = p.get("seasonPlayer") or {}
            sec = int(p.get("secondsPlayed") or 0)
            g = lambda k: int(p.get(k) or 0)
            players.append({
                "name": f"{sp.get('firstName', '')} {sp.get('lastName', '')}".strip(),
                "team": team["name"], "dnp": sec == 0,
                "s": _stat(sec, g("points"), g("totalRebounds"), g("assists"), g("steals"), g("blocks"),
                           g("turnovers"), g("foulsCommitted"), g("offensiveRebounds"), g("defensiveRebounds"),
                           g("fieldGoalsMade"), g("fieldGoalsAttempted"), g("threePointShotsMade"),
                           g("threePointShotsAttempted"), g("freeThrowsMade"), g("freeThrowsAttempted"))})

    start = datetime.fromisoformat(st["scheduledTime"].replace("Z", "+00:00"))
    return {"key": f"{SRC}-dbbl{gid}", "src": SRC, "comp": "DBBL", "start": _iso(start),
            "state": "final" if final else "live", "ot": bool(ot),
            "home": home, "away": away, "note": "", "link": f"{DBBL}/spiel/{gid}/",
            "players": players, "_start": start}


def _fetch_dbbl(since, until, pool):
    page = _get(DBBL_PAGE)
    season = (re.search(r'selectedSeason:\s*"(\d{4})"', page) or re.search(r'value="(\d{4})"', page)).group(1)
    cur = int(re.search(r"selectedMatchDay:\s*(\d+)", page).group(1))
    mds = [md for md in (cur - 2, cur - 1, cur) if md >= 1]
    lists = pool.map(lambda md: _safe(_dbbl_matchday_games, season, md) or [], mds)
    slack = timedelta(hours=3)
    ids = sorted({gid for lst in lists for gid, t in lst if since - slack <= t <= until + slack})
    games = [x for x in pool.map(lambda i: _safe(_dbbl_game, i, season), ids) if x]
    out = []
    for g in games:
        if since <= g.pop("_start") <= until:
            out.append(g)
    return out


# ---------------------------------------------------------------- entry point

def fetch(since, until):
    """list of game dicts for ProA, ProB and DBBL games that started between since and until and are live or finished"""
    with ThreadPoolExecutor(max_workers=4) as pool:
        liga2 = _safe(_fetch_liga2, since, until, pool) or []
        dbbl = _safe(_fetch_dbbl, since, until, pool) or []
    games = liga2 + dbbl
    games.sort(key=lambda g: (g["start"], g["comp"]))
    return games


if __name__ == "__main__":
    import sys
    now = datetime.now(timezone.utc)
    days = float(sys.argv[1]) if len(sys.argv) > 1 else 3
    for g in fetch(now - timedelta(days=days), now):
        top = max(g["players"], key=lambda p: p["s"]["pts"], default=None)
        print(f'{g["comp"]:5} {g["start"][:16]} {g["state"]:5}{" OT" if g["ot"] else "   "} '
              f'{g["home"]["name"]} ({g["home"]["short"]}) {g["home"]["score"]}:{g["away"]["score"]} '
              f'{g["away"]["name"]} ({g["away"]["short"]})  players={len(g["players"])}'
              + (f'  top: {top["name"]} {top["s"]["pts"]}' if top else ""))
