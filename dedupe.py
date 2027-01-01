"""Doppelte Themen zusammenführen, die die Wortähnlichkeit nicht erkennt.

Beispiel: „Curry returns to practice ahead of expected Monday return“ und „NBA, Stephen Curry set to return
Monday against New Orleans“ sind dieselbe Geschichte, teilen aber kaum Wörter.
Sobald neue Themen auftauchen, prüft Claude (Abo oder API, siehe llm.py) alle aktuellen Schlagzeilen und nennt
Gruppen, die über dasselbe Ereignis berichten. Die Gruppen werden in .cache/dupes.json gemerkt und bei jedem Lauf
angewendet; ohne neue Themen entsteht keine Anfrage.
Das geschieht vor dem KI-Urteil (merge, obere 140 Themen). Die fertige Liste prüft danach endpruefung() noch einmal.
"""
import json, os, re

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
    rang = lambda x: (bool((x.get("fb") or {}).get("grade") or (x.get("fb") or {}).get("done")), x["score"])  # benotete Karten bleiben die Leitkarte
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
    pc, pst = check_pairs([(l["title"], x["title"]) for g in groups for l in [max(g, key=rang)] for x in g if x is not l])
    status["paarpruefung"] = pst
    split_items = []
    for root, g in list(by_root.items()):
        if len(g) < 2: continue
        lead = max(g, key=rang)
        keep = [x for x in g if x is lead or pc.get(_pkey(lead["title"], x["title"])) is True]
        split_items += [[x] for x in g if all(x is not k for k in keep)]
        by_root[root] = keep
    merged, dropped, alias = [], 0, {}
    for items in list(by_root.values()) + split_items:
        lead = max(items, key=rang)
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


def _juengste(x):
    return max([s["time"] for s in x["sources"]] or [x["time"]])


def _als_update(lead, x):
    """Hängt Karte x als Update (oder „Vorher“) an lead; eigene Updates von x wandern mit."""
    ups = (lead.get("updates") or []) + [{"id": x["id"], "title": x["title"], "aiTitle": x.get("aiTitle"), "source": x["source"], "link": x["link"], "time": _juengste(x)}]
    ups += [u for u in x.get("updates") or [] if u["id"] not in {lead["id"]} | {v["id"] for v in ups}]
    lead["updates"] = sorted(ups, key=lambda u: u["time"], reverse=True)[:6]
    lead["newestH"] = min(lead["newestH"], x["newestH"])
    lead["hinweis"] = sorted(set(lead.get("hinweis") or []) | set(x.get("hinweis") or [])) or None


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
        for x in g:
            if x is lead or lead.get("covered") and not x.get("covered") and (x.get("firstSeenH") or 0) < (lead.get("firstSeenH") or 0): continue
            _als_update(lead, x)  # neue Entwicklung zu einem schon umgesetzten Thema bleibt eigene Karte
            gone.add(x["id"]); n += 1
    return [x for x in items if x["id"] not in gone], n


END_CACHE = os.path.join(HERE, ".cache", "endpruefung.json")  # {"paare": {"id|id": {"u": doppelt/stand/verschieden, "n": wie oft geprüft}}, "weg": [ids]}
MAX_PAARE = 250  # je Lauf, der Rest folgt im nächsten
END_SYSTEM = """Du prüfst die fertige Kartenliste eines Basketball-Newsradars. Eine deutsche Redaktion sieht jede Karte einzeln und soll nichts doppelt lesen.
Du bekommst Karten (nr, original = Schlagzeilen der Quellen, deutsch = deutscher KI-Titel, kurz = Zusammenfassung, stand = Zeit der jüngsten Quelle)
und Paare „a-b“, die Namen oder Wörter teilen. Entscheide für jedes Paar:
- „doppelt“: Beide Karten melden dieselbe konkrete Nachricht: dasselbe Ereignis, dieselbe Aussage, denselben Insider-Bericht, dasselbe Foto oder Video.
  Auch wenn eine Karte ein Detail mehr nennt, aus Sicht des anderen Teams schreibt, in einer anderen Sprache erscheint oder den Namen in der
  Originalschlagzeile verschweigt („Former Lakers guard leaves French club“) – dann hilft der deutsche Titel.
- „stand“: Dieselbe Geschichte, aber eine Karte zeigt nur einen älteren oder neueren Schritt (erst „MRT angekündigt“, dann „fällt zwei Wochen aus“;
  erst „Trade steht bevor“, dann „Trade perfekt“; erst „Entscheidung offen“, dann „Nachfolger vor Einigung“).
- „verschieden“: alles andere. Insbesondere derselbe Spieler oder dasselbe Team mit einem anderen Thema, verschiedene Spiele, verschiedene Verletzungen,
  eine eigenständige Aussage, Reaktion, Analyse oder Meinung neben der Nachricht, zwei verschiedene Aussagen derselben Person.
Der Originaltitel zählt mehr als der deutsche Titel: Der kann den Anlass statt des eigentlichen Themas nennen. Lobt z. B. ein Trainer eine Aktion aus
einem Spiel, ist das eine eigene Nachricht neben dem Rekord aus demselben Spiel; zwei Karten mit demselben Lob sind dagegen doppelt.
Sammelmeldungen mit mehreren eigenen Nachrichten („Notes“, „And-Ones“, „Roundup“) sind nie doppelt zu einer Einzelmeldung: „verschieden“.
Ein Überblick über eine NBA-Nacht ist nur dann doppelt, wenn seine Schlagzeile dieselbe Leistung nach vorn stellt wie die andere Karte.
Im Zweifel „verschieden“.
Gib nur die Paare der Arten „doppelt“ und „stand“ zurück, genau so geschrieben wie in der Eingabe. Nicht genannte Paare gelten als „verschieden“."""
END_SCHEMA = {"type": "object", "properties": {"doppelt": {"type": "array", "items": {"type": "string"}},
              "stand": {"type": "array", "items": {"type": "string"}}}, "required": ["doppelt", "stand"], "additionalProperties": False}


def endpruefung(items, merkmale, rescore, marke=lambda i: None, gestrichene=()):
    """Zweite Doppelungsprüfung auf der fertigen Liste. merge() sieht nur die oberen 140 Themen vor dem KI-Urteil; danach rücken
    andere nach, und erst jetzt gibt es deutsche Titel, die auch Schlagzeilen ohne Namen vergleichbar machen.
    merkmale(x) -> (Namen, Wörter der Originaltitel, Wörter aus deutschem Titel und Zusammenfassung); marke(id) -> Note/Streichung der Redaktion;
    gestrichene = von der Redaktion gestrichene Karten, nur zum Vergleichen: Ihre Doppelten sollen nicht neu auftauchen.
    Nur Paare mit gemeinsamem Namen und weiteren gemeinsamen Wörtern gehen an Claude, jedes Ergebnis wird gespeichert
    („verschieden“ wird einmal nachgeprüft). Doppelte werden eine Karte, ältere oder neuere Stände ein Update darauf."""
    try:
        db = json.load(open(END_CACHE, encoding="utf-8"))
    except Exception:
        db = {}
    cache, zuletzt = db.get("paare") or {}, set(db.get("weg") or [])  # weg: im letzten Lauf in einer anderen Karte aufgegangen
    key = lambda x, y: "|".join(sorted((x["id"], y["id"])))
    karten_neu, items = items, list(items) + list(gestrichene)
    M = [merkmale(x) for x in items]
    paare = [(i, j) for i in range(len(karten_neu)) for j in range(i + 1, len(items))
             if M[i][0] & M[j][0] and (len(M[i][1] & M[j][1]) >= 2 or len(M[i][2] & M[j][2]) >= 3)]
    c = lambda p: cache.get(key(items[p[0]], items[p[1]])) or {}
    offen = [p for p in paare if not c(p) or c(p)["u"] == "verschieden" and c(p)["n"] < 2]
    todo = sorted(offen, key=lambda p: (bool(c(p)), p[1]))[:MAX_PAARE]  # erst die nie geprüften, darunter die oberen Karten
    status = {"paare": len(paare), "geprueft": len(todo), "offen": len(offen) - len(todo)}
    if todo:
        import llm
        if llm.available():
            karten = [{"nr": n + 1, "original": [items[n]["title"]] + [s["title"] for s in items[n]["sources"] if s["title"] != items[n]["title"]][:2],
                       "deutsch": items[n].get("aiTitle") or "", "kurz": (items[n].get("summary") or "")[:220],
                       "stand": _juengste(items[n])[:16]} for n in sorted({n for p in todo for n in p})]
            try:
                data = llm.ask_json(END_SYSTEM, json.dumps({"karten": karten, "paare": ["%d-%d" % (i + 1, j + 1) for i, j in todo]}, ensure_ascii=False),
                                    END_SCHEMA, model=llm.MODEL_FAST)
                unklar = set()
                def lesen(L):
                    if not isinstance(L, list): raise RuntimeError("Antwort in falscher Form")
                    out = set()
                    for t in map(str, L):
                        z = re.findall(r"\d+", t)
                        m = re.match(r"\s*(\d+)\s*[-–]\s*(\d+)\s*[^\d\s–-]", t)
                        if len(z) == 2 or m: out.add(tuple(sorted(int(n) - 1 for n in (z if len(z) == 2 else m.groups()))))
                        else: unklar.update(int(n) - 1 for n in z)
                    return out
                dop, sta = lesen(data["doppelt"]), lesen(data["stand"])  # fehlt ein Feld, gilt die Antwort als Fehler und wird nicht gespeichert
                if (data["doppelt"] or data["stand"]) and not (dop | sta) & set(todo):
                    raise RuntimeError("Antwort passt zu keinem gefragten Paar")
                for p in todo:
                    if p not in dop | sta and set(p) <= unklar: continue  # unlesbarer Eintrag zu diesen Karten: nächstes Mal neu fragen
                    k = key(items[p[0]], items[p[1]])
                    cache[k] = {"u": "doppelt" if p in dop else "stand" if p in sta else "verschieden", "n": (cache.get(k) or {}).get("n", 0) + 1}
            except Exception as e:
                status["fehler"] = str(e)[:120]
        else:
            status["hinweis"] = "kein Claude-Zugang"
    fb = lambda x: x.get("fb") or {}
    bewertet = lambda x: bool(fb(x).get("grade") or fb(x).get("done"))
    partner = {}  # gespeicherte Urteile gelten auch, wenn ein neuer deutscher Titel das Paar aus der Vorauswahl wirft
    for k, v in cache.items():
        if v["u"] != "verschieden":
            a, b = k.split("|")
            partner.setdefault(a, {})[b] = partner.setdefault(b, {})[a] = v["u"]
    urteil = lambda x, y: (partner.get(x["id"]) or {}).get(y["id"])
    # Gestrichen gilt für die Nachricht: Das Doppel einer gestrichenen Karte kommt nicht als neue Karte zurück
    # (außer an ihm hängt schon eine neuere Entwicklung).
    beginn = {x["id"]: -(x.get("firstSeenH") or 0) for x in items}  # vor dem Zusammenlegen: Wann begann die Nachricht? (größer = später)
    neuer = lambda x, y: beginn[x["id"]] > beginn[y["id"]]
    entw = {x["id"]: any(u["time"] > _juengste(x) for u in x.get("updates") or []) for x in items}  # trägt schon eine neuere Entwicklung
    erledigt = lambda x: bewertet(x) or bool(x.get("covered"))
    weg_red = {x["id"] for x in gestrichene}
    gestrichen = {x["id"] for x in karten_neu if not bewertet(x) and not entw[x["id"]] and any(
        v == "doppelt" and (i in weg_red or (marke(i) or {}).get("removed")) for i, v in (partner.get(x["id"]) or {}).items())}
    frei = [x for x in karten_neu if x["id"] not in gestrichen]
    # Leitkarte: bewertete vor Breaking vor Punkten. Was zuletzt in einer anderen Karte steckte, übernimmt erst mit 8 Punkten Vorsprung,
    # sonst wechselt die sichtbare Karte ständig. Bewertete Karten gehen nie in einer anderen auf, nehmen ihre Doppelten aber mit.
    frei.sort(key=lambda x: (not bewertet(x), not x.get("breaking"), -(x["score"] - (8 if x["id"] in zuletzt else 0))))
    weg = set()
    for n, lead in enumerate(frei):  # nur direkt bestätigte Paare, keine Ketten über Dritte
        if lead["id"] in weg: continue
        vorher = len(weg)
        for x in frei[n + 1:]:
            if x["id"] in weg or bewertet(x) or urteil(lead, x) != "doppelt": continue
            if erledigt(lead) and entw[x["id"]] or x.get("covered") and entw[lead["id"]]: continue  # neue Entwicklung nicht an Erledigtem verstecken
            entw[lead["id"]] |= entw[x["id"]]
            links = {s["link"] for s in lead["sources"]}
            lead["sources"] = sorted(lead["sources"] + [s for s in x["sources"] if s["link"] not in links], key=lambda s: s["time"], reverse=True)[:8]
            lead["german"] = sorted(set(lead["german"]) | set(x["german"]))
            lead["hinweis"] = sorted(set(lead.get("hinweis") or []) | set(x.get("hinweis") or [])) or None
            lead["newestH"] = min(lead["newestH"], x["newestH"])
            a, b = lead.get("firstSeenH") or 0, x.get("firstSeenH") or 0  # push.py meldet nur Frisches: Bei Breaking zählt das Alter der Breaking-Karte
            lead["firstSeenH"] = max(a, b) if bool(lead.get("breaking")) == bool(x.get("breaking")) else a if lead.get("breaking") else b
            lead["auch"] = (lead.get("auch") or []) + [x["id"]]  # push.py: schon verschickte Nachricht nicht noch einmal melden
            for f in ("covered", "rival", "followup", "trend"):
                if not lead.get(f) and x.get(f): lead[f] = x[f]
            if x.get("breaking") and not lead.get("breaking") and not lead.get("breakingUpdate"):
                lead["breaking"], lead["known"] = x["breaking"], x.get("known")
            if x.get("updates"):
                lead["updates"] = sorted((lead.get("updates") or []) + [t for t in x["updates"] if t["id"] != lead["id"]], key=lambda t: t["time"], reverse=True)[:6]
            weg.add(x["id"])
        if lead.get("covered") and lead.get("breaking"):  # wie in newsradar.py: schon umgesetzt braucht keine Eilmarkierung
            lead["breaking"] = None; lead.pop("known", None)
        if len(weg) > vorher and not bewertet(lead):
            rescore(lead, len({s["name"] for s in lead["sources"]}))
    n_doppelt, updates = len(weg), 0
    vergeben = set()
    for lead in frei:  # Stände
        if lead["id"] in weg or lead["id"] in vergeben: continue
        for x in frei:
            if x is lead or x["id"] in weg or x["id"] in vergeben or bewertet(x) or x.get("breaking") or urteil(lead, x) != "stand": continue
            # An einer erledigten Karte (Note, umgesetzt) hängt nur der ältere Stand, eine neue Entwicklung bleibt eigene Karte
            if not neuer(lead, x) and (erledigt(lead) and not x.get("covered") or x.get("covered") and not lead.get("covered")): continue
            if erledigt(lead) and entw[x["id"]]: continue
            _als_update(lead, x)
            weg.add(x["id"]); vergeben.add(lead["id"]); updates += 1
    os.makedirs(os.path.dirname(END_CACHE), exist_ok=True)
    json.dump({"paare": dict(list(cache.items())[-12000:]), "weg": sorted(weg)}, open(END_CACHE, "w", encoding="utf-8"))
    status.update(zusammengefuehrt=n_doppelt, als_update=updates, gestrichen=len(gestrichen))
    return [x for x in karten_neu if x["id"] not in weg and x["id"] not in gestrichen], status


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
