"""Verletzungsmonitor für die Startseite (site/verletzungen.json).

Quelle: die offiziellen Verletzungslisten von NBA und WNBA bei ESPN (dieselbe ESPN-Schnittstelle wie die Ergebnisse).
Gezeigt werden alle deutschen Spieler (Liste aus config: results.german_players, german_people, dazu die Deutschen im Ausland)
und die Stars anderer Nationen (config: verletzungen.stars). Für EuroLeague und BBL gibt es keine offene Verletzungsliste.

Merkt sich den letzten Stand (.cache/verletzungen.json): geänderter Status = „neu“ (24 Std.), von der Liste verschwunden = „wieder fit“ (48 Std.).
"""
import json, os, re, time, unicodedata, urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "site", "verletzungen.json")
CACHE = os.path.join(HERE, ".cache", "verletzungen.json")
BER = ZoneInfo("Europe/Berlin")
LIGEN = {"NBA": "nba", "WNBA": "wnba"}

STATUS = {"Out": ("fällt aus", 4), "Doubtful": ("Einsatz unwahrscheinlich", 3), "Questionable": ("fraglich", 2),
          "Day-To-Day": ("fraglich", 2), "Probable": ("wahrscheinlich dabei", 1), "Suspension": ("gesperrt", 4)}
KOERPER = {"Ankle": "Knöchel", "Knee": "Knie", "Hamstring": "Oberschenkel", "Quadriceps": "Oberschenkel", "Thigh": "Oberschenkel", "Calf": "Wade",
           "Foot": "Fuß", "Back": "Rücken", "Lower Back": "unterer Rücken", "Shoulder": "Schulter", "Hip": "Hüfte", "Groin": "Leiste", "Adductor": "Adduktoren",
           "Wrist": "Handgelenk", "Hand": "Hand", "Finger": "Finger", "Thumb": "Daumen", "Elbow": "Ellbogen", "Achilles": "Achillessehne",
           "Concussion": "Gehirnerschütterung", "Illness": "Krankheit", "Rest": "Belastungssteuerung", "Personal": "persönliche Gründe",
           "Toe": "Zeh", "Abdomen": "Bauch", "Oblique": "Bauchmuskel", "Chest": "Brust", "Rib": "Rippe", "Neck": "Nacken", "Face": "Gesicht",
           "Eye": "Auge", "Nose": "Nase", "Head": "Kopf", "Lower Leg": "Unterschenkel", "Shin": "Schienbein", "Heel": "Ferse", "Leg": "Bein",
           "Arm": "Arm", "Forearm": "Unterarm", "Jaw": "Kiefer", "Pelvis": "Becken", "Plantar Fascia": "Plantarfaszie", "Not Injury Related": "nicht verletzungsbedingt",
           "Suspension": "Sperre", "Conditioning": "Fitness"}
ART = {"Sprain": "Verstauchung", "Strain": "Zerrung", "Fracture": "Bruch", "Soreness": "Beschwerden", "Sore": "Beschwerden", "Surgery": "OP",
       "Tear": "Riss", "Contusion": "Prellung", "Bruise": "Prellung", "Tendinitis": "Sehnenreizung", "Tendinopathy": "Sehnenreizung",
       "Inflammation": "Entzündung", "Dislocation": "Ausrenkung", "Spasms": "Krämpfe", "Tightness": "Verhärtung", "Impingement": "Einklemmung",
       "Bursitis": "Schleimbeutelentzündung", "Stress Reaction": "Stressreaktion", "Laceration": "Schnittwunde", "Hyperextension": "Überstreckung"}
SEITE = {"Left": "links", "Right": "rechts"}


def norm(n):
    n = unicodedata.normalize("NFKD", n or "").encode("ascii", "ignore").decode().lower()
    n = re.sub(r"[^a-z ]", " ", n)
    return " ".join(w for w in n.split() if w not in ("jr", "sr", "ii", "iii", "iv"))


def lade(p, d):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return d


def namen(cfg):
    de = set(cfg.get("results", {}).get("german_players", {})) | {k for k in cfg.get("german_people", {}) if " " in k}
    de |= {p["name"] for p in lade(os.path.join(HERE, "data", "abroad.json"), {}).get("players", [])}
    de |= {p.get("name", "") for p in lade(os.path.join(HERE, "data", "ncaa_germans.json"), {}).get("players", []) if isinstance(p, dict)}
    stars = set(cfg.get("verletzungen", {}).get("stars", [])) | {k for k in cfg.get("stars", {}) if " " in k}
    return {norm(n) for n in de if n}, {norm(n) for n in stars if n} - {norm(n) for n in de if n}


def holen(liga):
    u = "https://site.api.espn.com/apis/site/v2/sports/basketball/%s/injuries" % liga
    return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=20))


def beschreibung(d):
    """„Knie rechts · Zerrung“ – ohne Artikel, damit es grammatisch immer passt."""
    d = d or {}
    teil = KOERPER.get(d.get("type") or "", d.get("type") or "")
    det = d.get("detail") or ""
    art = ART.get(det, "" if det.lower() in ("", "not specified", "other") else det)
    seite = SEITE.get(d.get("side") or "", "")
    if teil in ("Krankheit", "Belastungssteuerung", "persönliche Gründe", "nicht verletzungsbedingt", "Sperre", "Fitness", "Gehirnerschütterung"):
        return teil
    return " · ".join(x for x in (" ".join(x for x in (teil, seite) if x), art) if x)


def main():
    cfg = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
    de, stars = namen(cfg)
    alt = lade(CACHE, {"spieler": {}})
    jetzt = time.time()
    spieler, fehler = {}, []
    for liga, slug in LIGEN.items():
        try:
            d = holen(slug)
        except Exception as e:
            fehler.append("%s: %s" % (liga, str(e)[:80]))
            continue
        if (d.get("season") or {}).get("type") == 4:   # Sommerpause der Liga: Liste ist veraltet
            continue
        for t in d.get("injuries", []):
            for i in t.get("injuries", []):
                a = i.get("athlete") or {}
                n = norm(a.get("displayName"))
                if n not in de and n not in stars:
                    continue
                st, stufe = STATUS.get(i.get("status"), (i.get("status") or "", 1))
                det = i.get("details") or {}
                if (det.get("fantasyStatus") or {}).get("abbreviation") == "OFS":
                    st, stufe = "Saison-Aus", 5
                link = next((l["href"] for l in a.get("links", []) if "playercard" in l.get("rel", [])), "")
                team = (a.get("team") or {}).get("displayName") or t.get("displayName", "")
                spieler[n] = {"name": a.get("displayName"), "team": team, "liga": liga, "deutsch": n in de, "status": st, "stufe": stufe,
                              "grund": beschreibung(det), "rueckkehr": det.get("returnDate") or "", "seit": (i.get("date") or "")[:10],
                              "info": (i.get("shortComment") or "")[:300], "link": link}
    vorher = alt.get("spieler", {})
    if not fehler:   # nur bei vollständigem Abruf vergleichen, sonst wären alle „wieder fit“
        erster = not alt.get("t")   # erster Lauf: nichts als neu markieren
        for n, s in spieler.items():
            v = vorher.get(n)
            s["geaendert"] = v.get("geaendert", 0) if v and v.get("status") == s["status"] and v.get("grund") == s["grund"] else 0 if erster else jetzt
        fit = {n: v for n, v in alt.get("fit", {}).items() if jetzt - v["t"] < 48 * 3600 and n not in spieler}
        for n, v in vorher.items():
            if n not in spieler and v.get("stufe", 0) >= 2:
                fit[n] = {"name": v["name"], "team": v["team"], "liga": v["liga"], "deutsch": v["deutsch"], "t": jetzt, "vorher": v["grund"] or v["status"]}
    else:
        for n, s in spieler.items():
            s["geaendert"] = (vorher.get(n) or {}).get("geaendert", 0)
        fit = alt.get("fit", {})
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    json.dump({"t": jetzt, "spieler": spieler, "fit": fit}, open(CACHE, "w", encoding="utf-8"), ensure_ascii=False)
    xs = sorted(spieler.values(), key=lambda s: (not s["deutsch"], -s["stufe"], s["name"]))
    for s in xs:
        s["neu"] = bool(s["geaendert"]) and jetzt - s["geaendert"] < 24 * 3600
        s.pop("geaendert", None)
    out = {"stand": datetime.now(BER).isoformat(timespec="minutes"), "spieler": xs,
           "fit": sorted(({k: v[k] for k in ("name", "team", "liga", "deutsch", "vorher")} for v in fit.values()), key=lambda v: (not v["deutsch"], v["name"])),
           "fehler": fehler}
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False)
    print("Verletzungen: %d (davon %d Deutsche), %d wieder fit%s" % (len(xs), sum(s["deutsch"] for s in xs), len(fit), (" · Fehler: " + "; ".join(fehler)) if fehler else ""))


if __name__ == "__main__":
    main()
