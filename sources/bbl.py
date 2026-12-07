"""easyCredit BBL + BBL-Pokal results from the league's own public web pages.

Sources (all plain, server-rendered HTML, no auth):
  * https://www.easycredit-bbl.de/            -> Next.js __NEXT_DATA__, "game center"
    widget with recent/current/upcoming BBL games (roughly the last ~2 matchdays).
  * https://netto-bbl-pokal.de/spielplan      -> Next.js (app router) flight data,
    full BBL-Pokal season schedule incl. results.
  * https://www.easycredit-bbl.de/spiele/<id> -> __NEXT_DATA__ with initialGameData
    (status, scores, OT) and initialGameStats (team + player box score).
    Works for BBL and Pokal game ids.

The JSON API (api.basketball-bundesliga.de) needs a client key header and is NOT used.
"""
import json
import upcoming
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/124 Safari/537.36"
TIMEOUT = 25
BBL_HOME = "https://www.easycredit-bbl.de/"
BBL_TABELLE = "https://www.easycredit-bbl.de/saison/tabelle"
BBL_GAME = "https://www.easycredit-bbl.de/spiele/{}"
POKAL_PLAN = "https://netto-bbl-pokal.de/spielplan"
POKAL_GAME = "https://netto-bbl-pokal.de/spiele/{}"

POKAL_ROUNDS = {
    "CUP_FIRST_ROUND": "Pokal-1. Runde",
    "CUP_ROUND_OF_16": "Pokal-Achtelfinale",
    "CUP_QUARTER_FINALS": "Pokal-Viertelfinale",
    "CUP_SEMI_FINALS": "Pokal-Halbfinale",
    "CUP_FINAL": "Pokal-Finale",
    "CUP_THIRD_PLACE": "Pokal-Spiel um Platz 3",
}
FINAL_STATES = {"OFFICIAL", "FINAL", "FINISHED", "POST", "ENDED", "COMPLETED"}
SKIP_STATES = {"PRE", "SCHEDULED", "CANCELLED", "CANCELED", "POSTPONED"}


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read().decode("utf-8", "replace")


def _next_data(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else {}


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _walk_games(o, out):
    if isinstance(o, dict):
        if "scheduledTime" in o and "homeTeam" in o and "id" in o:
            out[str(o["id"])] = o
            return
        for v in o.values():
            _walk_games(v, out)
    elif isinstance(o, list):
        for v in o:
            _walk_games(v, out)


def _bbl_candidates():
    """{id: (comp, note, scheduledTime)} from the homepage game center."""
    out = {}
    games = {}
    _walk_games(_next_data(_get(BBL_HOME)).get("props", {}), games)
    for gid, g in games.items():
        comp = "BBL-Pokal" if g.get("competition") == "BBL_CUP" else "BBL"
        if g.get("competition") not in ("BBL", "BBL_CUP"):
            continue
        out[gid] = (comp, "", g["scheduledTime"])
        try:
            upcoming.add("bbl-%s" % gid, comp, _dt(g["scheduledTime"]), (g.get("homeTeam") or {}).get("name", ""),
                         (g.get("guestTeam") or {}).get("name", ""), "", BBL_GAME.format(gid))
        except Exception:
            pass
    return out


def _pokal_candidates():
    html = _get(POKAL_PLAN)
    parts = [json.loads(p) for p in re.findall(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', html, re.S)]
    flight = "".join(parts)
    i = flight.find('"initialGroups":')
    if i < 0:
        return {}
    groups, _ = json.JSONDecoder().raw_decode(flight, i + len('"initialGroups":'))
    out = {}
    for gr in groups:
        for g in gr.get("games", []):
            note = POKAL_ROUNDS.get(g.get("round"), g.get("roundName") or "")
            out[str(g["id"])] = ("BBL-Pokal", note, g["scheduledTime"])
            try:  # kommende Pokalspiele auch für Vorschau und Themenplan
                if not g.get("completed") and _dt(g["scheduledTime"]) > datetime.now(_dt(g["scheduledTime"]).tzinfo):
                    upcoming.add("bbl-%s" % g["id"], "BBL-Pokal", _dt(g["scheduledTime"]), (g.get("homeTeam") or {}).get("name", ""),
                                 (g.get("guestTeam") or {}).get("name", ""), note, POKAL_GAME.format(g["id"]))
            except Exception:
                pass
    return out


def standings():
    """Offizielle BBL-Tabelle (Hauptrunde) mit Serie und Logo."""
    pp = _next_data(_get(BBL_TABELLE)).get("props", {}).get("pageProps", {})
    for w in (pp.get("preloadedWidgetData") or {}).values():
        if isinstance(w, dict) and w.get("standings"):
            out = []
            for r in w["standings"]:
                t = r.get("seasonTeam") or {}
                nm = t.get("name", "")
                if nm.isupper():  # „ROSTOCK SEAWOLVES“ -> „Rostock Seawolves“, Kürzel wie MBC bleiben
                    nm = " ".join(w.capitalize() if len(w) > 3 and w.isalpha() else w for w in nm.split())
                out.append({"platz": int(r.get("rank") or 0), "name": nm, "kurz": t.get("nameShort", ""), "logo": t.get("logoUrl", ""),
                            "sp": int(r.get("totalGames") or 0), "s": int(r.get("totalVictories") or 0), "n": int(r.get("totalLosses") or 0),
                            "diff": int(r.get("totalGoalsMade") or 0) - int(r.get("totalGoalsAgainst") or 0),
                            "serie": (r.get("streak") or "") + str(r.get("streakCount") or "")})
            return sorted(out, key=lambda r: r["platz"])
    return []


def _team(t, score):
    return {"name": t.get("name", ""), "short": t.get("tlc") or t.get("TLC") or "", "score": int(score or 0), "record": ""}


def _player(p, team_name):
    sp = p.get("seasonPlayer") or {}
    secs = int(float(p.get("secondsPlayed") or 0))
    i = lambda k: int(p.get(k) or 0)
    return {
        "name": f"{sp.get('firstName', '')} {sp.get('lastName', '')}".strip(),
        "team": team_name,
        "dnp": secs == 0,
        "s": {
            "min": str(round(secs / 60)),
            "pts": i("points"), "reb": i("totalRebounds"), "ast": i("assists"), "stl": i("steals"),
            "blk": i("blocks"), "to": i("turnovers"), "pf": i("foulsCommitted"),
            "oreb": i("offensiveRebounds"), "dreb": i("defensiveRebounds"),
            "fgm": i("fieldGoalsMade"), "fga": i("fieldGoalsAttempted"),
            "tpm": i("threePointShotsMade"), "tpa": i("threePointShotsAttempted"),
            "ftm": i("freeThrowsMade"), "fta": i("freeThrowsAttempted"),
        },
    }


def _game(gid, comp, note):
    pp = _next_data(_get(BBL_GAME.format(gid))).get("props", {}).get("pageProps", {})
    g = pp.get("initialGameData") or {}
    if not g:
        return None
    status = (g.get("status") or "").upper()
    if status in SKIP_STATES:
        return None
    state = "final" if status in FINAL_STATES else "live"
    res = g.get("result") or {}
    lp = str(res.get("latestPeriod") or "")
    ot = lp.upper().startswith("OT") or (lp.isdigit() and int(lp) > 4) or any(
        (res.get(f"{s}TeamOT{n}Score") or 0) > 0 for s in ("home", "guest") for n in range(1, 10))
    if g.get("competition") == "BBL_CUP":
        comp = "BBL-Pokal"
    home = _team(g.get("homeTeam") or {}, res.get("homeTeamFinalScore"))
    away = _team(g.get("guestTeam") or {}, res.get("guestTeamFinalScore"))
    players = []
    st = pp.get("initialGameStats") or {}
    for side, t in (("homeTeam", home), ("guestTeam", away)):
        for p in (st.get(side) or {}).get("playerStats") or []:
            players.append(_player(p, t["name"]))
    return {
        "key": f"bbl-{gid}", "src": "bbl", "comp": comp,
        "start": _dt(g["scheduledTime"]).isoformat(),
        "state": state, "ot": bool(ot), "home": home, "away": away, "note": note,
        "link": (POKAL_GAME if comp == "BBL-Pokal" else BBL_GAME).format(gid),
        "players": players,
    }


def fetch(since, until):
    """returns list of game dicts for BBL and BBL-Pokal games that started between since and until and are live or finished"""
    cands = {}
    for src in (_bbl_candidates, _pokal_candidates):
        try:
            for gid, v in src().items():
                if gid not in cands or v[1]:  # prefer entry carrying a round note
                    cands[gid] = v
        except Exception as e:
            print(f"[bbl] {src.__name__} failed: {e}")
    todo = [(gid, comp, note) for gid, (comp, note, ts) in cands.items() if since <= _dt(ts) <= until]

    def one(a):
        try:
            return _game(*a)
        except Exception as e:
            print(f"[bbl] game {a[0]} failed: {e}")
            return None

    with ThreadPoolExecutor(max_workers=4) as ex:
        games = [g for g in ex.map(one, todo) if g]
    return sorted(games, key=lambda g: g["start"])


if __name__ == "__main__":
    from datetime import timedelta, timezone
    now = datetime.now(timezone.utc)
    for g in fetch(now - timedelta(days=3), now):
        h, a = g["home"], g["away"]
        print(f"{g['start']} [{g['comp']}{' ' + g['note'] if g['note'] else ''}] {h['name']} {h['score']}:{a['score']} {a['name']}"
              f" ({g['state']}{', OT' if g['ot'] else ''}) {g['link']}  players={len(g['players'])}")
        for p in sorted(g["players"], key=lambda p: -p["s"]["pts"])[:3]:
            s = p["s"]
            print(f"    {p['name']} ({p['team']}): {s['pts']} Pkt, {s['reb']} Reb, {s['ast']} Ast, {s['min']} Min, FG {s['fgm']}/{s['fga']}")
