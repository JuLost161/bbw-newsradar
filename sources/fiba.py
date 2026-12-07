"""Ergebnisse + Boxscores: Basketball Champions League, FIBA Europe Cup, FIBA-Nationalmannschaften, NBA G League.

FIBA (BCL, FEC, Nationalteams): Die offiziellen Seiten (Next.js) rendern Spielplan und Boxscore serverseitig
in den RSC-Payload (self.__next_f.push). Keine API-Keys, kein Bot-Schutz.
  - Spielplan BCL:   https://www.championsleague.basketball/en/games
  - Spielplan FIBA:  https://www.fiba.basketball/en/events/<slug>/games  (Slugs aus /en/events)
  - Boxscore:        Spielseite .../games/<gameId>-<A>-<B>  ("gameDetails" + "playersTeamA/B")
G League: ESPN-API (scoreboard pro Tag + summary mit Boxscore).
"""
import json, re, urllib.request
import upcoming
import concurrent.futures as cf
from datetime import datetime, timezone, timedelta

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
FIBA = "https://www.fiba.basketball"
BCL = "https://www.championsleague.basketball"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba-development"
DEC = json.JSONDecoder()


def _get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
            return r.read().decode("utf-8", "ignore")
    except Exception:
        return None


def _rsc(html):
    """Next.js-Flight-Payload aus dem HTML zusammensetzen."""
    parts = re.findall(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', html or "")
    out = []
    for p in parts:
        try:
            out.append(json.loads('"' + p + '"'))
        except Exception:
            pass
    return "".join(out)


def _objs(s, prefix):
    """Alle JSON-Objekte, die mit prefix beginnen (z. B. '{"gameId":')."""
    for m in re.finditer(re.escape(prefix), s):
        try:
            yield DEC.raw_decode(s, m.start())[0]
        except Exception:
            continue


def _dt(s):
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _i(v):
    try:
        return int(v or 0)
    except Exception:
        return 0


# ---------- FIBA ----------
def _fiba_schedule(url, comp, link_base, since, until, note_prefix=""):
    s = _rsc(_get(url))
    games = {}
    for g in _objs(s, '{"gameId":'):
        if not isinstance(g.get("teamA"), dict) or not isinstance(g.get("teamB"), dict):
            continue
        start = _dt(g.get("gameDateTimeUTC") or "")
        if start and start > until and not g.get("isLive") and isinstance(g.get("teamA"), dict):
            upcoming.add("fiba-%s" % g["gameId"], comp, start, g["teamA"].get("shortName") or g["teamA"].get("officialName", ""),
                         g["teamB"].get("shortName") or g["teamB"].get("officialName", ""), (g.get("round") or {}).get("roundName") or "")
        if not start or not (since <= start <= until):
            continue
        a, b = _i(g.get("teamAScore")), _i(g.get("teamBScore"))
        if g.get("isLive"):
            state = "live"
        elif g.get("liveGameStatus") == 999 or (g.get("gameResultStatusCode") == "VALID" and a + b > 0):
            state = "final"
        else:
            continue
        side = lambda t, sc: {"name": t.get("shortName") or t.get("officialName") or t.get("code", ""),
                              "short": t.get("code") or t.get("shortName", ""), "score": sc, "record": ""}
        rnd = (g.get("round") or {}).get("roundName") or ""
        grp = g.get("groupPairingCode") or ""
        note = " · ".join(x for x in [note_prefix, rnd, ("Group " + grp) if grp and len(grp) <= 2 else ""] if x)
        gid = g["gameId"]
        games[gid] = {
            "key": "fiba-%s" % gid, "src": "fiba", "comp": comp,
            "start": start.isoformat(), "state": state, "ot": str(g.get("currentPeriod") or "").upper().startswith("OT"),
            "home": side(g["teamA"], a), "away": side(g["teamB"], b), "note": note,
            "link": "%s/%s-%s-%s" % (link_base, gid, g["teamA"].get("code", ""), g["teamB"].get("code", "")),
            "players": [], "_orgs": (g["teamA"].get("organisationId"), g["teamB"].get("organisationId")),
        }
    return list(games.values())


def _mins(tp):
    try:
        m, s = str(tp).split(":")[:2]
        return str(int(m) + (1 if int(s) >= 30 else 0))
    except Exception:
        return "0"


def _fiba_box(g):
    s = _rsc(_get(g["link"]))
    i = s.find('"gameDetails":{"c"')
    if i < 0:
        return []
    try:
        det = DEC.raw_decode(s, i + len('"gameDetails":'))[0]
    except Exception:
        return []
    names = {}
    for key in ("playersTeamA", "playersTeamB"):
        j = s.find('"%s":[' % key)
        if j >= 0:
            try:
                for p in DEC.raw_decode(s, j + len(key) + 3)[0]:
                    names["P_%s" % p.get("personId")] = ("%s %s" % ((p.get("firstName") or "").strip(), (p.get("lastName") or "").strip())).strip()
            except Exception:
                pass
    tid = {}
    if g.get("_orgs"):
        tid = {"T_%s" % g["_orgs"][0]: g["home"]["name"], "T_%s" % g["_orgs"][1]: g["away"]["name"]}
    out = []
    for n, team in enumerate(det.get("c") or []):
        tname = tid.get(team.get("Id")) or (g["home"]["name"] if n == 0 else g["away"]["name"])
        for p in team.get("Children") or []:
            st = p.get("Stats") or {}
            name = names.get(p.get("Id"), p.get("Id"))
            if not isinstance(st, dict) or not st.get("HasPlayed"):
                out.append({"name": name, "team": tname, "dnp": True}); continue
            out.append({"name": name, "team": tname, "dnp": False, "s": {
                "min": _mins(st.get("TP")), "pts": _i(st.get("PTS")), "reb": _i(st.get("REB")), "ast": _i(st.get("AS")),
                "stl": _i(st.get("ST")), "blk": _i(st.get("BS")), "to": _i(st.get("TO")), "pf": _i(st.get("PF")),
                "oreb": _i(st.get("OR")), "dreb": _i(st.get("DR")), "fgm": _i(st.get("FGM")), "fga": _i(st.get("FGA")),
                "tpm": _i(st.get("FG3M")), "tpa": _i(st.get("FG3A")), "ftm": _i(st.get("FTM")), "fta": _i(st.get("FTA"))}})
    return out


def _fiba_events(since, until):
    """(slug, title, typ) aller laufenden Senior-Events von fiba.basketball/en/events."""
    s = _rsc(_get(FIBA + "/en/events"))
    seen, out = set(), []
    for e in _objs(s, '{"slug":"'):
        slug = e.get("slug")
        if slug in seen or e.get("siteStatus") != "live" or e.get("fibaAgeCategory") != "senior":
            continue
        seen.add(slug)
        a, b = _dt(e.get("eventDateStart") or ""), _dt(e.get("eventDateEnd") or "")
        if a and b and (a > until or b + timedelta(days=1) < since):
            continue
        out.append((slug, e.get("title") or e.get("fibaOfficialName") or slug, e.get("fibaCompetitionType"), e.get("fibaCompetitionCode")))
    return out


def _fiba_all(since, until):
    jobs = [(BCL + "/en/games", "Champions League", BCL + "/en/games", "")]
    for slug, title, typ, code in _fiba_events(since, until):
        base = "%s/en/events/%s/games" % (FIBA, slug)
        if code == "ECM2" or slug.startswith("fiba-europe-cup"):
            jobs.append((base, "FIBA Europe Cup", base, ""))
        elif typ == "nationalteam":
            jobs.append((base, "Nationalteams", base, title))
    with cf.ThreadPoolExecutor(4) as ex:
        lists = list(ex.map(lambda j: _fiba_schedule(j[0], j[1], j[2], since, until, j[3]), jobs))
    return [g for l in lists for g in l]


# ---------- G League (ESPN) ----------
def _split(v):
    try:
        a, b = str(v).split("-"); return int(a), int(b)
    except Exception:
        return 0, 0


def _espn_box(g):
    txt = _get("%s/summary?event=%s" % (ESPN, g["key"].split("-")[-1]))
    try:
        d = json.loads(txt)
    except Exception:
        return []
    out = []
    for team in d.get("boxscore", {}).get("players", []):
        tname = team["team"]["displayName"]
        for st in team.get("statistics", []):
            keys = st.get("names") or st.get("labels") or []
            for a in st.get("athletes", []):
                name = a["athlete"]["displayName"]
                if a.get("didNotPlay") or not a.get("stats"):
                    out.append({"name": name, "team": tname, "dnp": True}); continue
                v = dict(zip(keys, a["stats"]))
                fgm, fga = _split(v.get("FG")); tpm, tpa = _split(v.get("3PT")); ftm, fta = _split(v.get("FT"))
                n = lambda k: _i(re.sub(r"[^\d-]", "", str(v.get(k, 0))) or 0)
                out.append({"name": name, "team": tname, "dnp": False, "s": {
                    "min": str(v.get("MIN", "0")), "pts": n("PTS"), "reb": n("REB"), "ast": n("AST"), "stl": n("STL"),
                    "blk": n("BLK"), "to": n("TO"), "pf": n("PF"), "oreb": n("OREB"), "dreb": n("DREB"),
                    "fgm": fgm, "fga": fga, "tpm": tpm, "tpa": tpa, "ftm": ftm, "fta": fta}})
    return out


def _gleague(since, until):
    days, d = [], (since - timedelta(hours=12)).astimezone(timezone(timedelta(hours=-5))).date()
    end = (until + timedelta(hours=72)).astimezone(timezone(timedelta(hours=-5))).date()  # die nächsten drei Tage, für die Vorschau
    while d <= end:
        days.append(d.strftime("%Y%m%d")); d += timedelta(days=1)

    def day(ds):
        try:
            return json.loads(_get("%s/scoreboard?dates=%s&limit=200" % (ESPN, ds)) or "{}").get("events", [])
        except Exception:
            return []
    with cf.ThreadPoolExecutor(4) as ex:
        evs = [e for l in ex.map(day, days) for e in l]
    games = {}
    for e in evs:
        start = _dt(e.get("date") or "")
        state = e.get("status", {}).get("type", {}).get("state")
        if start and state == "pre":
            t = {x["homeAway"]: x for x in e["competitions"][0]["competitors"]}
            upcoming.add("gleague-%s" % e["id"], "G League", start, t["home"]["team"]["displayName"], t["away"]["team"]["displayName"])
        if not start or not (since <= start <= until) or state not in ("in", "post"):
            continue
        c = e["competitions"][0]
        t = {x["homeAway"]: x for x in c["competitors"]}
        side = lambda x: {"name": x["team"]["displayName"], "short": x["team"].get("abbreviation") or x["team"].get("shortDisplayName", ""),
                          "score": _i(x.get("score")), "record": (x.get("records") or [{}])[0].get("summary", "")}
        link = next((l["href"] for l in e.get("links", []) if "boxscore" in l.get("rel", [])), "") or \
            "https://www.espn.com/nba-g-league/boxscore/_/gameId/%s" % e["id"]
        games[e["id"]] = {"key": "gleague-%s" % e["id"], "src": "fiba", "comp": "G League", "start": start.isoformat(),
                          "state": "live" if state == "in" else "final", "ot": _i(e.get("status", {}).get("period")) > 4,
                          "home": side(t["home"]), "away": side(t["away"]),
                          "note": " · ".join(n.get("headline", "") for n in c.get("notes", []) if n.get("headline")),
                          "link": link, "players": []}
    return list(games.values())


# ---------- API ----------
def fetch(since, until):
    with cf.ThreadPoolExecutor(2) as ex:
        f1, f2 = ex.submit(_fiba_all, since, until), ex.submit(_gleague, since, until)
        games = []
        for f in (f1, f2):
            try:
                games += f.result()
            except Exception:
                pass

    def box(g):
        try:
            g["players"] = _espn_box(g) if g["comp"] == "G League" else _fiba_box(g)
        except Exception:
            g["players"] = []
        g.pop("_orgs", None)
        return g
    with cf.ThreadPoolExecutor(6) as ex:
        games = list(ex.map(box, games))
    return sorted(games, key=lambda g: g["start"])


if __name__ == "__main__":
    import sys
    now = datetime.now(timezone.utc)
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    gs = fetch(now - timedelta(days=days), now)
    for g in gs:
        top = sorted((p for p in g["players"] if not p["dnp"]), key=lambda p: -p["s"]["pts"])[:2]
        print("%-16s %s %-24s %3d:%-3d %-24s %s%s | %s | %d Spieler | %s" % (
            g["comp"], g["start"][:16], g["home"]["name"][:24], g["home"]["score"], g["away"]["score"], g["away"]["name"][:24],
            g["state"], " OT" if g["ot"] else "", g["note"][:50], len(g["players"]),
            ", ".join("%s %d" % (p["name"], p["s"]["pts"]) for p in top)))
    from collections import Counter
    print(Counter(g["comp"] for g in gs))
