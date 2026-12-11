"""Doppelte Themen zusammenführen, die die Wortähnlichkeit nicht erkennt.

Beispiel: „Curry returns to practice ahead of expected Monday return“ und „NBA, Stephen Curry set to return
Monday against New Orleans“ sind dieselbe Geschichte, teilen aber kaum Wörter.
Sobald neue Themen auftauchen, prüft Claude (Abo oder API, siehe llm.py) alle aktuellen Schlagzeilen und nennt
Gruppen, die über dasselbe Ereignis berichten. Die Gruppen werden in .cache/dupes.json gemerkt und bei jedem Lauf
angewendet; ohne neue Themen entsteht keine Anfrage.
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, ".cache", "dupes.json")

SYSTEM = """Du prüfst die Themenliste eines Basketball-Newsradars auf Doppelungen.
Du bekommst Themen mit id und Schlagzeilen. Finde Gruppen von Themen, die über DASSELBE Ereignis oder dieselbe Nachricht berichten
(z. B. dieselbe Verletzungsmeldung, derselbe Trade, dasselbe Zitat, dieselbe Rückkehr eines Spielers).
Nicht zusammenfassen: verschiedene Nachrichten über denselben Spieler oder dasselbe Team (z. B. Curry-Verletzung und Curry-Spotify-Liste,
Banchero-Trade-Idee und Banchero-Verletzung), verschiedene Spiele, allgemeine Analysen gegenüber konkreten Meldungen,
neue Entwicklungen einer Geschichte (neues Spiel, neuer Fakt, nächster Schritt eines Transfers oder einer Verletzung) gegenüber der älteren Meldung.
Zusammenfassen dagegen: dieselbe Insider-Meldung (z. B. von Shams Charania), die andere Seiten aufgreifen oder kommentieren;
dieselbe Nachricht in verschiedenen Sprachen (z. B. deutsche und englische Schlagzeile zur selben Auszeichnung);
Meinungsstücke, Trade-Ideen und Gerüchte-Sammlungen OHNE neuen Fakt zur selben laufenden Transfer-Saga (z. B. mehrere Texte
„Warum Team X Anthony Davis holen sollte“) – sie gehören zur stärksten Meldung dieser Saga.
Gib nur Gruppen mit mindestens zwei ids zurück. Im Zweifel nicht zusammenfassen.

Zusätzlich „fortsetzungen“: Gruppen von Themen, die KEINE Doppelung sind, aber dieselbe konkrete Geschichte weitererzählen –
derselbe Fall, derselbe Transfer, dieselbe Verletzung, dasselbe Verfahren, nur mit einem neuen Schritt (z. B. erst „Spieler X verletzt“,
dann „X fällt sechs Wochen aus“; erst „Anklage gegen Y“, dann „Y plädiert auf nicht schuldig“; erst „Team Z an Spieler W interessiert“,
dann „W wechselt zu Z“). Nur dieselbe Person oder dasselbe Team reicht nicht: verschiedene Spiele, verschiedene Verletzungen,
eine Verletzung und ein Trade-Gerücht desselben Spielers sind getrennte Geschichten. Im Zweifel keine Fortsetzung."""

SCHEMA = {
    "type": "object",
    "properties": {"groups": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                   "fortsetzungen": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}},
    "required": ["groups", "fortsetzungen"], "additionalProperties": False,
}


def _load():
    try:
        return json.load(open(CACHE, encoding="utf-8"))
    except Exception:
        return {"seen": [], "groups": []}


def merge(out, rescore):
    """Fasst doppelte Themen in `out` zusammen. rescore(item, n_sources) berechnet Score und Stufe neu."""
    db = _load()
    ids = [x["id"] for x in out[:140]]
    new = [i for i in ids if i not in set(db["seen"])]
    status = {"neu": len(new)}
    if new:
        import llm
        if llm.available():
            payload = [{"id": x["id"], "schlagzeilen": [x["title"]] + [s["title"] for s in x["sources"] if s["title"] != x["title"]][:2]}
                       for x in out[:140]]
            try:
                data = llm.ask_json(SYSTEM, json.dumps(payload, ensure_ascii=False), SCHEMA, model=llm.MODEL_FAST)
                known = set(ids)
                groups = [[i for i in g if i in known] for g in data.get("groups", [])]
                groups = [g for g in groups if len(g) >= 2]
                db["groups"] = (db["groups"] + groups)[-1500:]
                chains = [[i for i in g if i in known] for g in data.get("fortsetzungen", [])]
                chains = [g for g in chains if len(g) >= 2]
                db["chains"] = (db.get("chains", []) + chains)[-800:]
                status["fortsetzungen_neu"] = len(chains)
                db["seen"] = (db["seen"] + new)[-4000:]
                status["gruppen"] = len(groups)
            except Exception as e:
                status["fehler"] = str(e)[:120]
        else:
            status["hinweis"] = "kein Claude-Zugang"
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump(db, open(CACHE, "w", encoding="utf-8"))
    # Gruppen anwenden (auch über Läufe hinweg: zwei ids derselben gespeicherten Gruppe gehören zusammen)
    parent = {}
    def find(a):
        while parent.get(a, a) != a:
            a = parent[a]
        return a
    for g in db["groups"]:
        for i in g[1:]:
            ra, rb = find(g[0]), find(i)
            if ra != rb:
                parent[rb] = ra
    by_root = {}
    for x in out:
        by_root.setdefault(find(x["id"]), []).append(x)
    # Jede Zusammenführung paarweise bestätigen lassen: Alte Gruppen können über Ketten fremde Themen verbinden
    groups = [g for g in by_root.values() if len(g) > 1]
    pc, pst = check_pairs([(l["title"], x["title"]) for g in groups for l in [max(g, key=lambda x: x["score"])] for x in g if x is not l])
    status["paarpruefung"] = pst
    split_items = []
    for root, g in list(by_root.items()):
        if len(g) < 2: continue
        lead = max(g, key=lambda x: x["score"])
        keep = [x for x in g if x is lead or pc.get(_pkey(lead["title"], x["title"])) is True]
        split_items += [[x] for x in g if all(x is not k for k in keep)]
        by_root[root] = keep
    merged, dropped, alias = [], 0, {}
    for items in list(by_root.values()) + split_items:
        lead = max(items, key=lambda x: x["score"])
        for x in items:
            if x is lead:
                continue
            alias[x["id"]] = lead["id"]
            links = {s["link"] for s in lead["sources"]}
            lead["sources"] += [s for s in x["sources"] if s["link"] not in links]
            lead["german"] = sorted(set(lead["german"]) | set(x["german"]))
            lead["hinweis"] = sorted(set(lead.get("hinweis") or []) | set(x.get("hinweis") or [])) or None
            if not lead.get("covered") and x.get("covered"):
                lead["covered"] = x["covered"]
            dropped += 1
        if len(items) > 1:
            lead["sources"] = sorted(lead["sources"], key=lambda s: s["time"], reverse=True)[:8]
            rescore(lead, len({s["name"] for s in lead["sources"]}))
        merged.append(lead)
    merged.sort(key=lambda x: -x["score"])
    status["zusammengefuehrt"] = dropped
    merged, status["als_update"] = attach_updates(merged, db.get("chains", []), alias)
    return merged, status


def attach_updates(items, chains, alias):
    """Fortsetzungen einer Geschichte erscheinen als Update auf einer Karte statt als eigene Karte.
    Jedes Thema gehört höchstens zu einer (der jüngsten) Fortsetzungsgruppe, damit alte Gruppen keine Ketten bilden.
    Benotete oder als umgesetzt markierte Themen bleiben eigene Karten."""
    pos = {x["id"]: x for x in items}
    owner, groups = {}, []
    for ch in reversed(chains):
        ids = list(dict.fromkeys(alias.get(i, i) for i in ch))
        ids = [i for i in ids if i in pos and i not in owner and not (pos[i].get("fb") or {}).get("grade") and not (pos[i].get("fb") or {}).get("done")]
        if len(ids) < 2: continue
        for i in ids: owner[i] = len(groups)
        groups.append(ids)
    gone, n = set(), 0
    for ids in groups:
        g = [pos[i] for i in ids]
        lead = max(g, key=lambda x: x["score"])
        ups = lead.setdefault("updates", [])
        for x in g:
            if x is lead: continue
            t = max(s["time"] for s in x["sources"]) if x["sources"] else x["time"]
            ups.append({"id": x["id"], "title": x["title"], "aiTitle": x.get("aiTitle"), "source": x["source"], "link": x["link"], "time": t})
            lead["newestH"] = min(lead["newestH"], x["newestH"])
            lead["hinweis"] = sorted(set(lead.get("hinweis") or []) | set(x.get("hinweis") or [])) or None
            gone.add(x["id"]); n += 1
        ups.sort(key=lambda u: u["time"], reverse=True)
        del ups[6:]
    return [x for x in items if x["id"] not in gone], n


COVER_CACHE = os.path.join(HERE, ".cache", "coverage_checks.json")
COVER_SYSTEM = """Du prüfst, ob basketball-world.news eine Nachricht bereits selbst umgesetzt hat.
Du bekommst Paare aus einem Radar-Thema (meist englische Schlagzeilen) und einem Artikel von basketball-world.news (deutsch).
Antworte je Paar mit true nur, wenn der deutsche Artikel dieselbe Nachricht behandelt (dasselbe Ereignis, dieselbe Aussage, derselbe Transfer).
Derselbe Spieler oder dasselbe Team allein reicht nicht: Curry-Rückkehr gegen die Pelicans ist NICHT dasselbe wie eine Anekdote über Currys Sohn."""
COVER_SCHEMA = {"type": "object", "properties": {"checks": {"type": "array", "items": {
    "type": "object", "properties": {"key": {"type": "string"}, "same": {"type": "boolean"}},
    "required": ["key", "same"], "additionalProperties": False}}}, "required": ["checks"], "additionalProperties": False}


def verify_coverage(out, uncover):
    """Lässt Claude jede vermutete Umsetzung bestätigen; falsche Treffer werden mit uncover(item) zurückgenommen."""
    try:
        cache = json.load(open(COVER_CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    cands = [x for x in out if x.get("covered")]
    key = lambda x: x["id"] + "|" + x["covered"]["url"]
    todo = [x for x in cands if key(x) not in cache]
    status = {"geprueft": len(todo)}
    if todo:
        import llm
        if not llm.available():
            return {"hinweis": "kein Claude-Zugang, Wortvergleich gilt"}
        payload = [{"key": key(x), "radar": [x["title"]] + [s["title"] for s in x["sources"][:2] if s["title"] != x["title"]],
                    "unser_artikel": x["covered"]["title"]} for x in todo]
        try:
            data = llm.ask_json(COVER_SYSTEM, json.dumps(payload, ensure_ascii=False), COVER_SCHEMA, model=llm.MODEL_FAST)
            for c in data.get("checks", []):
                cache[c["key"]] = bool(c["same"])
        except Exception as e:
            status["fehler"] = str(e)[:120]
        os.makedirs(os.path.dirname(COVER_CACHE), exist_ok=True)
        json.dump(dict(list(cache.items())[-5000:]), open(COVER_CACHE, "w", encoding="utf-8"))
    wrong = 0
    for x in cands:
        if cache.get(key(x)) is False:
            uncover(x); wrong += 1
    status["verworfen"] = wrong
    return status


SPLIT_CACHE = os.path.join(HERE, ".cache", "cluster_checks.json")
TEXTS = {}  # Schlagzeile -> Artikelanfang (von newsradar.py gesetzt, falls vorhanden)
SPLIT_SYSTEM = """Du prüfst Themen-Bündel eines Basketball-Newsradars. Die Bündel entstehen automatisch über gemeinsame Wörter
und fassen dabei manchmal verschiedene Nachrichten zusammen. Du bekommst Paare aus der Leit-Schlagzeile eines Bündels und einer
weiteren Schlagzeile desselben Bündels, wenn vorhanden mit dem Anfang der Artikeltexte. Antworte je Paar mit true nur, wenn beide über DIESELBE konkrete Nachricht berichten
(dasselbe Ereignis, dieselbe Aussage, dieselbe Verletzung, derselbe Trade, dasselbe Spiel).
Derselbe Spieler oder dasselbe Team allein reicht NICHT: „Curry verrät den Lieblingsspieler seines Sohnes“ und
„Curry über seine Bindung zum verletzten Jimmy Butler“ sind verschiedene Nachrichten. Auch eine neue Entwicklung derselben Geschichte
(ein weiteres Spiel, ein neuer Fakt, der nächste Schritt eines Transfers, eine neue Diagnose) ist eine EIGENE Nachricht: false.
true dagegen auch bei: derselben Insider-Meldung, die eine andere Seite aufgreift oder kommentiert; derselben Nachricht in einer anderen
Sprache; einem Meinungsstück, einer Trade-Idee oder Gerüchte-Sammlung OHNE neuen Fakt zur selben laufenden Transfer-Saga wie die Leitmeldung.
Im Zweifel false."""
SPLIT_SCHEMA = COVER_SCHEMA


def _pkey(a, b):
    import hashlib
    return hashlib.sha1(("v2\n" + a + "\n" + b).encode()).hexdigest()[:16]  # v2: neue Regeln (Insider, Sprachen, Sagen) ab 8.12.2026


def check_pairs(pairs):
    """pairs: Liste (Leit-Schlagzeile, Schlagzeile). Gibt {key: True/False} zurück (Cache + Claude für Unbekanntes)."""
    try:
        cache = json.load(open(SPLIT_CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    todo = {}
    for a, b in pairs:
        k = _pkey(a, b)
        if k not in cache:
            todo[k] = {"key": k, "leit": a, "andere": b}
            if TEXTS.get(a): todo[k]["leit_artikel"] = TEXTS[a][:500]
            if TEXTS.get(b): todo[k]["andere_artikel"] = TEXTS[b][:500]
    status = {"geprueft": len(todo)}
    if todo:
        import llm
        if not llm.available():
            status["hinweis"] = "kein Claude-Zugang"
        else:
            T = list(todo.values())
            for i in range(0, len(T), 120):
                try:
                    data = llm.ask_json(SPLIT_SYSTEM, json.dumps(T[i:i + 120], ensure_ascii=False), SPLIT_SCHEMA, model=llm.MODEL_FAST)
                    for ch in data.get("checks", []):
                        if ch["key"] in todo:
                            cache[ch["key"]] = bool(ch["same"])
                except Exception as e:
                    status["fehler"] = str(e)[:120]
                    break
            os.makedirs(os.path.dirname(SPLIT_CACHE), exist_ok=True)
            json.dump(dict(list(cache.items())[-8000:]), open(SPLIT_CACHE, "w", encoding="utf-8"))
    return cache, status


def split_clusters(clusters):
    """Lässt Claude jedes Wort-Bündel prüfen und löst Schlagzeilen heraus, die nicht zur Leitmeldung gehören.
    Ergebnisse je Paar (Leit-Schlagzeile, Schlagzeile) werden in .cache/cluster_checks.json gemerkt."""
    cache, status = check_pairs([(c["items"][0]["title"], it["title"]) for c in clusters for it in c["items"][1:]])
    key = _pkey

    def make(items):
        c = {"items": items}
        for f in ("tok", "caps", "teams", "dates"):
            c[f] = set().union(*(x[f] for x in items))
        return c
    out, split = [], 0
    for c in clusters:
        lead = c["items"][0]
        keep = [lead] + [it for it in c["items"][1:] if cache.get(key(lead["title"], it["title"])) is not False]
        rest = [it for it in c["items"][1:] if it not in keep]
        if not rest:
            out.append(c); continue
        out.append(make(keep))
        # herausgelöste Schlagzeilen werden eigene Themen; echte Doppelungen darunter fasst merge() danach per Claude zusammen
        for it in rest:
            out.append(make([it])); split += 1
    status["herausgeloest"] = split
    return out, status


MATCH_CACHE = os.path.join(HERE, ".cache", "covermatch.json")
MATCH_SYSTEM = """Du ordnest die eigenen Artikel von basketball-world.news (deutsch) den Themen eines Newsradars zu (meist englische Schlagzeilen).
Für jeden eigenen Artikel: Welches Radar-Thema behandelt DIESELBE Nachricht (dasselbe Ereignis, dieselbe Aussage, derselbe Transfer)?
Derselbe Spieler oder dasselbe Team allein reicht nicht. Gib die id des Radar-Themas zurück oder "-", wenn keines passt. Im Zweifel "-"."""
MATCH_SCHEMA = {"type": "object", "properties": {"matches": {"type": "array", "items": {
    "type": "object", "properties": {"nr": {"type": "integer"}, "id": {"type": "string"}},
    "required": ["nr", "id"], "additionalProperties": False}}}, "required": ["matches"], "additionalProperties": False}


def match_coverage(out, bbw, cover):
    """Erkennt Umsetzungen per Claude statt nur über gleiche Wörter (englisches Original vs. deutscher Artikel).
    Jeder eigene Artikel wird einmal zugeordnet (Cache); cover(item, artikel) markiert das Thema als umgesetzt."""
    try:
        cache = json.load(open(MATCH_CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    own = [b for b in bbw if "basketball-world.news" in (b.get("url") or "") or b.get("own")]  # Schnittstelle oder Google News (Rückfall)
    seen = set()
    own = [b for b in own if not (b["title"] in seen or seen.add(b["title"]))]
    todo = [b for b in own if b["url"] not in cache][:60]
    status = {"neu_geprueft": len(todo)}
    if todo:
        import llm
        if not llm.available():
            return {"hinweis": "kein Claude-Zugang"}
        radar = [{"id": x["id"], "schlagzeilen": [x["title"]] + [s["title"] for s in x["sources"][:3] if s["title"] != x["title"]][:2]} for x in out[:200]]
        payload = {"eigene_artikel": [{"nr": i, "titel": b["title"]} for i, b in enumerate(todo)], "radar_themen": radar}
        try:
            data = llm.ask_json(MATCH_SYSTEM, json.dumps(payload, ensure_ascii=False), MATCH_SCHEMA, model=llm.MODEL_FAST)
            ids = {x["id"] for x in out}
            for m in data.get("matches", []):
                if 0 <= m.get("nr", -1) < len(todo):
                    cache[todo[m["nr"]]["url"]] = m["id"] if m.get("id") in ids else ""
            for b in todo:  # nicht beantwortete gelten als geprüft ohne Treffer
                cache.setdefault(b["url"], "")
        except Exception as e:
            status["fehler"] = str(e)[:120]
        os.makedirs(os.path.dirname(MATCH_CACHE), exist_ok=True)
        json.dump(dict(list(cache.items())[-3000:]), open(MATCH_CACHE, "w", encoding="utf-8"))
    by = {x["id"]: x for x in out}
    hits = 0
    for b in own:
        x = by.get(cache.get(b["url"]) or "")
        if x and not x.get("covered"):
            cover(x, b); hits += 1
    status["neu_erkannt"] = hits
    return status


FOLLOW_CACHE = os.path.join(HERE, ".cache", "followups.json")
FOLLOW_SYSTEM = """Du hilfst der Redaktion von basketball-world.news (deutsch), Geschichten weiterzudrehen.
Du bekommst eigene Artikel der letzten Tage (nr) und neue Radar-Themen (id, meist englische Schlagzeilen).
Finde Radar-Themen, die eine NEUE ENTWICKLUNG zu einer Geschichte sind, die wir schon gebracht haben: derselbe Vorgang,
aber mit neuem Stand (Vertrag unterschrieben nach Gerücht, Diagnose nach Verletzung, Reaktion auf eine Aussage,
Debüt nach Verpflichtung). Nicht: dieselbe Nachricht noch einmal; nur derselbe Spieler ohne Bezug zur Geschichte.
Gib Paare zurück (id des Radar-Themas, nr unseres Artikels). Im Zweifel weglassen."""
FOLLOW_SCHEMA = {"type": "object", "properties": {"paare": {"type": "array", "items": {
    "type": "object", "properties": {"id": {"type": "string"}, "nr": {"type": "integer"}},
    "required": ["id", "nr"], "additionalProperties": False}}}, "required": ["paare"], "additionalProperties": False}


def match_followups(out, bbw, now):
    """Markiert Radar-Themen als neue Entwicklung zu einem eigenen Artikel der letzten 4 Tage (x["followup"]).
    Jedes Thema wird einmal geprüft (Cache)."""
    try:
        cache = json.load(open(FOLLOW_CACHE, encoding="utf-8"))
    except Exception:
        cache = {}
    own, seen = [], set()
    for b in sorted(bbw, key=lambda b: b.get("time") or now, reverse=True):
        if ("basketball-world.news" in (b.get("url") or "") or b.get("own")) and b["title"] not in seen \
                and b.get("time") and (now - b["time"]).total_seconds() < 4 * 86400:
            seen.add(b["title"]); own.append(b)
    own = own[:80]
    cand = [x for x in out[:80] if not x.get("covered") and x["score"] >= 30]
    todo = [x for x in cand if x["id"] not in cache][:40]
    status = {"neu_geprueft": len(todo)}
    if todo and own:
        import llm
        if not llm.available():
            return {"hinweis": "kein Claude-Zugang"}
        payload = {"eigene_artikel": [{"nr": i, "titel": b["title"], "tag": b["time"].strftime("%d.%m.")} for i, b in enumerate(own)],
                   "radar_themen": [{"id": x["id"], "schlagzeile": x["title"]} for x in todo]}
        try:
            data = llm.ask_json(FOLLOW_SYSTEM, json.dumps(payload, ensure_ascii=False), FOLLOW_SCHEMA, model=llm.MODEL_FAST)
            for x in todo:
                cache[x["id"]] = None
            for p in data.get("paare", []):
                if p.get("id") in cache and 0 <= p.get("nr", -1) < len(own):
                    b = own[p["nr"]]
                    cache[p["id"]] = {"title": b["title"], "url": b["url"], "time": b["time"].isoformat()}
        except Exception as e:
            status["fehler"] = str(e)[:120]
        os.makedirs(os.path.dirname(FOLLOW_CACHE), exist_ok=True)
        json.dump(dict(list(cache.items())[-3000:]), open(FOLLOW_CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    try:
        import reader
        hits = reader.recent(14)
    except Exception:
        hits = []
    n = 0
    for x in cand:
        f = cache.get(x["id"])
        if f:
            v = next((a.get("aufrufe") for _, _, a in hits if reader.same(a["titel"], f["title"])), None)
            x["followup"] = {**f, **({"aufrufe": v} if v else {})}
            n += 1
    status["markiert"] = n
    return status
