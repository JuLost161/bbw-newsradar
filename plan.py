"""Themenplan: Wochenplan der Redaktion mit den relevanten Spielen je Tag, eingetragenen Themen und KI-Vorschlägen.

- Spiele: Vorschau aus den vorhandenen Quellen (results.py/sources: NBA, NCAA mit Deutschen, EuroLeague, EuroCup, BBL,
  BCL/FEC, G League …), Zeitfenster hier 8 Tage statt 3; dazu BBL, Pokal und DBBL aus dem Spielkalender von
  basketball-world.news (der kennt die ganze Woche, aber keine Uhrzeiten). Zwischengespeichert 3 Stunden.
  Vergangene Tage der Woche: die relevanten Ergebnisse aus site/feed.json.
- Einträge: kommen über ntfy (<feedback-topic>-plan) von der Website und werden hier dauerhaft in data/plan.json
  gesichert (ntfy hebt Nachrichten nur etwa 12 Stunden auf). Mit Artikel-ID wird ein Eintrag automatisch „online“,
  sobald der Artikel in den eigenen Schlagzeilen auftaucht (themen.py merkt sich 60 Tage).
- Vorschläge je Tag: Nachdreh zu relevanten Spielen des Vortags, Anlässe aus dem Ereignis-Kalender und die
  KI-Themen aus themen.py (am Fälligkeitstag, sonst heute). Alle tragen Merkmale und lernen über
  feedback.Learner("thema"): Übernehmen = relevant (wie Note 2), Verwerfen = nicht relevant (wie Note 6), Noten 1–6.
  Selbst eingetragene Themen zählen ebenfalls als „relevant“ (Format, deutsche Namen im Titel, Wettbewerb).
Ausgabe: site/plan.json.
"""
import json, os, re, sys, time, urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DATA = os.path.join(HERE, "data", "plan.json")
OUT = os.path.join(HERE, "site", "plan.json")
SCHED = os.path.join(HERE, ".cache", "plan_spiele.json")
FEED = os.path.join(HERE, "site", "feed.json")
THEMEN = os.path.join(HERE, "site", "themen.json")
EREIG = os.path.join(HERE, "site", "ereignisse.json")
TSTATE = os.path.join(HERE, "data", "themen_state.json")
BER = ZoneInfo("Europe/Berlin")
NOW = datetime.now(BER)
TODAY = NOW.date()
FORMATE = ["Nachdreh", "Analyse", "Feature", "Kommentar", "Interview", "Slide", "SEO"]
FMT_ALT = {"Story": "Feature", "Porträt": "Feature", "Slide-Update": "Slide"}


def fmt_norm(f):
    """Nur die sieben Textarten der Redaktion; alte Werte werden umgemappt, Unbekanntes bleibt leer."""
    f = FMT_ALT.get(f, f)
    return f if f in FORMATE else ""
KAL_LIGEN = {"bbl": "BBL", "bbl-pokal": "BBL-Pokal", "frauen-bbl": "DBBL", "dbbl": "DBBL"}


def load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def berlin_day(iso):
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(BER)


# ---------------------------------------------------------------- Spiele der Woche
def month_end(d, plus=0):
    """Letzter Tag des Monats von d, verschoben um plus Monate."""
    y, m = d.year + (d.month - 1 + plus + 1) // 12, (d.month - 1 + plus + 1) % 12 + 1
    return date(y, m, 1) - timedelta(days=1)


def schedule(cfg):
    cache = load(SCHED, {})
    if cache.get("t", 0) > time.time() - 3 * 3600 and cache.get("tag") == TODAY.isoformat() and os.path.exists(LOGOS) and cache.get("v") == 5:
        return cache["spiele"]
    import importlib, upcoming, results, ncaa_scan
    horizon = (month_end(TODAY, 1) - TODAY).days + 1  # bis Ende des nächsten Monats vorladen
    upcoming.HOURS = horizon * 24
    rc = cfg["results"]
    now = datetime.now(timezone.utc)
    days = [(now + timedelta(days=k)).astimezone(timezone(timedelta(hours=-5))).strftime("%Y%m%d") for k in range(0, horizon + 1)]
    for job in (lambda: results.espn("nba", "NBA", days),
                lambda: results.espn("mens-college-basketball", "NCAA", days[:9], set(ncaa_scan.players(rc))),
                lambda: results.euroleague("E", "EuroLeague", rc["season_year"], now, now),
                lambda: results.euroleague("U", "EuroCup", rc["season_year"], now, now)):
        try:
            job()
        except Exception as e:
            print("Spielplan-Quelle fehlgeschlagen:", str(e)[:80])
    for mod in results.OFFICIAL:
        try:
            importlib.import_module("sources." + mod).fetch(now - timedelta(minutes=1), now)
        except Exception as e:
            print("Spielplan-Quelle", mod, "fehlgeschlagen:", str(e)[:80])
    pv = results.preview(rc, results.remember_teams({}), {}, alle_el=True)  # Themenplan: jedes EuroLeague-Spiel
    out = defaultdict(list)
    seen = []
    for u in pv:
        d = berlin_day(u["start"])
        out[d.date().isoformat()].append({"key": u["key"], "comp": u["comp"], "zeit": d.strftime("%H:%M"), "home": u["home"], "away": u["away"],
                                          "deutsche": u["germans"]["home"] + u["germans"]["away"], "de_seite": [x for x in ("home", "away") if u["germans"][x]], "score": u["score"], "link": u.get("link", ""), "note": u.get("note", "")})
        seen.append((d.date().isoformat(), results.tokens(u["home"]), results.tokens(u["away"])))
    kal_ok = True
    try:  # BBL, Pokal, DBBL der ganzen Woche aus dem BBW-Spielkalender
        cal = results.bbw_calendar([TODAY + timedelta(days=k) for k in range(0, horizon)])
        fids = set()
        for c in cal:
            comp = KAL_LIGEN.get(c["league"])
            de = "deutschland" in results.norm(c["home"] + " " + c["away"])
            if (not comp and not de) or c["score"] or c["fid"] in fids:
                continue
            fids.add(c["fid"])
            th, ta = results.tokens(c["home"]), results.tokens(c["away"])
            if any(d == c["day"] and th & h and ta & a for d, h, a in seen):
                continue
            out[c["day"]].append({"key": "bbw-" + c["fid"], "comp": comp or "Nationalteam", "zeit": c.get("zeit", ""), "home": c["home"], "away": c["away"],
                                  "deutsche": [], "score": 70 if de else 55 if comp in ("BBL", "BBL-Pokal") else 35, "link": c["url"], "note": c.get("label", "")})
    except Exception as e:
        kal_ok = False
        print("BBW-Spielkalender nicht lesbar:", str(e)[:80])
    for d in out:
        out[d].sort(key=lambda g: (g["zeit"] or "99", -g["score"]))
    save_logos(results, rc)
    lg = load(LOGOS, {})
    idx = [(k, t) for k, t in ((k, logo_tokens(k)) for k in lg) if t]
    for gs in out.values():  # Namen aus dem Kalender-Slug („Muenchen Fc Bayern Bb“) durch den richtigen Vereinsnamen ersetzen
        for g in gs:
            if g["key"].startswith("bbw-"):
                for side in ("home", "away"):
                    g[side] = canon_name(g[side], lg, idx)
    os.makedirs(os.path.dirname(SCHED), exist_ok=True)
    json.dump({"t": time.time() if kal_ok else time.time() - 3 * 3600 + 900, "v": 5, "tag": TODAY.isoformat(), "spiele": out}, open(SCHED, "w", encoding="utf-8"), ensure_ascii=False)
    return out


LOGOS = os.path.join(HERE, ".cache", "logos.json")


def save_logos(results, rc):
    """Teamlogos sammeln (wächst nur): NBA von ESPN, EuroLeague/EuroCup-Klubs, BBL & Co. aus dem BBW-Spielkalender."""
    lg = load(LOGOS, {})
    kz = load(KURZ, {})
    try:
        for t in results.get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams")["sports"][0]["leagues"][0]["teams"]:
            t = t["team"]
            if t.get("shortDisplayName"):
                kz[t["displayName"]] = t["shortDisplayName"]
            if t.get("logos"):
                lg[t["displayName"]] = t["logos"][0]["href"]
    except Exception as e:
        print("NBA-Logos nicht lesbar:", str(e)[:80])
    try:
        for t in results.get("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/teams?limit=500")["sports"][0]["leagues"][0]["teams"]:
            t = t["team"]
            if t.get("logos"):
                lg.setdefault(t["displayName"], t["logos"][0]["href"])
    except Exception as e:
        print("NCAA-Logos nicht lesbar:", str(e)[:80])
    for code in ("E", "U"):
        try:
            for c in results.get("https://api-live.euroleague.net/v2/competitions/%s/seasons/%s%d/clubs" % (code, code, rc["season_year"]))["data"]:
                if c.get("editorialName"):
                    kz[c["name"]] = c["editorialName"]
                if (c.get("images") or {}).get("crest"):
                    lg[c["name"]] = c["images"]["crest"]
        except Exception as e:
            print("EL-Logos nicht lesbar:", str(e)[:80])
    lg.update({k: v for k, v in results.LOGOS.items() if v.startswith("https://")})
    for r in bbl_tabelle():  # offizielle BBL-Logos haben Vorrang
        if r.get("logo", "").startswith("https://"):
            lg[r["name"]] = r["logo"]
        if r.get("kurz"):
            kz[r["name"]] = "Bayern" if re.search("bayern", r["name"], re.I) else r["kurz"]
    json.dump(lg, open(LOGOS, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(kz, open(KURZ, "w", encoding="utf-8"), ensure_ascii=False)


def logo_tokens(name):
    import results
    return {re.sub(r"(?<=[aou])e", "", w) for w in results.tokens(name)} - {"frauen", "women"}


def best_key(name, idx):
    tk = logo_tokens(name)
    best = None
    for k, t in idx:
        o = len(tk & t)
        if not o:
            continue
        sc = o / min(len(tk), len(t))
        if (sc == 1 or o >= 2 and sc >= 0.66) and (not best or (sc, o / len(tk | t)) > best[0]):
            best = ((sc, o / len(tk | t)), k)
    return best


def canon_name(name, lg, idx):
    """Sauberer Vereinsname: nur bei eindeutiger Übereinstimmung (alle Wörter des kürzeren Namens enthalten)."""
    if name in lg:
        return name
    b = best_key(name, idx)
    return b[1] if b and b[0][0] == 1 else name


def logo_for(name, comp, lg, idx):
    """Logo zu einem Teamnamen: exakt, sonst wenn die Wörter des kürzeren Namens (fast) alle im anderen stecken. NCAA nur exakt."""
    if name in lg:
        return lg[name]
    if comp == "NCAA":
        return ""
    best = best_key(name, idx)
    return lg[best[1]] if best else ""


def past_games(feed):
    """Relevante Ergebnisse der letzten Tage (für die Tage der laufenden Woche, die schon vorbei sind)."""
    out = defaultdict(list)
    for g in feed.get("results", []):
        if g.get("score", 0) < 35 and g["comp"] not in ("NBA", "EuroLeague", "EuroCup", "Champions League", "FIBA Europe Cup", "BBL", "BBL-Pokal", "Nationalteam"):
            continue
        d = berlin_day(g["start"])
        out[d.date().isoformat()].append({"key": g["key"], "comp": g["comp"], "zeit": d.strftime("%H:%M"), "home": g["home"]["name"], "away": g["away"]["name"],
                                          "ergebnis": "%d:%d" % (g["home"]["score"], g["away"]["score"]),
                                          "deutsche": [p["name"] for p in sorted((g.get("germans") or []), key=lambda p: -(p.get("gs") or 0)) if not p.get("dnp")][:4],
                                          "score": g["score"], "link": g.get("link", ""), "bericht": bool(g.get("covered"))})
    return out


# ---------------------------------------------------------------- Einträge
def pull_entries(cfg, db):
    topic = cfg["feedback"]["topic"] + "-plan"
    try:
        url = "https://ntfy.sh/%s/json?poll=1&since=%s" % (topic, db.get("since") or "12h")
        lines = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "bbw-newsradar"}), timeout=20).read().decode("utf-8").splitlines()
    except Exception as e:
        print("Themenplan: ntfy nicht erreichbar:", str(e)[:80])
        return 0
    n = 0
    ent = db.setdefault("eintraege", {})
    for ln in lines:
        try:
            m = json.loads(ln)
            if m.get("event") != "message":
                continue
            e = json.loads(m["message"])
            eid, t = str(e.get("id", ""))[:40], int(e.get("t") or m["time"] * 1000)  # datum „speicher“ = Themenspeicher ohne Termin
            if not eid or (eid in ent and ent[eid]["t"] >= t):
                continue
            if e.get("op") == "del":
                ent[eid] = {"id": eid, "t": t, "geloescht": True}
                if eid.startswith("auto-"):
                    db.setdefault("auto_nein", []).append(eid)
                    db["auto_nein"] = db["auto_nein"][-300:]
            else:
                ent[eid] = {"id": eid, "t": t, "datum": str(e.get("datum", ""))[:10], "titel": str(e.get("titel", ""))[:200],
                            "format": fmt_norm(e.get("format")),
                            "artikel": re.sub(r"\D", "", str(e.get("artikel") or ""))[:9], "ki": str(e.get("ki") or "")[:40],
                            "feat": [str(f)[:80] for f in (e.get("feat") or [])][:24], "verschoben": min(99, int(e.get("verschoben") or 0)),
                            "status": e.get("status") if e.get("status") in ("idee", "recherche", "angefragt", "termin", "gefuehrt", "schreiben", "fertig", "unautorisiert", "autorisiert") else "",
                            "autor": str(e.get("autor") or "")[:60], "grund": e.get("grund") if e.get("grund") in ("zeit", "aktuell", "relevanz") else "",
                            "prio": bool(e.get("prio")), "seit": int(e.get("seit") or (ent.get(eid) or {}).get("seit") or 0),
                            "notiz": str(e.get("notiz") or "")[:1000], "links": str(e.get("links") or "")[:600], "kontakt": str(e.get("kontakt") or "")[:200],
                            "c": int(e.get("c") or (ent.get(eid) or {}).get("c") or (ent.get(eid) or {}).get("t") or t)}
            db["since"] = max(int(db.get("since") or 0), int(m["time"]))
            n += 1
        except Exception:
            continue
    cut = (TODAY - timedelta(days=60)).isoformat()
    db["eintraege"] = {k: v for k, v in ent.items() if v.get("geloescht") and v["t"] > (time.time() - 3 * 86400) * 1000 or not v.get("geloescht") and v.get("datum", "") >= cut}
    return n


def link_articles(db):
    """Artikel-ID -> online (Datum, Headline) aus den eigenen Schlagzeilen."""
    own = {}
    for h in load(TSTATE, {}).get("eigene", []):
        m = re.search(r"(\d{6,})$", h["url"])
        if m:
            own[m.group(1)] = h
    for e in db.get("eintraege", {}).values():
        h = own.get(e.get("artikel") or "")
        if h:
            e["online"] = {"datum": h["datum"], "headline": h["title"]}


NBA_TEAMS = ("hawks celtics nets hornets bulls cavaliers cavs mavericks mavs nuggets pistons warriors rockets pacers clippers lakers grizzlies "
             "heat bucks timberwolves wolves pelicans knicks thunder magic 76ers sixers suns blazers kings spurs raptors jazz wizards").split()
EL_TEAMS = ("hapoel maccabi mailand milan olimpia real barcelona barça fenerbahce fenerbahçe efes panathinaikos olympiacos partizan zvezda "
            "monaco zalgiris baskonia valencia virtus bologna paris asvel dubai").split()


def entry_features(cfg, e, stars):
    """Merkmale eines selbst eingetragenen Themas in derselben Sprache wie die KI-Vorschläge (typ:, fmt:, ger:, star:, comp:)."""
    people = set(p for p in cfg.get("german_people", {}) if " " in p) | set(p for p in cfg.get("results", {}).get("german_players", {}) if " " in p)
    t = e["titel"].lower()
    def find(names):
        last = {}
        for p in names:
            last.setdefault(p.split()[-1].lower(), []).append(p)
        # voller Name im Titel, sonst Nachname nur, wenn er eindeutig ist (nicht „Wagner“ für beide Brüder)
        return [p for p in names if p.lower() in t] or [ps[0] for ln, ps in last.items() if len(ps) == 1 and re.search(r"\b%s\b" % re.escape(ln), t)]
    ger, star = find(sorted(people)), find(sorted(stars - people))
    words = set(re.findall(r"[\wäöüßçš]+", t))
    comp = "NBA" if words & set(NBA_TEAMS) or "nba" in words or star else "EuroLeague" if words & set(EL_TEAMS) or "euroleague" in words else "BBL" if "bbl" in words else None
    fmt = e["format"]
    team = None
    try:
        import themen
        for tm in load(os.path.join(HERE, ".cache", "teams.json"), {}).get("teams", []):
            if re.search(r"\b(%s)" % "|".join(re.escape(k.lower()) for k in themen.team_keys(tm)), t):
                team = tm; break
    except Exception:
        pass
    lage = "wende" if "aus der krise" in t else "krise" if "krise" in t or "abstieg" in t else "hoch" if re.search(r"höhenflug|lauf\b|serie", t) else None
    typ = "slide" if fmt == "Slide" else "person" if ger or fmt in ("Porträt", "Interview") else "team" if team or lage else "geschichte"
    feat = ["typ:" + typ, "fmt:" + fmt, "quelle:plan"] + (["fmt:Slide-Update"] if fmt == "Slide" and e.get("artikel") else [])
    feat += ["ger:" + p for p in ger][:3] + ["star:" + p for p in star][:2] + (["comp:" + (team["comp"] if team else comp)] if team or comp else [])
    feat += (["team:" + team["name"]] if team else []) + (["lage:" + lage] if lage else [])
    return feat


def learn_from_entries(cfg, db):
    """Selbst eingetragene Themen (ohne KI-Vorschlag) als Signal „relevant“ ins Feedback (kind thema)."""
    import feedback
    th = load(os.path.join(HERE, "site", "themen.json"), {})
    stars = {f[5:] for x in th.get("themen", []) for f in x.get("feat", []) if f.startswith("star:") and " " in f} \
        | {k for k in cfg.get("stars", {}) if " " in k} | {"Victor Wembanyama", "Dylan Harper"}
    fb = feedback.load()
    known = {e.get("mid") for e in fb["events"]}
    added = 0
    for e in db.get("eintraege", {}).values():
        if e.get("geloescht") or e.get("ki") or "plan-" + e["id"] in known:
            continue
        fb["events"].append({"mid": "plan-" + e["id"], "t": int(e["t"] / 1000), "id": e["id"], "kind": "thema", "grade": None, "label": None,
                             "comment": "", "feat": entry_features(cfg, e, stars), "parts": {}, "title": e["titel"], "score": None, "done": True,
                             "removed": None, "reasons": None, "ki": None})
        added += 1
    if added:
        json.dump(fb, open(feedback.PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    return added


def leser_format(t):
    """Textart und Anlass eines Leser-Hits aus der Headline (grob)."""
    tl = t.lower()
    fmt = "SEO" if re.search(r"wer zeigt|live im tv|im stream|übertragung", tl) else "Analyse" if re.search(r"analyse|probleme|warum|was hinter", tl) else "Kommentar" if "kommentar" in tl else \
        "Interview" if "interview" in tl else "Slide" if re.search(r"\b(ranking|top \d+|gewinner und verlierer)\b", tl) else "Feature"
    anlass = "geburtstag" if re.search(r"wird \d{2}\b|geburtstag", tl) else "jahrestag" if re.search(r"\d+ jahre (nach|seit)|jahrestag|\b(19|20)\d\d\b", tl) else None
    return fmt, anlass


def leser_hits(tage=30):
    """Leser-Hits ohne Nachrichtenanlass (Features, Analysen, Storys) als Signal für den Themenplan:
    Top 5 des Tages wie Note 1, sonst wie Note 2. Gibt es dazu einen Eintrag im Themenplan, gelten dessen Merkmale."""
    import reader
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    stars = {k for k in cfg.get("stars", {}) if " " in k} | set(cfg.get("verletzungen", {}).get("stars", []))
    ents = [e for e in load(DATA, {"eintraege": {}}).get("eintraege", {}).values() if not e.get("geloescht")]
    cut = (TODAY - timedelta(days=tage)).isoformat()
    out = []
    for d, v in sorted(reader.load().get("days", {}).items()):
        if d < cut:
            continue
        for rang, a in enumerate(v.get("items", [])):
            if a.get("news", True):
                continue
            e = next((e for e in ents if reader.same(a["titel"], (e.get("online") or {}).get("headline") or e["titel"])), None)
            if e:
                feat = entry_features(cfg, e, stars)
            else:
                fmt, anlass = leser_format(a["titel"])
                feat = entry_features(cfg, {"titel": a["titel"], "format": fmt}, stars) + (["anlass:" + anlass] if anlass else [])
            feat = [f for f in feat if f != "quelle:plan"] + ["quelle:leser"]
            out.append({"id": "leser-%s-%d" % (d, rang), "grade": 1 if rang < 5 else 2, "feat": feat, "parts": {}, "titel": a["titel"]})
    return out


UMSETZUNG = os.path.join(HERE, "data", "umsetzung.json")
KTX = ("tag:", "phase:")   # Kontext-Merkmale (werden je Tag neu gesetzt, nie aus alten Merkmalen übernommen)


def saison_phase(d, anker):
    """Saisonphase eines Tages (NBA-Kalender als Taktgeber): hauptrunde, playoffs, draft-fa, sommerpause, vorbereitung."""
    d = date.fromisoformat(d) if isinstance(d, str) else d
    def a(k, md):
        return next((date.fromisoformat(v) for v in anker.get(k, []) if v[:4] == str(d.year)), date(d.year, *md))
    if d <= a("nba_ende", (4, 12)):
        return "hauptrunde"
    if d <= a("finals_ende", (6, 20)):
        return "playoffs"
    if d <= date(d.year, 7, 20):
        return "draft-fa"
    if d < date(d.year, 9, 1):
        return "sommerpause"
    return "vorbereitung" if d < a("nba_start", (10, 21)) else "hauptrunde"


def kontext(d, alle, anker):
    """Tageskontext als Lernmerkmale: Wochenende, NBA-freier Tag (US-Datum), EuroLeague mit deutschem Klub, BBL, Nationalteam,
    Deutscher im Topspiel, Saisonphase."""
    dd = date.fromisoformat(d)
    nxt = (dd + timedelta(days=1)).isoformat()
    heute, morgen = alle.get(d) or [], alle.get(nxt) or []
    ph = saison_phase(dd, anker)
    f = ["tag:wochenende" if dd.weekday() >= 5 else "tag:werktag", "phase:" + ph]
    nba = any(g["comp"] == "NBA" and (g.get("zeit") or "99") >= "12:00" for g in heute) or any(g["comp"] == "NBA" and "" < (g.get("zeit") or "") < "12:00" for g in morgen)
    # nur wenn der Spielplan um den Tag herum überhaupt NBA-Spiele kennt (sonst fehlen schlicht die Daten)
    abgedeckt = dd <= TODAY + timedelta(days=14) and any(g["comp"] == "NBA" for k in range(-3, 4) for g in alle.get((dd + timedelta(days=k)).isoformat()) or [])
    if not nba and abgedeckt and ph in ("hauptrunde", "playoffs"):
        f.append("tag:nba-frei")
    if any(g["comp"] == "EuroLeague" and re.search(DE_KLUBS, g["home"] + " " + g["away"], re.I) for g in heute):
        f.append("tag:euroleague")
    if any(g["comp"] in ("BBL", "BBL-Pokal") for g in heute):
        f.append("tag:bbl")
    if any(g["comp"] == "Nationalteam" for g in heute):
        f.append("tag:dbb")
    if any(g.get("deutsche") and (g.get("score") or 0) >= 80 for g in heute):
        f.append("tag:de-topspiel")
    return f


def kreuz(ctx, feat):
    """Je Saisonphase getrennt lernen: Format, Typ und Wettbewerb zusätzlich mit der Phase verknüpft (z. B. phase:playoffs|fmt:Analyse);
    am Wochenende zusätzlich das Format."""
    ph = next((c for c in ctx if c.startswith("phase:")), None)
    out = [ph + "|" + f for f in feat if ph and re.match(r"(fmt|typ|comp):", f)]
    for t in ctx:   # Tageskontext × Format (z. B. tag:nba-frei|fmt:Feature)
        if t.startswith("tag:") and t != "tag:werktag":
            out += [t + "|" + f for f in feat if f.startswith("fmt:")]
    return out


def lernbar(feat):
    """Für die Bewertung: der reine Tageskontext (gilt für alle Vorschläge eines Tages gleich) zählt nicht, nur seine Verknüpfungen
    mit Format, Typ und Wettbewerb – sonst schiebt er alle Vorschläge pauschal hoch oder runter."""
    return [f for f in feat if not (f.startswith(KTX) and "|" not in f)]


FMT_PL = {"Analyse": "Analysen", "Interview": "Interviews", "Porträt": "Porträts", "Slide": "Slides", "Slide-Update": "Slide-Updates", "Feature": "Features",
          "Story": "Storys", "Nachdreh": "Nachdrehs", "SEO": "SEO-Artikel", "Kommentar": "Kommentare", "Hintergrund": "Hintergründe", "Vorbericht": "Vorberichte"}
TYP_PL = {"person": "Personen-Themen", "team": "Team-Themen", "geschichte": "Geschichten", "slide": "Slides", "nachdreh": "Nachdrehs", "seo": "SEO-Artikel"}
PHASE_TXT = {"hauptrunde": "in der Hauptrunde", "playoffs": "in den Playoffs", "draft-fa": "rund um Draft und Free Agency",
             "sommerpause": "in der Sommerpause", "vorbereitung": "in der Saisonvorbereitung"}
TAG_TXT = {"wochenende": "am Wochenende", "werktag": "unter der Woche", "nba-frei": "an NBA-freien Tagen", "euroleague": "an EuroLeague-Spieltagen",
           "bbl": "an BBL-Spieltagen", "dbb": "an Länderspieltagen", "de-topspiel": "an Tagen mit deutschem Topspiel"}


def merkmal_text(ft):
    """Lernmerkmal in Klartext für die Vorschlagskarte („Analysen in der Hauptrunde“)."""
    if "|" in ft:
        a, b = ft.split("|", 1)
        k, v = a.split(":", 1)
        return "%s %s" % (merkmal_text(b), PHASE_TXT.get(v, v) if k == "phase" else TAG_TXT.get(v, v))
    k, _, v = ft.partition(":")
    if k == "fmt":
        return FMT_PL.get(v, v)
    if k == "typ":
        return TYP_PL.get(v, v)
    if k == "comp":
        return v + "-Themen"
    if k == "phase":
        return "Themen " + PHASE_TXT.get(v, v)
    if k == "tag":
        return "Themen " + TAG_TXT.get(v, v)
    if k == "lage":
        return {"krise": "Teams in der Krise", "hoch": "Teams im Höhenflug", "wende": "Wendepunkte"}.get(v, v)
    if k == "anlass":
        return {"meilenstein": "Meilensteine", "spiel": "Spieltags-Storys", "geburtstag": "Geburtstage", "jahrestag": "Jahrestage"}.get(v, "Anlass " + v)
    if ft == "quelle:leser":
        return "Themen wie gut gelesene Features"
    if ft == "news:heiss":
        return "Themen aus den aktuellen News"
    return v or ft


def lern_info(L, s):
    """Was der Algorithmus zu diesem Vorschlag gelernt hat: Gesamtwert und bis zu drei Gründe in Klartext (nur ab ±2 Punkten)."""
    tot, why = L.adjust(lernbar(s["feat"]), s["titel"])
    if abs(tot) < 2 or not why:
        return None
    g = []
    for ft, d in why:
        if ft.startswith("Regel: "):
            t = ft[7:]
        elif ft.startswith("Themenplan seit 2024"):
            t = "Häufig im Themenplan seit 2024: " + ", ".join(w.strip()[:1].upper() + w.strip()[1:] for w in ft.split(":", 1)[1].split(","))
        else:
            t = merkmal_text(ft) + (" oft umgesetzt" if d > 0 else " selten umgesetzt")
        g.append({"t": t, "p": round(d)})
    g.sort(key=lambda x: (-(x["p"] * tot > 0), -abs(x["p"])))   # zuerst der stärkste Grund in Richtung des Gesamtwerts
    return {"p": round(tot), "g": g}


def mit_kontext(feat, ctx):
    base = [f for f in feat or [] if not f.startswith(KTX)]
    return list(dict.fromkeys(base + ctx + kreuz(ctx, base)))


def umsetzung_lernen(cfg, db, vor=None, alle=None, anker=None):
    """Lernen aus dem, was die Redaktion tatsächlich umsetzt – und was nicht (kind „thema“, je Thema ein Ereignis „umg-…“,
    das bei geändertem Ausgang neu geschrieben wird; die neueste Note zählt):
    - erschienen (Artikel online oder Artikel-ID eingetragen, Stand „fertig“)          -> wie Note 1
    - Termin seit 2 Tagen vorbei, nichts erschienen                                  -> wie Note 4 (leicht negativ:
      oft fehlt nur die Zeit, darum kein hartes Urteil)
    - mindestens dreimal verschoben und nicht erschienen                             -> wie Note 4
    - Idee ins Archiv gelegt (bewusst nicht gemacht)                                 -> wie Note 5
    Grund beim Liegenlassen (Stand-Menü): „keine Zeit“ / „nicht mehr aktuell“ -> kein Urteil (Kapazität, kein Relevanzsignal),
    „doch nicht relevant“ -> wie Note 5.
    Jedes Ereignis trägt den Tageskontext seines Termins (Wochenende, NBA-frei, Saisonphase …), so lernt der Plan je Phase getrennt.
    - KI-Vorschlag an mindestens 3 Tagen gezeigt, nie übernommen, nie bewertet       -> wie Note 4
    Zusätzlich je Merkmal (Format, Wettbewerb, Typ …) die Umsetzungsquote für die Übersicht (data/umsetzung.json)."""
    import feedback
    th = load(THEMEN, {})
    stars = {f[5:] for x in th.get("themen", []) for f in x.get("feat", []) if f.startswith("star:") and " " in f} | {k for k in cfg.get("stars", {}) if " " in k}
    fb = feedback.load()
    letzt = {}
    for ev in fb["events"]:
        if str(ev.get("mid", "")).startswith("umg-"):
            letzt[ev["mid"]] = (ev.get("grade"), sorted(f for f in ev.get("feat") or [] if f.startswith(KTX)))
    st = load(UMSETZUNG, {"gezeigt": {}, "quote": {}})
    heute = TODAY.isoformat()
    vorbei = (TODAY - timedelta(days=2)).isoformat()
    # Tageskontext festhalten, solange der Tag aktuell ist (später fehlen die Spiele im Feed)
    kx = st.setdefault("kontext", {})
    alle, anker = alle or {}, anker or {}
    gestern = (TODAY - timedelta(days=1)).isoformat()
    for d in sorted(set(alle) | set(vor or {})):
        if re.match(r"\d{4}-\d\d-\d\d$", d) and gestern <= d <= (TODAY + timedelta(days=60)).isoformat():
            kx[d] = kontext(d, alle, anker)
    st["kontext"] = {d: v for d, v in kx.items() if d >= (TODAY - timedelta(days=150)).isoformat()}
    def ctx_von(d):
        if d in st["kontext"]:
            return st["kontext"][d]
        if re.match(r"\d{4}-\d\d-\d\d$", d or ""):
            return ["tag:wochenende" if date.fromisoformat(d).weekday() >= 5 else "tag:werktag", "phase:" + saison_phase(d, anker)]
        return ["phase:" + saison_phase(TODAY, anker)]
    neu, ausgang = 0, {}
    def schreib(mid, eid, grade, feat, titel):
        nonlocal neu
        key = (grade, sorted(f for f in feat if f.startswith(KTX)))
        if letzt.get(mid) == key or grade == 0 and letzt.get(mid, (0,))[0] in (0, None):
            return
        fb["events"].append({"mid": mid, "t": int(time.time()), "id": eid, "kind": "thema", "grade": grade, "label": None, "comment": "",
                             "feat": feat, "parts": {}, "title": titel, "score": None, "done": None, "removed": None, "reasons": None, "ki": None})
        letzt[mid] = key
        neu += 1
    for e in db.get("eintraege", {}).values():
        if e.get("geloescht") or not e.get("titel"):
            continue
        feat = list(dict.fromkeys([f for f in (e.get("feat") or []) + entry_features(cfg, e, stars) if not f.startswith("quelle:")]))
        if not any(f.startswith("fmt:") for f in feat):
            feat = feat + ["fmt:" + fmt_norm(e.get("format") or "Feature")]
        eid = e.get("ki") or e["id"]   # übernommene Vorschläge lernen unter der Vorschlags-ID (gleiche Merkmale wie beim Vorschlagen)
        d = e.get("datum", "")
        feat = mit_kontext(feat, ctx_von(d))
        if e.get("online") or e.get("artikel") and d and d <= heute or e.get("status") == "fertig":
            g, k = 1, "erschienen"
        elif d == "archiv":
            g, k = 5, "archiviert"
        elif re.match(r"\d{4}-", d) and d <= vorbei:
            g, k = 4, "liegen geblieben"
        elif (e.get("verschoben") or 0) >= 3:
            g, k = 4, "oft verschoben"
        else:
            continue   # noch offen oder in der Themenfindung: kein Urteil
        if k != "erschienen" and e.get("grund") in ("zeit", "aktuell"):
            g, k = 0, "keine Zeit"   # Kapazität statt Relevanz: früheres Urteil zurücknehmen, nicht negativ lernen
        elif k != "erschienen" and e.get("grund") == "relevanz":
            g = 5
        schreib("umg-" + e["id"], eid, g, feat, e["titel"])
        ausgang[e["id"]] = (k, feat)
    # Vorschläge, die gezeigt, aber nie genommen wurden
    genommen = {e.get("ki") for e in db.get("eintraege", {}).values() if e.get("ki")}
    bewertet = {k for k, v in feedback.latest(fb).items() if v.get("kind") == "thema"}
    gz = st.get("gezeigt", {})
    for x in (vor or {}).get(heute, []):
        if x.get("typ") in ("SEO", "Nachdreh") or x.get("format") in ("SEO", "Nachdreh"):
            continue
        g = gz.setdefault(x["id"], {"tage": [], "feat": x.get("feat", []), "titel": x.get("titel", "")})
        if heute not in g["tage"]:
            g["tage"] = (g["tage"] + [heute])[-10:]
    for sid, g in gz.items():
        if len(g["tage"]) >= 3 and sid not in genommen and sid not in bewertet:
            schreib("umg-sug-" + sid, sid, 4, g["feat"], g["titel"])
    st["gezeigt"] = {k: v for k, v in gz.items() if v["tage"] and v["tage"][-1] >= (TODAY - timedelta(days=30)).isoformat()}
    # Umsetzungsquote je Merkmal (gleitend über alle bisher entschiedenen Themen)
    q = st.get("quote", {})
    erledigt = st.setdefault("entschieden", {})
    for eid, (k, feat) in ausgang.items():
        if k == "keine Zeit":
            erledigt.pop(eid, None); continue
        erledigt[eid] = {"k": k, "feat": [f for f in feat if re.match(r"(fmt|comp|typ):", f)], "t": int(time.time())}
    q = defaultdict(lambda: [0, 0])
    for v in erledigt.values():
        for f in v["feat"]:
            q[f][0 if v["k"] == "erschienen" else 1] += 1
    st["quote"] = {f: {"erschienen": a, "nicht": b, "quote": round(a / (a + b), 2)} for f, (a, b) in sorted(q.items()) if a + b >= 3}
    os.makedirs(os.path.dirname(UMSETZUNG), exist_ok=True)
    json.dump(st, open(UMSETZUNG, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    if neu:
        json.dump(fb, open(feedback.PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    return neu, st["quote"]


# ---------------------------------------------------------------- Saison-Fahrplan (wiederkehrende Serien)
SAISON = os.path.join(HERE, ".cache", "saison.json")
ANKER_NAME = {"nba_start": "NBA-Saisonstart", "nba_mitte": "Hälfte der NBA-Hauptrunde", "nba_ende": "Ende der NBA-Hauptrunde", "play_in": "Play-In",
              "playoffs": "Playoff-Start", "finals_ende": "Ende der Finals", "ncaa_turnier": "Start March Madness", "ncaa_ende": "NCAA-Finale",
              "nba_cup_halbfinale": "NBA-Cup-Halbfinals", "montag": "Wochenstart", "nba_cup_finale": "NBA-Cup-Finale", "weihnachten": "Christmas Games",
              "trade_deadline": "Trade-Deadline", "all_star": "All-Star Game", "bbl_pokal_ff": "Pokal-Final-Four", "el_ff": "EuroLeague Final Four",
              "draft": "NBA-Draft", "free_agency": "Start Free Agency", "bbl_start": "BBL-Saisonstart", "el_start": "EuroLeague-Start", "dbb_turnier": "DBB-Turnier"}
SONDER = {}  # Datum -> Spielplan-Hinweis (z. B. „NBA Paris Game“)


def _espn_types(liga, jahr):
    url = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/%s/seasons/%d/types?lang=en" % (liga, jahr)
    get = lambda u: json.load(urllib.request.urlopen(urllib.request.Request(u.replace("http:", "https:"), headers={"User-Agent": "Mozilla/5.0"}), timeout=20))
    return {t["name"]: (t["startDate"][:10], t["endDate"][:10]) for t in (get(it["$ref"]) for it in get(url).get("items", []))}


def saison_anker(cfg, games):
    """Offizielle Ankerdaten: ESPN-Saisonkalender (NBA, NCAA), Sondertermine aus dem Spielplan, Rest aus config „fahrplan“ (Feld anker)."""
    cache = load(SAISON, {})
    if cache.get("t", 0) < time.time() - 7 * 86400:
        try:
            a = {}
            for jahr in (TODAY.year, TODAY.year + 1):
                nba, ncaa = _espn_types("nba", jahr), _espn_types("mens-college-basketball", jahr)
                if "Regular Season" in nba:
                    s0, s1 = nba["Regular Season"]
                    mitte = date.fromisoformat(s0) + (date.fromisoformat(s1) - date.fromisoformat(s0)) / 2
                    # ESPN-Enddaten sind exklusiv (07:00 UTC des Folgetags) -> einen Tag abziehen
                    minus = lambda d: (date.fromisoformat(d) - timedelta(days=1)).isoformat()
                    a.update({"nba_start": a.get("nba_start", []) + [s0], "nba_mitte": a.get("nba_mitte", []) + [mitte.isoformat()],
                              "nba_ende": a.get("nba_ende", []) + [minus(s1)]})
                    if "Play-In Season" in nba:
                        a.setdefault("play_in", []).append(nba["Play-In Season"][0])
                    if "Postseason" in nba:
                        a.setdefault("playoffs", []).append(nba["Postseason"][0]); a.setdefault("finals_ende", []).append(minus(nba["Postseason"][1]))
                if "Postseason" in ncaa:
                    a.setdefault("ncaa_turnier", []).append(ncaa["Postseason"][0]); a.setdefault("ncaa_ende", []).append(minus(ncaa["Postseason"][1]))
            cache = {"t": time.time(), "anker": {k: sorted(set(v)) for k, v in a.items()}}
            json.dump(cache, open(SAISON, "w", encoding="utf-8"))
        except Exception as e:
            print("Themenplan: Saisonkalender nicht erreichbar:", str(e)[:80])
    anker = {k: list(v) for k, v in cache.get("anker", {}).items()}
    for d, gs in games.items():
        for g in gs:
            if g.get("comp") != "NBA":
                continue
            note = g.get("note") or ""
            if re.search(r"cup.*(semi|halb)", note, re.I):
                anker.setdefault("nba_cup_halbfinale", []).append(d)
            elif re.search(r"cup.*(championship|final)", note, re.I):
                anker.setdefault("nba_cup_finale", []).append(d)
            elif re.search(r"\b(paris|london|berlin|manchester|mexico|europe)\b.*game", note, re.I):
                anker.setdefault("nba_ausland", []).append(d)
                SONDER[d] = note
            if d[5:] == "12-25":
                anker.setdefault("weihnachten", []).append(d)
    for f in cfg.get("fahrplan", []) + cfg.get("termine", []):
        if f.get("anker"):
            anker.setdefault(f["anker"], []).append(f["datum"])
    return {k: sorted(set(v)) for k, v in anker.items()}


def serien(cfg, days, games):
    """Vorschläge aus den wiederkehrenden Serien (config „serien“), jeweils relativ zum offiziellen Ankerdatum."""
    anker = saison_anker(cfg, games)
    out = defaultdict(list)
    # wöchentlicher Anker „montag“: jeder Montag der NBA-Hauptrunde (z. B. TV-Übersicht auffrischen)
    for a0, a1 in zip(anker.get("nba_start", []), anker.get("nba_ende", [])):
        d0 = max(date.fromisoformat(a0), TODAY - timedelta(days=7))
        while d0 <= min(date.fromisoformat(a1), TODAY + timedelta(days=70)):
            if d0.weekday() == 0:
                anker.setdefault("montag", []).append(d0.isoformat())
            d0 += timedelta(days=1)
    listen = {"nba_teams": sorted(t["name"] for t in load(os.path.join(HERE, ".cache", "teams.json"), {}).get("teams", []) if t["comp"] == "NBA")}
    for sv in cfg.get("serien", []):
        for a in anker.get(sv["anker"], []):
            werte = listen.get(sv["liste"]) or cfg.get(sv["liste"], []) if sv.get("liste") else [None]
            for i, x in enumerate(werte):
                tage = sv["tage"] + i * sv.get("abstand", 1)
                d = (date.fromisoformat(a) + timedelta(days=tage)).isoformat()
                if d not in days:
                    continue
                n = abs(tage)
                rel = "am Tag selbst" if not n else "%d %s %s" % (n, "Tag" if n == 1 else "Tage", "vorher" if tage < 0 else "danach")
                name = SONDER.get(a) or ANKER_NAME.get(sv["anker"], sv["anker"].replace("_", " "))
                titel = sv["titel"].replace("NBA in Europa", SONDER[a]) if a in SONDER else sv["titel"]
                fmt = sv["format"]
                if x is not None:
                    fmt = "Slide" if re.match(r"\s*slide\s*:", x, re.I) else fmt
                    titel = titel.replace("{x}", re.sub(r"^\s*slide\s*:\s*", "", x, flags=re.I))
                auff = bool(sv.get("artikel"))
                warum = ["%s: %s am %s.%s. (%s)%s" % (("Wöchentlich auffrischen" if sv["anker"] == "montag" else "Jährlich auffrischen") if auff else "Wiederkehrende Serie", name, a[8:10], a[5:7], rel,
                                                     "" if sv["anker"] == "montag" else ", Datum offiziell")]
                if sv.get("quelle"):
                    warum.append(sv["quelle"])
                key = re.sub(r"[^a-z0-9]", "", (sv.get("artikel") or "") + (x or sv["titel"]).lower())[:8]
                out[d].append({"id": ("se-%s-%s-%s" % (sv["anker"][:10], a[2:], key))[:40], "typ": "Auffrischen" if auff else "Serie", "format": fmt,
                               "titel": titel + (" (%s)" % sv["artikel"] if auff else ""), "artikel": sv.get("artikel", ""), "warum": warum,
                               "score": 66 if auff else 62,
                               "feat": ["typ:serie", "fmt:" + fmt, "comp:" + sv.get("liga", ""), "serie:" + sv["anker"]] + (["fmt:Slide-Update"] if auff else [])})
    return out, anker


# Deutsche Kurzformen für Übertragungstitel („Übertragung Mailand – Bayern“)
SEO_NAME = {"Milan": "Mailand", "Crvena": "Roter Stern", "Barca": "Barcelona", "Real": "Real Madrid", "Hapoel": "Hapoel Tel Aviv",
            "Maccabi": "Maccabi Tel Aviv", "Berlin": "Alba", "Germany": "Deutschland", "Deutschland": "Deutschland", "Austria": "Österreich",
            "Croatia": "Kroatien", "Serbia": "Serbien", "Slovenia": "Slowenien", "Lithuania": "Litauen", "Latvia": "Lettland", "Poland": "Polen",
            "Czechia": "Tschechien", "Czech Republic": "Tschechien", "Sweden": "Schweden", "Denmark": "Dänemark", "Netherlands": "Niederlande",
            "Belgium": "Belgien", "Spain": "Spanien", "Italy": "Italien", "France": "Frankreich", "Greece": "Griechenland", "Turkey": "Türkei",
            "Israel": "Israel", "Bosnia and Herzegovina": "Bosnien", "Montenegro": "Montenegro", "Georgia": "Georgien", "Finland": "Finnland",
            "Estonia": "Estland", "Hungary": "Ungarn", "Romania": "Rumänien", "Bulgaria": "Bulgarien", "Ukraine": "Ukraine", "Iceland": "Island",
            "Switzerland": "Schweiz", "Portugal": "Portugal", "Great Britain": "Großbritannien", "Slovakia": "Slowakei", "Cyprus": "Zypern",
            "North Macedonia": "Nordmazedonien", "Luxembourg": "Luxemburg", "Ireland": "Irland", "Norway": "Norwegen", "USA": "USA"}

def seo_name(n):
    n = (n or "").strip()
    if n in SEO_NAME:
        return SEO_NAME[n]
    k = kurzname(n)
    return SEO_NAME.get(k.strip(), k.strip())

def seo_titel(home, away):
    return "Übertragung %s – %s" % (seo_name(home), seo_name(away))

def de_name(n):
    """Deutsche Schreibweise für Titel (die Quellen liefern „FC Bayern Munich“)."""
    return re.sub(r"\bMunich\b", "München", n or "")


KURZ = os.path.join(HERE, ".cache", "kurznamen.json")
_KURZ = None
GENERISCH = {"basketball", "baskets", "bb", "fc", "bc", "kk", "sc", "tv", "club", "frauen", "the"}


def kurzname(name):
    """Kurzer Teamname für kompakte Karten: aus NBA/EuroLeague/BBL-Kurzformen, sonst das prägnanteste Wort."""
    global _KURZ
    if _KURZ is None:
        k = load(KURZ, {})
        _KURZ = (k, [(n, t) for n, t in ((n, logo_tokens(n)) for n in k) if t])
    k, idx = _KURZ
    if name in k:
        return k[name]
    b = best_key(name, idx)
    if b and b[0][0] == 1:
        return k[b[1]]
    ws = [w for w in re.split(r"\s+", de_name(name)) if w.lower() not in GENERISCH and len(w) > 2]
    return ws[-1] if ws else name


def spaeter_ideen(cfg, days, alle, ereig, out):
    """Ideen für die Tage ab übermorgen: Vorschauen auf Top-Spiele und Interview-Anfragen mit Vorlauf vor Meilensteinen."""
    heute = TODAY.isoformat()
    ab = (TODAY + timedelta(days=2)).isoformat()
    tab = {r["name"]: r for r in bbl_tabelle()}
    tidx = [(n, t) for n, t in ((n, logo_tokens(n)) for n in tab) if t]
    def platz(n):
        if n in tab:
            return tab[n]["platz"]
        b = best_key(n, tidx)
        return tab[b[1]]["platz"] if b and b[0][0] == 1 else None
    for d in days:
        if d < ab:
            continue
        kand = []
        for g in alle.get(d, []):
            if g.get("ergebnis"):
                continue
            a, b = kurzname(g["home"]), kurzname(g["away"])
            if g["comp"] == "BBL":
                pa, pb = platz(g["home"]), platz(g["away"])
                if pa and pb and pa <= 6 and pb <= 6:
                    kand.append((80, g, "Spitzenspiel: %s (%d.) gegen %s (%d.) – wer setzt sich oben fest?" % (a, pa, b, pb), "BBL, Plätze %d und %d" % (pa, pb)))
            elif g["comp"] == "BBL-Pokal":
                kand.append((78, g, "%s: %s gegen %s – die Vorschau" % (g["note"] if "pokal" in (g.get("note") or "").lower() else "Pokal" + (" (%s)" % g["note"] if g.get("note") else ""), a, b), "BBL-Pokal"))
            elif g["comp"] in ("EuroLeague", "EuroCup") and re.search(DE_KLUBS, g["home"] + " " + g["away"], re.I):
                kand.append((72, g, "Vorschau %s: %s – %s" % (g["comp"], a, b), "%s mit deutschem Klub" % g["comp"]))
            elif g["comp"] in ("Nationalteam", "Nationalteams") and re.search(r"deutschland|germany", g["home"] + g["away"], re.I):
                kand.append((85, g, "DBB-Team gegen %s: Die Vorschau" % (b if re.search(r"deutschland|germany", a, re.I) else a), "Länderspiel"))
        tag = (date.fromisoformat(d) - timedelta(days=1)).isoformat()
        for sc, g, titel, why in sorted(kand, key=lambda k: -k[0])[:2]:
            out[tag if tag >= ab else d].append({"id": ("pv-" + g["key"])[:40], "typ": "Vorschau", "format": "Analyse", "titel": titel,
                                                  "warum": ["%s am %s%s" % (why, date.fromisoformat(d).strftime("%d.%m."), ", " + g["zeit"] + " Uhr" if g.get("zeit") else "")],
                                                  "score": sc, "link": g.get("link", ""),
                                                  "feat": ["typ:team", "fmt:Analyse", "comp:" + g["comp"], "anlass:vorschau"]})
    # Interviews brauchen ~10 Tage Vorlauf: Meilensteine deutscher Spieler als Anfrage-Erinnerung
    for x in (ereig or {}).get("ereignisse", []):
        f = x.get("feat") or []
        if x.get("typ") != "Meilenstein" or "deutsch" not in f or not x.get("datum") or x["datum"] < heute:
            continue
        sp = next((v[8:] for v in f if v.startswith("spieler:")), "")
        tag = max(heute, (date.fromisoformat(x["datum"]) - timedelta(days=10)).isoformat())
        if tag in days and sp:
            out[tag].append({"id": ("iv-" + x["id"])[:40], "typ": "Interview-Vorlauf", "format": "Interview",
                             "titel": "Interview anfragen: %s – %s (%s)" % (sp, x["titel"].replace(sp, "").strip(" :–-") or "Meilenstein", date.fromisoformat(x["datum"]).strftime("%d.%m.")),
                             "warum": ["Anfrage jetzt: Meilenstein am %s (%s)" % (date.fromisoformat(x["datum"]).strftime("%d.%m."), x["titel"]), x.get("detail", "")[:80]],
                             "score": 74, "feat": ["typ:person", "fmt:Interview", "ger:" + sp, "anlass:meilenstein"]})


VTITEL = os.path.join(HERE, ".cache", "vorlauf_titel.json")
VSYS = ("Du bist Sportredakteur bei basketball-world.news. Formuliere für jeden Spieltags-Vorschlag eine konkrete, journalistische "
        "Arbeits-Headline auf Deutsch (höchstens 90 Zeichen, kein Clickbait, keine erfundenen Zahlen) und einen Satz Aufhänger. "
        "Nutze nur die mitgelieferten Fakten und aktuellen Meldungen; ohne Meldung: ein nachvollziehbarer Blickwinkel auf Rolle, Form oder Duell.")
VSCHEMA = {"type": "object", "properties": {"themen": {"type": "array", "items": {"type": "object", "properties": {
    "id": {"type": "string"}, "headline": {"type": "string"}, "aufhaenger": {"type": "string"}}, "required": ["id", "headline", "aufhaenger"],
    "additionalProperties": False}}}, "required": ["themen"], "additionalProperties": False}


COMP_WORT = [(r"pokal", "Pokal"), (r"euroleague", "EuroLeague"), (r"eurocup", "EuroCup"), (r"\bnba\b", "NBA"), (r"\bncaa|college", "NCAA"),
             (r"\bbbl\b|bundesliga", "BBL"), (r"champions league|\bbcl\b", "BCL"), (r"europe cup|\bfec\b", "FEC"), (r"playoff", "Playoff"), (r"länderspiel|nationalteam|dbb", "Nationalteam")]


def titel_ok(h, ctx, meldungen):
    """Faktencheck für KI-Arbeitstitel: Wettbewerb, Zahlen und Spielort müssen zu Spielplan und Meldungen passen."""
    hl = h.lower()
    basis = " ".join([ctx.get("wettbewerb", ""), ctx.get("runde", "")]).lower()
    quellen = (basis + " " + " ".join(meldungen)).lower()
    for rx, name in COMP_WORT:
        if re.search(rx, hl) and not re.search(rx, quellen) and not (name == "BBL" and "bbl" in basis):
            return "Wettbewerb „%s“ passt nicht zum Spiel (%s)" % (name, ctx.get("wettbewerb"))
    for z in re.findall(r"\d+", h):
        if z not in quellen and z not in ctx.get("wann", ""):
            return "Zahl %s steht in keiner Quelle" % z
    m = re.search(r"\b(?:in|bei)\s+([A-ZÄÖÜ][\wäöüß-]+)", h)
    if m and ctx.get("heim") and ctx.get("gast"):
        ort = m.group(1).lower()[:4]
        if ort and ort == ctx["gast"].lower()[:4] and ort != ctx["heim"].lower()[:4]:
            return "Spielort falsch: %s spielt auswärts in %s" % (ctx["gast"], ctx["heim"])
    return ""


def vorlauf_titel(out, feed):
    """Vorlauf-Vorschläge bekommen eine echte Arbeits-Headline (Claude, zwischengespeichert je Vorschlag)."""
    cache = load(VTITEL, {})
    xs = sorted((x for xs in out.values() for x in xs if x.get("_ctx")), key=lambda x: -x["score"])
    neu = [x for x in xs if x["id"] not in cache][:12]
    if neu:
        try:
            import llm
            if llm.available():
                items = feed.get("items", [])
                payload = []
                for x in neu:
                    ln = x["_ctx"]["spieler"].split()[-1].lower()
                    payload.append(dict(x["_ctx"], id=x["id"], meldungen=[i["title"] for i in items if ln in i.get("title", "").lower()][:3]))
                res = llm.ask_json(VSYS, json.dumps(payload, ensure_ascii=False), VSCHEMA)
                mld = {x["id"]: x["meldungen"] for x in payload}
                for r in res.get("themen", []):
                    if r.get("headline"):
                        cache[r["id"]] = {"headline": r["headline"][:120], "aufhaenger": r.get("aufhaenger", "")[:200], "meldungen": mld.get(r["id"], [])}
                os.makedirs(os.path.dirname(VTITEL), exist_ok=True)
                json.dump(cache, open(VTITEL, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception as e:
            print("Vorlauf-Titel ohne Claude:", str(e)[:100])
    for x in xs:
        c = cache.get(x["id"])
        if c:
            fehler = titel_ok(c["headline"], x["_ctx"], c.get("meldungen", []))
            if fehler:  # Vorlage bleibt stehen, der Grund wandert in die Begründung
                print("KI-Titel verworfen:", c["headline"][:60], "–", fehler)
                x["warum"] = x["warum"] + ["KI-Titel verworfen: " + fehler]
            else:
                x["titel"], x["blickwinkel"], x["ki_titel"] = c["headline"], c.get("aufhaenger", ""), True
        x.pop("_ctx", None)


def belege(out, feed):
    """Jeder Vorschlag bekommt nach Möglichkeit einen Link zum Einstieg in die Recherche (Spiel oder aktuelle Meldung)."""
    items = sorted(feed.get("items", []), key=lambda i: i.get("time", ""), reverse=True)
    for xs in out.values():
        for x in xs:
            if x.get("link"):
                continue
            terms = [f.split(":", 1)[1] for f in x.get("feat", []) if f.startswith(("ger:", "team:", "spieler:"))]
            terms = [t.split()[-1].lower() for t in terms if t] or [w.lower() for w in re.findall(r"\b[A-ZÄÖÜ][\wäöüß-]{4,}", x.get("titel", ""))[:3]]
            hit = next((i for i in items for t in terms if t and t in i.get("title", "").lower()), None)
            if hit:
                x["link"] = hit.get("link", "")


def suggestions(cfg, days, games, feed, ereig, themen, L):
    out = defaultdict(list)
    alle = dict(games)
    for d, gs in past_games(feed).items():
        alle.setdefault(d, gs)
    # Nachdreh nur für Bayern, Orlando, DBB und außergewöhnliche Spiele (config „nachdreh“).
    # Späte Spiele (Anwurf ab 18 Uhr deutscher Zeit) bekommen den Nachdreh am Folgetag, frühere und die NBA-Nacht am selben Tag.
    nd = cfg.get("nachdreh", {})
    nd_re, nd_comp, nd_min, nd_ab = nd.get("teams", r"bayern|m(ü|ue|u)nchen|munich|orlando|magic"), nd.get("wettbewerbe", ["Nationalteam"]), nd.get("ab_score", 90), nd.get("spaet_ab", "18:00")
    def nd_ok(g):
        return bool(re.search(nd_re, g["home"] + " " + g["away"], re.I)) or g["comp"] in nd_comp or g["score"] >= nd_min
    for d in days:
        prev = (date.fromisoformat(d) - timedelta(days=1)).isoformat()
        kand = [g for g in alle.get(prev, []) if (g.get("zeit") or "99:99") >= nd_ab] + [g for g in alle.get(d, []) if (g.get("zeit") or "99:99") < nd_ab]
        for g in sorted(kand, key=lambda g: -g["score"]):
            if not nd_ok(g):
                continue
            am = "Vortag" if g in alle.get(prev, []) else "heute %s Uhr" % g.get("zeit", "")
            out[d].append({"id": ("nd-" + g["key"])[:40], "typ": "Nachdreh", "format": "Nachdreh", "titel": "Nachdreh: %s – %s" % (de_name(g["home"]), de_name(g["away"])),
                           "warum": ["Spiel %s (%s %s)" % (am, g["comp"], g.get("ergebnis") or g["zeit"])] + (["Deutsche: " + ", ".join(g["deutsche"][:3])] if g["deutsche"] else []),
                           "score": min(95, 40 + g["score"] // 2), "link": g.get("link", ""), "kurz": "%s – %s" % (kurzname(g["home"]), kurzname(g["away"])), "feat": ["typ:nachdreh", "fmt:Nachdreh", "comp:" + g["comp"]] + ["ger:" + n for n in g["deutsche"][:3]]})
    # SEO am Spieltag: „Übertragung Mailand – Bayern“ zu jedem EuroLeague-Spiel eines deutschen Klubs und zum Nationalteam (in der Redaktion Routine, ~220-mal im Plan)
    for d in days:
        for g in alle.get(d, []):
            rt = cfg.get("routine", {})
            el = g["comp"] == "EuroLeague" and re.search(DE_KLUBS, g["home"] + " " + g["away"], re.I)
            fix = g["comp"] in rt.get("wettbewerbe", ["Nationalteam"])   # Bayern in BBL/Pokal: keine Übertragungsartikel
            if g.get("ergebnis") or not (el or fix):
                continue
            klub = next((t for t in (g["home"], g["away"]) if re.search(DE_KLUBS + "|deutschland|germany", t, re.I)), g["home"])
            out[d].append({"id": ("seo-" + g["key"])[:40], "typ": "SEO", "format": "SEO", "titel": seo_titel(g["home"], g["away"]),
                           "warum": ["%s-Spiel mit %s%s" % (g["comp"], de_name(klub), ", " + g["zeit"] + " Uhr" if g.get("zeit") else ""), "Routine: Übertragungsartikel zu EuroLeague-Spielen deutscher Klubs und zum Nationalteam"],
                           "score": 72, "link": g.get("link", ""), "kurz": "%s – %s" % (kurzname(g["home"]), kurzname(g["away"])), "feat": ["typ:seo", "fmt:SEO", "comp:" + g["comp"], "team:" + klub]})
    # Vorlauf-Storys: Deutsche vor ihrem Spiel (Nachtspiele schon am Vortag), je Spieler höchstens einmal in 4 Tagen
    prom = cfg.get("results", {}).get("german_players", {})
    own = load(os.path.join(HERE, "data", "themen_state.json"), {}).get("eigene", [])
    cand = []
    for d in sorted(alle):
        for g in alle.get(d, []):
            if g.get("ergebnis") or not g["deutsche"]:
                continue
            tag = (date.fromisoformat(d) - timedelta(days=1)).isoformat() if g.get("zeit") and g["zeit"] < "07:00" else d
            if tag not in days or tag < TODAY.isoformat():
                continue
            p = max(g["deutsche"], key=lambda p: prom.get(p, 0.3))  # je Spiel der prominenteste Deutsche
            w = prom.get(p, 0.3)
            if w < 0.45 and g["comp"] not in ("NBA", "EuroLeague", "Nationalteam"):
                continue
            ln = p.split()[-1].lower()
            if any(ln in h.get("title", "").lower() and abs((date.fromisoformat(h["datum"][:10]) - date.fromisoformat(tag)).days) <= 2 for h in own):
                continue  # gerade erst über ihn geschrieben
            when = "heute Nacht %s Uhr" % g["zeit"] if tag != d else ("heute %s Uhr" % g["zeit"] if g.get("zeit") else "heute")
            sc = min(90, 35 + g["score"] // 3 + round(w * 20))
            if sc < 70:
                continue  # schwache Fälle (z. B. unbedeutende College-Spiele) gar nicht erst vorschlagen
            seite = (g.get("de_seite") or [None])[0] if len(g.get("de_seite") or []) == 1 else None
            team, gegner = (kurzname(g[seite]), kurzname(g["away" if seite == "home" else "home"])) if seite else ("", "")
            cand.append((tag, p, {"id": ("vs-%s-%s" % (re.sub(r"[^a-z]", "", p.lower())[:14], g["key"]))[:40], "typ": "Vorlauf", "format": "Feature",
                                  "titel": ("%s gegen %s: %s im Fokus" % (team, gegner, p)) if seite else "%s vor %s – %s" % (p, de_name(g["home"]), de_name(g["away"])),
                                  "arbeitstitel": "%s vor %s – %s" % (p, de_name(g["home"]), de_name(g["away"])),
                                  "warum": ["Spiel %s (%s)" % (when, g["comp"]), "Story am Spieltag statt nur Nachdreh danach"],
                                  "score": sc, "link": g.get("link", ""),
                                  "_ctx": {"spieler": p, "team": team, "gegner": gegner, "spiel": "%s – %s" % (de_name(g["home"]), de_name(g["away"])),
                                           "wettbewerb": g["comp"], "runde": g.get("note", ""), "wann": when,
                                           "heim": kurzname(g["home"]), "gast": kurzname(g["away"])},
                                  "feat": ["typ:person", "fmt:Story", "ger:" + p, "comp:" + g["comp"], "anlass:spiel"]}))
    seen = defaultdict(list)
    adj = lambda x: x["score"] + (L.adjust(x["feat"], x["titel"])[0] if L else 0)  # Auswahl schon mit dem Gelernten
    for tag, p, x in sorted(cand, key=lambda c: -adj(c[2])):
        if sum(1 for y in out[tag] if y["typ"] == "Vorlauf") >= 3 or any(abs((date.fromisoformat(tag) - date.fromisoformat(t2)).days) < 7 for t2 in seen[p]):
            continue  # höchstens drei je Tag, je Spieler höchstens einmal in 7 Tagen
        seen[p].append(tag)
        out[tag].append(x)
    ser, _ = serien(cfg, days, games)
    for d, xs in ser.items():
        out[d].extend(xs)
    today = TODAY.isoformat()
    for t in themen.get("themen", []):
        d = t.get("faellig") if t.get("faellig") and t["faellig"] >= today else today
        if d not in days:
            continue
        fmt = {"Slide-Update": "Slide"}.get(t["format"], t["format"])
        out[d].append({"id": t["id"], "typ": "KI-Thema", "format": fmt, "titel": t.get("headline") or t["titel"], "arbeitstitel": t["titel"],
                       "warum": t["warum"], "blickwinkel": t.get("blickwinkel"), "parts": t["parts"], "score": t["score"], "feat": t["feat"]})
    # Wochenende: in der Regel nur eine Slide pro Tag -> je Wochenendtag zwei Slide-Kandidaten aus den KI-Themen
    sl = [t for t in sorted(themen.get("themen", []), key=lambda t: -t["score"]) if t["format"] in ("Slide", "Slide-Update")]
    wk = [d for d in days if date.fromisoformat(d).weekday() >= 5]
    for i, d in enumerate(wk):
        for t in sl[2 * i:2 * i + 2] or sl[:2]:
            out[d] = [x for x in out[d] if x["id"] != t["id"]]
            out[d].append({"id": t["id"], "typ": "Wochenend-Slide", "format": "Slide", "titel": t.get("headline") or t["titel"], "arbeitstitel": t["titel"],
                           "warum": ["Wochenende: in der Regel eine Slide pro Tag"] + t["warum"][:2], "parts": t["parts"], "score": t["score"] + 10, "feat": t["feat"]})
    spaeter_ideen(cfg, days, alle, ereig, out)
    vorlauf_titel(out, feed)
    belege(out, feed)
    try:  # Brücke News → Themenplan: Spieler/Teams, die gerade in gut bewerteten News stehen, heben passende Vorschläge an
        import bruecke
        ns = bruecke.namen(feed)
        heiss = bruecke.hitze(feed, ns)
    except Exception as e:
        print("Brücke News → Themen fehlgeschlagen:", str(e)[:80])
        ns, heiss = set(), {}
    anker = saison_anker(cfg, games)
    for d in out:
        ctx = kontext(d, alle, anker)
        for s in out[d]:
            alt = set(s.get("feat") or [])
            s["feat"] = mit_kontext(s.get("feat"), ctx)
            if L and s["typ"] not in ("KI-Thema", "Wochenend-Slide"):  # KI-Themen sind schon in themen.py angepasst
                pts, why = L.adjust(lernbar(s["feat"]), s["titel"])
                s["score"] = max(0, min(99, round(s["score"] + pts)))
            elif L:  # KI-Themen: nur der Tageskontext (Wochenende, Saisonphase …) kommt hier noch dazu
                pts, why = L.adjust(lernbar([f for f in s["feat"] if f not in alt]), "")
                s["score"] = max(0, min(99, round(s["score"] + pts)))
            if heiss and s["typ"] not in ("SEO", "Nachdreh"):
                ks = (bruecke.woerter(s["titel"]) | {bruecke._key(str(f).split(":", 1)[1].split()[-1]) for f in s.get("feat", []) if re.match(r"(ger|team|spieler|star):", str(f))}) & set(heiss)
                if ks:
                    k = max(ks, key=lambda k: heiss[k][0])
                    pts = min(8, round(8 * sum(heiss[x][0] for x in ks)))
                    if pts:
                        s["score"] = max(0, min(99, s["score"] + pts))
                        s["warum"] = s.get("warum", []) + ["Gerade in den News (+%d): „%s“" % (pts, heiss[k][1][:90])]
                        s["feat"] = s.get("feat", []) + ["news:heiss"]
            if L:
                s["mark"] = L.mark(s["id"])
                s["gelernt"] = lern_info(L, s)
        out[d].sort(key=lambda s: -s["score"])
    return out


DE_KLUBS = r"bayern|m(ü|ue|u)nchen|munich|alba|\bulm\b|bonn|ludwigsburg|oldenburg|w(ü|ue|u)rzburg|bamberg|chemnitz|niners|rostock|seawolves|g(ö|oe|o)ttingen|braunschweig|" \
           r"hamburg|towers|heidelberg|vechta|rasta|trier|gladiators|wei(ß|ss)enfels|\bmbc\b|frankfurt|skyliners|bayreuth|jena|hagen|crailsheim|giessen|gießen"
EUROPA = ("EuroLeague", "EuroCup", "Champions League", "FIBA Europe Cup")


GRUPPEN = [("NBA", ("NBA",)), ("BBL", ("BBL", "BBL-Pokal")), ("Nationalteam", ("Nationalteam", "Nationalteams")),
           ("Europapokal", EUROPA), ("Frauen", ("DBBL", "WNBA")), ("NCAA", ("NCAA",))]


def nba_relevanz(cfg, db, games=None):
    """Welche NBA-Teams gerade ziehen – laufend neu berechnet statt fester Liste:
    aktuelle Teams der Deutschen (letztes Spiel, wechselt also mit jedem Trade), eigene Artikel der letzten 60 Tage
    und eingetragene Themen (beides mit Zerfall: was vor zwei Monaten lief, zählt kaum noch)."""
    import math
    teams = [x for x in load(os.path.join(HERE, ".cache", "teams.json"), {}).get("teams", []) if x["comp"] == "NBA"]
    st = load(TSTATE, {})
    prom = cfg.get("results", {}).get("german_players", {})
    pts, why = defaultdict(float), defaultdict(list)
    full = {t["name"]: t["kurz"] for t in teams}
    cur = {}
    for name, gs in st.get("spiele", {}).items():
        nba = sorted((v for v in gs.values() if v.get("comp") == "NBA" and v.get("team")), key=lambda v: v["datum"])
        if nba and (TODAY - date.fromisoformat(nba[-1]["datum"])).days <= 30:
            cur[name] = full.get(nba[-1]["team"], nba[-1]["team"].split()[-1])
    # dazu die kommenden Spiele: das Team, das bei einem Deutschen in allen Partien vorkommt, ist sein aktuelles
    seen = defaultdict(lambda: defaultdict(int))
    for gs in (games or {}).values():
        for g in gs:
            if g.get("comp") == "NBA":
                for n in g.get("deutsche", []):
                    for side in ("home", "away"):
                        seen[n][full.get(g.get(side), (g.get(side) or "").split()[-1])] += 1
    for n, c in seen.items():
        k, m = max(c.items(), key=lambda kv: kv[1])
        if m >= 2 and list(c.values()).count(m) == 1:
            cur[n] = k
    for name, k in cur.items():
        pts[k] += 40 + 40 * prom.get(name, 0.3)
        why[k].append(name)
    rx = {t["kurz"]: re.compile(r"\b(%s)\b" % "|".join(re.escape(x) for x in [t["kurz"]] + (["Blazers"] if t["kurz"] == "Trail Blazers" else [])), re.I) for t in teams}
    hits = defaultdict(int)
    texte = [(h["datum"][:10], h.get("title", "")) for h in st.get("eigene", [])] + \
            [(e.get("datum", ""), e.get("titel", "")) for e in db.get("eintraege", {}).values() if not e.get("geloescht")]
    for d, title in texte:
        try:
            age = abs((TODAY - date.fromisoformat(d)).days)
        except ValueError:
            continue
        if age > 60:
            continue
        for k, r in rx.items():
            if r.search(title):
                pts[k] += 6 * math.exp(-age / 30)
                hits[k] += 1
    for k, n in hits.items():
        why[k].append("%d× im Plan/in Artikeln" % n)
    return {k: {"punkte": round(v, 1), "warum": why[k]} for k, v in sorted(pts.items(), key=lambda kv: -kv[1])}


def nba_top(cfg, db, games=None):
    """NBA-Teams, die ein Spiel zum Topspiel machen: die aktuell relevantesten (nba_relevanz, höchstens acht mit
    nennenswerter Punktzahl) und die acht bilanzbesten Teams."""
    rel = nba_relevanz(cfg, db, games)
    zug = {k: v["punkte"] for k, v in list(rel.items())[:8] if v["punkte"] >= 12}
    try:
        t = [x for x in json.load(open(os.path.join(HERE, ".cache", "teams.json"), encoding="utf-8"))["teams"] if x["comp"] == "NBA"]
        best = {x["kurz"] for x in sorted(t, key=lambda x: -(x["w"] / max(1, x["w"] + x["l"])))[:8]}
    except Exception:
        best = set()
    return zug, best, {k: rel[k] for k in zug}


def wichtig(g, top):
    """Gruppe (Reihenfolge der Termine), deutsche Klubs und ob das Spiel hervorgehoben wird."""
    comp = g["comp"]
    g["gruppe"] = next((n for n, cs in GRUPPEN if comp in cs or (n == "Europapokal" and comp.startswith("Champions"))), "Weitere")
    g["de_klub"] = [side for side in ("home", "away") if re.search(DE_KLUBS, g.get(side) or "", re.I)]
    if g["gruppe"] in ("BBL", "Nationalteam"):
        return True
    if g["gruppe"] == "Europapokal":
        return bool(g["de_klub"]) or (comp == "EuroLeague" and bool(g.get("deutsche")))
    if comp == "NBA":
        zug, best = top[0], top[1]
        nick = lambda n: ("Trail Blazers" if n.endswith("Blazers") else n.split()[-1]) if n else ""
        ts = {nick(g.get("home")), nick(g.get("away"))}
        cup = bool(re.search(r"cup|final|playoff", g.get("note") or "", re.I))
        g["rang"] = round((100 if g.get("deutsche") else 0) + 60 * cup + sum(min(60, zug.get(t, 0)) for t in ts) + 15 * len(ts & best) + g.get("score", 0))
        return bool(g.get("deutsche")) or bool(ts & set(zug)) or len(ts & best) == 2 or cup
    return False


# ---------------------------------------------------------------- Wochenziel
ZIEL_EL = r"euroleague|\bel\b|\b(" + "|".join(EL_TEAMS) + r")\b"
ZIEL_TEXT = ("Nachdreh", "SEO", "Slide")


def ziel(e, feat=()):
    """Zählt ein Eintrag fürs Wochenziel? „bbl“ = BBL-Exklusiv, „el“ = EuroLeague-Story (keine Nachdrehs, SEO, Slides)."""
    if e.get("format") in ZIEL_TEXT:
        return None
    t = e.get("titel", "").lower()
    if "comp:EuroLeague" in feat or re.search(ZIEL_EL, t):
        return "el"
    if "comp:BBL" in feat or re.search(r"\bbbl\b|" + DE_KLUBS, t, re.I):
        return "bbl"
    return None


TABELLE = os.path.join(HERE, ".cache", "bbl_tabelle.json")


def bbl_tabelle():
    """BBL-Tabelle: offiziell von easycredit-bbl.de, sonst aus basketball-world.news (alle 6 Stunden neu)."""
    c = load(TABELLE, {})
    if c.get("t", 0) > time.time() - 6 * 3600 and c.get("v") == 2:
        return c.get("rows", [])
    try:
        from sources import bbl
        rows = bbl.standings()
        if len(rows) >= 10:
            json.dump({"t": time.time(), "v": 2, "rows": rows}, open(TABELLE, "w", encoding="utf-8"), ensure_ascii=False)
            return rows
    except Exception as e:
        print("Offizielle BBL-Tabelle nicht lesbar:", str(e)[:80])
    try:
        import results
        h = results.get("https://www.basketball-world.news/tabelle/bbl", as_json=False)
        body = re.sub(r"<script.*?</script>", "", h.split("<body", 1)[-1], flags=re.S)
        txt = re.sub(r"\|+", "|", re.sub(r"<[^>]+>", "|", body))
        rows = [{"platz": int(r[0]), "kurz": r[1], "name": r[2], "sp": int(r[3]), "s": int(r[4]), "n": int(r[5]), "diff": int(r[8])}
                for r in re.findall(r"\|(\d{1,2})\|([^|]{2,30})\|([^|]{3,60})\|(\d{1,2})\|(\d{1,2})\|(\d{1,2})\|(\d+):(\d+)\|(-?\d+)\|(\d+)", txt)]
        rows = rows[:18]
        if len(rows) >= 10:
            json.dump({"t": time.time(), "v": 2, "rows": rows}, open(TABELLE, "w", encoding="utf-8"), ensure_ascii=False)
            return rows
    except Exception as e:
        print("BBL-Tabelle nicht lesbar:", str(e)[:80])
        json.dump({"t": time.time() - 4 * 3600, "v": 2, "rows": c.get("rows", [])}, open(TABELLE, "w", encoding="utf-8"), ensure_ascii=False)  # erst in 2 Std. wieder versuchen
    return c.get("rows", [])


def bbl_ideen(cfg):
    """Analyse-Ideen aus der BBL-Tabelle: Überraschungsteams oben, Favoriten in der Krise, Bilanz vs. Korbdifferenz, Abstiegskampf."""
    rows = bbl_tabelle()
    if not rows:
        return []
    fav = cfg.get("routine", {}).get("bbl_favoriten", "bayern|alba|ulm|bonn|ludwigsburg|chemnitz")
    slug = lambda n: re.sub(r"[^a-z]", "", n.lower())[:16]
    out = []
    def add(art, r, titel, warum, score):
        out.append({"id": ("bt-%s-%s" % (art, slug(r["name"])))[:40], "typ": "BBL-Tabelle", "format": "Analyse", "titel": titel, "warum": [warum],
                    "score": score, "feat": ["typ:team", "fmt:Analyse", "comp:BBL", "team:" + r["name"], "idee:tabelle"]})
    bil = lambda r: "%d-%d, Korbdifferenz %+d" % (r["s"], r["n"], r["diff"])
    for r in rows:
        if r["platz"] <= 4 and not re.search(fav, r["name"], re.I):
            add("hoch", r, "%s auf Platz %d: Was hinter dem Höhenflug steckt" % (r["name"], r["platz"]), "BBL-Tabelle: Platz %d (%s)" % (r["platz"], bil(r)), 76)
        if r["platz"] >= 10 and re.search(fav, r["name"], re.I):
            add("krise", r, "%s nur auf Platz %d: Was läuft schief?" % (r["name"], r["platz"]), "BBL-Tabelle: Platz %d (%s)" % (r["platz"], bil(r)), 78)
        if r["diff"] >= 10 and r["s"] < r["n"]:
            add("pech", r, "%s: Besser als die Bilanz?" % r["name"], "Negative Bilanz, aber Korbdifferenz %+d" % r["diff"], 70)
        se = re.match(r"([WL])(\d+)", r.get("serie") or "")
        if se and int(se.group(2)) >= 4:
            n = int(se.group(2))
            if se.group(1) == "W" and (r["platz"] >= 5 or n >= 7):
                add("serie", r, "%s: %d Siege in Folge – wie gut ist das wirklich?" % (r["name"], n), "BBL-Serie: %d Siege am Stück (Platz %d)" % (n, r["platz"]), 74)
            elif se.group(1) == "L":
                add("serie", r, "%s: %d Niederlagen in Folge – was jetzt?" % (r["name"], n), "BBL-Serie: %d Niederlagen am Stück (Platz %d)" % (n, r["platz"]), 74)
        if r["diff"] <= -25 and r["s"] > r["n"]:
            add("glueck", r, "%s: Glücklicher als die Bilanz zeigt?" % r["name"], "Positive Bilanz trotz Korbdifferenz %+d" % r["diff"], 70)
    a, b = rows[-2], rows[-1]
    out.append({"id": "bt-abstieg-%s" % slug(b["name"]), "typ": "BBL-Tabelle", "format": "Feature", "titel": "Abstiegskampf: %s und %s unter Druck" % (a["name"], b["name"]),
                "warum": ["BBL-Tabelle: %s %s, %s %s" % (a["name"], bil(a), b["name"], bil(b))], "score": 68,
                "feat": ["typ:team", "fmt:Feature", "comp:BBL", "idee:tabelle"]})
    return out


def tagesziele(cfg, d, games):
    """Redaktionsziele je Tag: täglich eine Slide; Mo–Fr ein NBA-Thema, an NBA-spielfreien Werktagen (US-Spieltag) zwei;
    BBL-Thema an den bbl_tage (Mo/Fr), außer in der Saisonpause (kein BBL-Spiel binnen zehn Tagen davor oder danach)."""
    rt = cfg.get("routine", {})
    dd = date.fromisoformat(d)
    wd = dd.weekday()
    games = games or {}
    z = {"slide": 1}
    if wd < 5:
        # NBA-Spieltag = US-Datum: Spiele mit Anwurf in der deutschen Nacht (vor 12 Uhr) gehören zum Vortag
        morgen = (dd + timedelta(days=1)).isoformat()
        bekannt = any(games.get(k) for k in games if k > d)   # nur werten, wenn der Spielplan so weit reicht
        nba = any(g.get("comp") == "NBA" and (g.get("zeit") or "12:00") >= "12:00" for g in games.get(d, [])) \
            or any(g.get("comp") == "NBA" and (g.get("zeit") or "12:00") < "12:00" for g in games.get(morgen, []))
        z["nba"] = 1 if nba or not bekannt else 2
    if wd in rt.get("bbl_tage", [0, 4]):
        von, bis = (dd - timedelta(days=10)).isoformat(), (dd + timedelta(days=10)).isoformat()
        bbl = [k for k in games if von <= k <= bis and any(g.get("comp") in ("BBL", "BBL-Pokal") for g in games[k])]
        sicht = [k for k in games if k >= bis]   # Spielplan reicht nicht bis zum Ende des Fensters: keine Pause annehmen
        if bbl or not sicht:
            z["bbl"] = 1
    return z


def routine(cfg, vor, themen=None, games=None, alle_sp=None):
    """Artikel, die wir immer machen, wandern als feste Vorschläge in die Tagesliste (Feld „fest“ je Tag):
    SEO zu Spielen von Bayern/DBB (und deutschen EuroLeague-Klubs), Nachdreh nach Bayern in der EuroLeague und nach DBB-Spielen,
    BBL-Thema am Montag und Freitag, die tägliche Slide und Mo–Fr ein NBA-Thema. Gibt es kein passendes Thema, steht ein Platzhalter da.
    Der Rest bleibt unten (höchstens 8, die Seite zeigt 5)."""
    rt = cfg.get("routine", {})
    tre = rt.get("teams", r"bayern|m(ü|ue|u)nchen|munich")
    comp = lambda s: next((f[5:] for f in s.get("feat", []) if f.startswith("comp:")), "")
    # Ideen-Pool für den Klick auf einen Routine-Vorschlag: alle Vorschläge der nächsten zwei Wochen plus Radar-Themen
    pool, seen = [], set()
    bis = (TODAY + timedelta(days=14)).isoformat()
    for d in sorted(vor):
        for s in vor[d] if d <= bis else []:
            pool.append(dict(s, _d=d))
    for t in (themen or {}).get("themen", []):
        pool.append({"id": t["id"], "typ": "KI-Thema", "format": t["format"], "titel": t.get("headline") or t["titel"], "warum": t.get("warum", [])[:2],
                     "score": t.get("score", 0), "feat": t.get("feat", [])})
    pool += bbl_ideen(cfg)
    pool = [x for x in sorted(pool, key=lambda x: -x.get("score", 0)) if not (x["titel"] in seen or seen.add(x["titel"]))]
    TEXT = ("Feature", "Analyse", "Story", "Porträt", "Interview", "Kommentar")
    passt = {"nba": lambda s: comp(s) == "NBA" and s["format"] in TEXT,
             "nba2": lambda s: comp(s) == "NBA" and s["format"] in TEXT,
             "bbl": lambda s: (comp(s) == "BBL" or not comp(s) and re.search(DE_KLUBS, s["titel"], re.I)) and s["format"] in TEXT,
             "bbl2": lambda s: (comp(s) in ("BBL", "BBL-Pokal") or re.search(DE_KLUBS, s["titel"], re.I)) and s["format"] in TEXT,
             "slide": lambda s: s["format"] in ("Slide", "Slide-Update")}
    def ideen(rolle, ohne, d):
        out, wer = [], set()
        for x in pool:
            if x["id"] == ohne or not passt[rolle](x) or x.get("typ") == "Vorlauf" and x.get("_d") != d:  # Vorlauf-Storys nur am Spieltag
                continue
            p = next((f for f in x.get("feat", []) if f.startswith("ger:")), "")
            if p and p in wer:
                continue
            wer.add(p)
            out.append({"id": x["id"], "titel": x["titel"], "format": fmt_norm(x["format"]) or "Feature", "warum": (x.get("warum") or [""])[:1],
                        "score": x.get("score", 0), "feat": x.get("feat", [])[:12]})
            if len(out) == 4:
                break
        if rolle == "bbl" and not out:
            out = ideen("bbl2", ohne, d)
        if rolle == "bbl" and len(out) < 4:  # Spitzenspiele der nächsten Tage als Vorschau-Idee
            nah = [(k, g) for k in sorted(games or {}) if d <= k <= (date.fromisoformat(d) + timedelta(days=4)).isoformat()
                   for g in games[k] if g.get("comp") in ("BBL", "BBL-Pokal")]
            for k, g in sorted(nah, key=lambda kg: -kg[1].get("score", 0))[:4 - len(out)]:
                out.append({"id": ("bv-" + g["key"])[:40], "titel": "Vorschau: %s – %s" % (de_name(g["home"]), de_name(g["away"])), "format": "Analyse",
                            "warum": ["%s am %s" % (g["comp"], date.fromisoformat(k).strftime("%d.%m."))], "score": g.get("score", 0),
                            "feat": ["typ:team", "fmt:Analyse", "comp:" + g["comp"], "anlass:spiel"]})
        return out
    fest = {}
    for d, xs in vor.items():
        wd = date.fromisoformat(d).weekday()
        fx, used = [], set()
        def take(s, rolle):
            s["fest"] = rolle
            fx.append(s)
            used.add(s["id"])
        for s in xs:
            if s["typ"] == "SEO":
                take(s, "seo")
            elif s["typ"] == "Nachdreh" and (comp(s) == "EuroLeague" and re.search(tre, s["titel"], re.I) or comp(s) in rt.get("wettbewerbe", ["Nationalteam"])):
                take(s, "nachdreh")
        frei = lambda: [s for s in xs if s["id"] not in used and s["format"] not in ("Nachdreh", "SEO")]
        rollen = [("slide", "Slide", "Slide des Tages", lambda s: s["format"] in ("Slide", "Slide-Update"))]
        z = tagesziele(cfg, d, alle_sp or games)
        if z.get("bbl"):
            rollen.append(("bbl", "Feature", "BBL-Thema", lambda s: comp(s) == "BBL"))
        for i in range(z.get("nba", 0)):
            rollen.append(("nba" if i == 0 else "nba2", "Analyse", "NBA-Thema" if i == 0 else "2. NBA-Thema (spielfreier Tag)",
                           lambda s: comp(s) == "NBA" and s["format"] not in ("Slide", "Slide-Update")))
        for rolle, fmt, name, ok in rollen:
            c = next((s for s in frei() if ok(s)), None)
            if c:
                take(c, rolle)
            else:
                fx.append({"id": "fix-%s-%s" % (rolle, d), "typ": "Routine", "format": fmt, "titel": name, "platzhalter": True, "fest": rolle,
                           "warum": ["Routine: " + name], "score": 0, "feat": []})
        for x in fx:
            if x["fest"] in passt:
                x["ideen"] = ideen(x["fest"], x["id"], d)
        fest[d] = fx
        vor[d] = [s for s in xs if s["id"] not in used][:8]  # die Seite zeigt höchstens 5 offene, der Rest rückt nach
    return fest


def _tnorm(t):
    t = re.sub(r"^(z\. ?b\.|vorschau:|slide:)\s*", "", (t or "").lower())
    return " ".join(sorted(set(re.findall(r"[a-zäöüß0-9]{4,}", t))))


def entdoppeln(db, vor, fest):
    """Keine Wiederholungen: ein Vorschlag (gleicher Titel oder gleiche ID) taucht binnen 7 Tagen nur einmal auf,
    und nichts, was schon als Eintrag im Plan steht."""
    geplant = {e.get("ki") for e in db.get("eintraege", {}).values() if e.get("ki")}
    geplant |= {_tnorm(e.get("titel")) for e in db.get("eintraege", {}).values() if not e.get("geloescht")}
    zuletzt = {}
    def frisch(x, d):
        k1, k2 = x["id"], _tnorm(x["titel"])
        if k1 in geplant or k2 in geplant:
            return False
        dd = date.fromisoformat(d)
        for k in (k1, k2):
            if k in zuletzt and (dd - zuletzt[k]).days < 7:
                return False
        zuletzt[k1] = zuletzt[k2] = dd
        return True
    for d in sorted(set(vor) | set(fest)):
        fest[d] = [x for x in fest.get(d, []) if x.get("platzhalter") or x["fest"] in ("seo", "nachdreh") or frisch(x, d)
                   or not x.update(platzhalter=True, titel={"slide": "Slide des Tages", "bbl": "BBL-Thema", "nba": "NBA-Thema", "nba2": "2. NBA-Thema (spielfreier Tag)"}.get(x["fest"], x["titel"]))]
        for x in fest[d]:
            if x.get("ideen"):
                x["ideen"] = [i for i in x["ideen"] if i["id"] not in geplant and _tnorm(i["titel"]) not in geplant]
        vor[d] = [x for x in vor.get(d, []) if frisch(x, d)]


def auto_eintragen(cfg, db, fest):
    """Routine (SEO zu Bayern-/DBB-Spielen, feste Nachdrehs) landet automatisch als echter Eintrag im Plan –
    abschaltbar über config routine.auto_eintragen; gelöschte Auto-Einträge kommen nicht wieder."""
    if not cfg.get("routine", {}).get("auto_eintragen", True):
        return 0
    ent = db.setdefault("eintraege", {})
    # Altbestand: lange „Wer zeigt …“-Titel kürzen, unbearbeitete Bayern-SEO zu BBL/Pokal entfernen (nur noch EuroLeague)
    for eid, e in list(ent.items()):
        if not eid.startswith("auto-seo-") or e.get("geloescht"):
            continue
        frisch = not e.get("status") and not e.get("autor") and not e.get("artikel")
        if frisch and not eid.startswith("auto-seo-el-") and e.get("datum", "") >= TODAY.isoformat() and not any(f == "comp:Nationalteam" for f in e.get("feat") or []):
            ent[eid] = {"id": eid, "t": int(time.time() * 1000), "geloescht": True}
            db.setdefault("auto_nein", []).append(eid)
            continue
        m = re.match(r"Wer zeigt (.+?) – (.+?) heute live im TV und Stream\?$", e.get("titel", ""))
        if m:
            e["titel"] = seo_titel(m.group(1).replace("München", "Munich"), m.group(2).replace("München", "Munich"))
    nein = set(db.get("auto_nein", []))
    schon = {e.get("ki") for e in ent.values() if e.get("ki")}
    bis = (TODAY + timedelta(days=7)).isoformat()
    n = 0
    for d in sorted(fest):
        if not TODAY.isoformat() <= d <= bis:
            continue
        for i, x in enumerate(fest[d]):
            if x.get("fest") not in ("seo", "nachdreh") or x.get("platzhalter"):
                continue
            eid = ("auto-" + x["id"])[:40]
            if eid in ent or eid in nein or x["id"] in schon:
                continue
            t = int(time.time() * 1000) + n
            ent[eid] = {"id": eid, "t": t, "c": t, "datum": d, "titel": x["titel"], "format": fmt_norm(x["format"]) or "SEO", "artikel": "",
                        "ki": x["id"], "feat": x.get("feat", [])[:12], "verschoben": 0, "status": "", "autor": "", "auto": True,
                        "notiz": "", "links": x.get("link", ""), "kontakt": ""}
            n += 1
    return n


def wochenziel(cfg, db, vor):
    """Ziel der Redaktion (Loop „Themenideen“): je Woche mindestens ein BBL-Exklusiv und eine EuroLeague-Story.
    Fehlt eins, rücken passende Vorschläge der Woche nach oben."""
    weeks = defaultdict(set)
    for e in db.get("eintraege", {}).values():
        if e.get("geloescht") or not re.match(r"\d{4}-", e.get("datum", "")):
            continue
        z = ziel(e, e.get("feat") or [])
        if z:
            d = date.fromisoformat(e["datum"])
            weeks[(d - timedelta(days=d.weekday())).isoformat()].add(z)
    for d, xs in vor.items():
        dd = date.fromisoformat(d)
        have = weeks[(dd - timedelta(days=dd.weekday())).isoformat()]
        for x in xs:
            z = ziel(x, x.get("feat") or [])
            if z and z not in have:
                x["score"] = min(99, x["score"] + (12 if dd.weekday() >= 3 else 6))  # ab Donnerstag dringender
                x["warum"] = ["Wochenziel: noch kein %s" % ("BBL-Exklusiv" if z == "bbl" else "EuroLeague-Story")] + x["warum"]
        xs.sort(key=lambda s: -s["score"])
    return {"bbl": r"\bbbl\b|" + DE_KLUBS, "el": ZIEL_EL, "ohne": list(ZIEL_TEXT)}


# ---------------------------------------------------------------- Lauf
LIGA = os.path.join(HERE, ".cache", "liga.json")
LIGEN = ("NBA", "BBL", "EuroLeague", "EuroCup", "Nationalteam", "College", "Sonstiges")
LSYS = ("Du ordnest Arbeitstitel einer deutschen Basketball-Redaktion (basketball-world.news, Saison 2026/27) dem Wettbewerb zu, um den es geht. "
        "Spieler, Trainer und Teams erkennst du am Namen (z. B. „Dylan Harper“ → NBA, „Steinbach“ → College, „Alba“ → BBL). "
        "Geht es um mehrere Wettbewerbe, nimm den wichtigsten. Ist es nicht erkennbar, antworte „Sonstiges“.")
LSCHEMA = {"type": "object", "properties": {"liste": {"type": "array", "items": {"type": "object", "properties": {
    "titel": {"type": "string"}, "liga": {"type": "string", "enum": list(LIGEN)}}, "required": ["titel", "liga"]}}}, "required": ["liste"]}


def liga_erkennen(db):
    """Selbst eingetragene Themen haben keinen Wettbewerb: Claude ordnet den Titel zu (zwischengespeichert je Titel),
    damit die Tagesziele (NBA-Thema, BBL-Thema) ein eingetragenes Thema auch ohne Teamnamen im Titel erkennen.
    Eine Zuordnung von Hand auf der Seite (feat „comp:…“) hat Vorrang."""
    cache = load(LIGA, {})
    ab = (TODAY - timedelta(days=3)).isoformat()
    offen = [e for e in db.get("eintraege", {}).values() if not e.get("geloescht") and e.get("titel")
             and (e.get("datum", "") >= ab or e.get("datum") == "speicher") and not any(str(f).startswith("comp:") for f in e.get("feat") or [])]
    rang = lambda e: (e.get("datum") == "speicher", abs((date.fromisoformat(e["datum"]) - TODAY).days) if e.get("datum") != "speicher" else 0)
    neu = list(dict.fromkeys(e["titel"] for e in sorted(offen, key=rang) if e["titel"] not in cache))[:60]  # geplante Tage zuerst, dann Themenfindung
    if neu:
        try:
            import llm
            if llm.available():
                res = llm.ask_json(LSYS, json.dumps(neu, ensure_ascii=False), LSCHEMA)
                for r in res.get("liste", []):
                    if r.get("titel") in neu and r.get("liga") in LIGEN:
                        cache[r["titel"]] = r["liga"]
                os.makedirs(os.path.dirname(LIGA), exist_ok=True)
                json.dump(cache, open(LIGA, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception as e:
            print("Wettbewerb der Einträge ohne Claude:", str(e)[:100])
    n = 0
    for e in offen:
        l = cache.get(e["titel"])
        if l and l != "Sonstiges":
            e["feat"] = (e.get("feat") or [])[:11] + ["comp:" + l]
            n += 1
    return n


def nba_namen(feed):
    """Nachnamen aktueller NBA-Spieler aus den Ergebnissen (Topscorer, Deutsche, Stars) – für die sofortige Erkennung auf der Seite."""
    ns = set()
    for g in feed.get("results", []):
        if g.get("comp") == "NBA":
            ns |= {p["name"] for p in g.get("top", [])}
    ns |= {p["name"] for p in feed.get("germanLines", []) + feed.get("topLines", []) if p.get("comp") == "NBA"}
    ln = {n.split()[-1] for n in ns if n and len(n.split()[-1]) >= 5 and n.split()[-1].lower() not in ("junior", "jr.", "iii")}
    return sorted(re.escape(x.lower()) for x in ln)


def run():
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    db = load(DATA, {"eintraege": {}})
    new = pull_entries(cfg, db)
    link_articles(db)
    liga_erkennen(db)
    try:
        gelernt = learn_from_entries(cfg, db)
    except Exception as e:
        gelernt = 0
        print("Themenplan: Lernen aus Einträgen fehlgeschlagen:", str(e)[:80])
    try:
        import feedback
        L = feedback.Learner("thema")
    except Exception:
        L = None
    feed = load(FEED, {})
    games = schedule(cfg)
    start = min(TODAY.replace(day=1), TODAY - timedelta(days=TODAY.weekday()))
    days = [(start + timedelta(days=k)).isoformat() for k in range((month_end(TODAY, 1) - start).days + 1)]  # aktueller und nächster Monat
    vor = suggestions(cfg, [d for d in days if d >= TODAY.isoformat()], games, feed, load(EREIG, {}), load(THEMEN, {}), L)
    past = past_games(feed)
    try:  # was wir umsetzen und was nicht, fließt in den nächsten Lauf ein
        sp = {k: (past.get(k) or []) + [g for g in (games.get(k) or []) if g["key"] not in {x["key"] for x in past.get(k) or []}] for k in set(past) | set(games)}
        umg, quote = umsetzung_lernen(cfg, db, vor, sp, saison_anker(cfg, games))
    except Exception as e:
        umg, quote = 0, {}
        print("Themenplan: Lernen aus der Umsetzung fehlgeschlagen:", str(e)[:120])
    # vergangene Spiele (mit Ergebnis) bleiben stehen, angesetzte kommen dazu
    misch = lambda d: sorted((past.get(d) or []) + [g for g in (games.get(d) or []) if g["key"] not in {x["key"] for x in past.get(d) or []}], key=lambda g: (g.get("zeit") or "99", -(g.get("score") or 0)))
    tage = {d: {"spiele": misch(d), "vorschlaege": vor.get(d, []), "wochenende": date.fromisoformat(d).weekday() >= 5} for d in days}
    top = nba_top(cfg, db, games)
    zr = wochenziel(cfg, db, vor)
    alle_sp = {k: (past.get(k) or []) + [g for g in (games.get(k) or []) if g["key"] not in {x["key"] for x in past.get(k) or []}] for k in set(past) | set(games)}
    fest = routine(cfg, vor, load(THEMEN, {}), games, alle_sp)
    entdoppeln(db, vor, fest)
    auto = auto_eintragen(cfg, db, fest)
    for d in days:
        tage[d]["vorschlaege"] = vor.get(d, [])
        tage[d]["fest"] = fest.get(d, [])
        tage[d]["ziele"] = tagesziele(cfg, d, alle_sp)
        for x in tage[d]["vorschlaege"] + tage[d]["fest"]:
            x["format"] = fmt_norm(x.get("format")) or "Feature"
    for e in db["eintraege"].values():
        if "format" in e:
            e["format"] = fmt_norm(e["format"])
    nba_re = "|".join(sorted({re.escape(w.lower()) for t in load(os.path.join(HERE, ".cache", "teams.json"), {}).get("teams", []) if t["comp"] == "NBA" for w in [t["name"].split()[-1]]})) or "nba"
    lg = load(LOGOS, {})
    import results
    nurl = defaultdict(int)
    for v in lg.values():
        nurl[v] += 1
    lg = {k: v for k, v in lg.items() if nurl[v] < 3}  # Platzhalterbild des Kalenders (viele Klubs, ein Bild) weglassen
    idx = [(k, logo_tokens(k)) for k in lg]
    idx = [(k, t) for k, t in idx if t]
    # alle Teamlogos für die Spieleübersichten der Seite (Ergebnisse, Vorschau, Themenplan)
    json.dump(lg, open(OUT.replace("plan.json", "logos.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    for t in tage.values():
        for g in t["spiele"]:
            g["wichtig"] = wichtig(g, top)
            g["lh"], g["la"] = logo_for(g["home"], g["comp"], lg, idx), logo_for(g["away"], g["comp"], lg, idx)
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    json.dump(db, open(DATA, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    out = {"stand": NOW.isoformat(timespec="minutes"), "formate": FORMATE, "autoren": cfg.get("autoren", []), "tage": tage, "umsetzung": {"neu": umg, "quote": quote, "entscheidungen": (L.n + L.done) if L else 0}, "nba_relevant": top[2], "ziel_regex": zr, "nba_regex": r"\bnba\b|" + nba_re + "".join("|\\b%s\\b" % x for x in nba_namen(feed)),
           "eintraege": sorted([e for e in db["eintraege"].values() if not e.get("geloescht")], key=lambda e: (e["datum"], e["t"])),
           "geloescht": [e["id"] for e in db["eintraege"].values() if e.get("geloescht")],
           # eigene Schlagzeilen (nur Titel, Datum, ID) für die Doppel-Warnung beim Eintragen
           "eigene": [{"t": h["title"][:160], "d": h["datum"], "id": (re.search(r"(\d{6,})$", h["url"]) or [None, ""])[1]}
                      for h in sorted(load(TSTATE, {}).get("eigene", []), key=lambda h: h["datum"], reverse=True) if h.get("typ") != "VideoTeaser"][:400]}
    try:  # Spiel-Links auf die offiziellen Wettbewerbsseiten (nba.com, euroleaguebasketball.net) statt ESPN – auch in Vorschlägen
        import offiziell
        tausch = {}
        for d, t in tage.items():
            for g in t["spiele"]:
                g.setdefault("tag", d)
            tausch.update(offiziell.verlinke(t["spiele"]))
            for g in t["spiele"]:
                g.pop("tag", None)
        for t in tage.values():
            for x in t.get("vorschlaege", []) + t.get("fest", []):
                if x.get("link") in tausch:
                    x["link"] = tausch[x["link"]]
    except Exception as e:
        print("Themenplan: offizielle Spiel-Links fehlgeschlagen:", str(e)[:80])
    # schnell laden: plan.json enthält nur diese und die nächste Woche, der Rest (übrige Tage, eigene Schlagzeilen) kommt aus plan_rest.json nach
    von = (TODAY - timedelta(days=TODAY.weekday())).isoformat()
    bis = (TODAY - timedelta(days=TODAY.weekday()) + timedelta(days=13)).isoformat()
    rest = {"stand": out["stand"], "tage": {d: t for d, t in tage.items() if not von <= d <= bis}, "eigene": out.pop("eigene")}
    out["tage"] = {d: t for d, t in tage.items() if von <= d <= bis}
    out["rest"] = True
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    json.dump(rest, open(OUT.replace("plan.json", "plan_rest.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("Themenplan:", auto, "Routine-Einträge automatisch,", new, "neue Einträge,", len(out["eintraege"]), "insgesamt,", gelernt, "gelernt ·",
          sum(len(v["spiele"]) for v in tage.values()), "Spiele ·", sum(len(v["vorschlaege"]) for v in tage.values()), "Vorschläge")


if __name__ == "__main__":
    run()
