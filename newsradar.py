#!/usr/bin/env python3
"""BBW-Newsradar: holt Basketball-News aus RSS und Google News, bewertet sie für
basketball-world.news und schreibt das Ergebnis nach feed.json.

Aufruf:  python3 newsradar.py            (schreibt feed.json neben dieses Skript)
Nur Python-Standardbibliothek, läuft ab Python 3.8.
"""
import json, re, time, hashlib, html, unicodedata, urllib.request, urllib.parse, sys, os
import concurrent.futures as cf
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept": "application/rss+xml,application/xml,text/xml,*/*"}
NOW = datetime.now(timezone.utc)

# ---------- Hilfsfunktionen ----------
def norm(s):
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).replace("ß", "ss")

def rx(name):
    n = re.escape(norm(name))
    flags = 0 if (name.isupper() and len(name) <= 5) else re.I   # Kürzel wie BBL, DBB, MBC exakt
    return re.compile(r"(?<![\w-])" + n + r"(?![\w])", flags)

def compile_dict(d):
    return [(k, v, rx(k)) for k, v in d.items()]

# Lücken-Analyse (gaps.py): zusätzliche Suchanfragen und deutsche Namen, die das Radar bisher nicht kannte
try:
    GAPS = json.load(open(os.path.join(HERE, "data", "gaps.json"), encoding="utf-8"))
except Exception:
    GAPS = {}
for _n, _w in (GAPS.get("people") or {}).items():
    CFG["german_people"].setdefault(_n, _w)
# Deutsche Profis im Ausland (abroad.py, wöchentlich von Claude genannt und über Google News bestätigt)
try:
    ABROAD = json.load(open(os.path.join(HERE, "data", "abroad.json"), encoding="utf-8"))
except Exception:
    ABROAD = {}
for _p in ABROAD.get("players", []):
    CFG["german_people"].setdefault(_p["name"], _p["gewicht"])
# Deutsche College-Spieler (Redaktionsliste in config.json)
for _n in (CFG["results"].get("ncaa_players") or {}):
    CFG["german_people"].setdefault(_n, 10)
PEOPLE = compile_dict(CFG["german_people"])
CLUBS = compile_dict(CFG["german_clubs"])
STARS = compile_dict(CFG["stars"])
LEGENDEN = compile_dict(CFG.get("legenden", {}))  # Legenden im Ruhestand (und ihre Familien, z. B. „Sohn von Dwyane Wade“): prominenter Bezug

NBA_TEAMS = r"Hawks|Celtics|Nets|Hornets|Bulls|Cavaliers|Cavs|Mavericks|Mavs|Nuggets|Pistons|Warriors|Rockets|Pacers|Clippers|Lakers|Grizzlies|Heat|Bucks|Timberwolves|Wolves|Pelicans|Knicks|Thunder|Magic|76ers|Sixers|Suns|Trail Blazers|Blazers|Kings|Spurs|Raptors|Jazz|Wizards"
COMP_RULES = [
    ("ProA/DBBL", re.compile(r"\bProA\b|\bProB\b|DBBL|Damen Basketball|2\. Basketball", re.I)),
    ("WNBA", re.compile(r"\bWNBA\b|\bLiberty\b|\bLynx\b|\bAces\b|Fever\b|\bSky\b|Sparks|Valkyries|Mercury|Dream\b", 0)),
    ("NCAA", re.compile(r"\bNCAA\b|college basketball|March Madness|\bCollege\b|Duke|Kentucky|Gonzaga|UConn|Virginia Cavaliers|Big Ten|\bSEC\b|\bACC\b", 0)),
    ("Nationalteams", re.compile(r"national team|Nationalmannschaft|Nationalteam|WM-Quali|World Cup qualif|EuroBasket|FIBA World Cup|DBB-Team|DBB-Frauen|Bundestrainer|Länderspiel", re.I)),
    ("EuroCup/BCL/FEC", re.compile(r"EuroCup|Champions League|\bBCL\b|Europe Cup|Eurocup", re.I)),
    ("EuroLeague", re.compile(r"EuroLeague|Euroleague|Eurolega|Evroliga|Ευρωλίγκα|Ολυμπιακ|Παναθηναϊκ|Φενερμπαχ|Ζάλγκιρις|Ρεάλ Μαδρίτης|Μπαρτσελόνα|Μονακό|Παρτίζαν|Ερυθρός Αστέρας|Real Madrid|Barcelona|Barça|Barca\b|Panathinaikos|Olympiacos|Olympiakos|Fenerbahce|Fenerbahçe|Efes|Zalgiris|Žalgiris|Partizan|Crvena|Red Star|Roter Stern|Maccabi|Hapoel|Monaco|Virtus|Bologna|Olimpia Milano|Armani|Baskonia|Valencia Basket|Paris Basketball|ASVEL|Dubai Basketball", 0)),
    ("BBL", re.compile(r"\bBBL\b|Basketball-Bundesliga|Basketball Bundesliga|easyCredit|Bayern|Alba|ALBA|Trier|Telekom Baskets|ulm\b|Ulm\b|Chemnitz|Seawolves|Vechta|Towers|Oldenburg|Ludwigsburg|Würzburg|Jena|Hagen|Braunschweig|Skyliners|Bamberg|Weißenfels|MBC\b", 0)),
    ("NBA", re.compile(r"\bNBA\b|G League|G-League|" + NBA_TEAMS, 0)),
]
SOURCE_COMP = {"Hoops Rumors": "NBA", "The Stein Line": "NBA", "CBS Sports NBA": "NBA", "The Athletic": "NBA", "NetsDaily": "NBA",
               "Eurohoops": "EuroLeague", "Sportando": "EuroLeague", "TalkBasket": "EuroLeague", "DBB": "Nationalteams",
               "2. Basketball-Bundesliga": "ProA/DBBL", "Sportschau": "BBL", "Spiegel": "BBL"}

NBA_DE = re.compile(r"Franz Wagner|Moritz Wagner|da Silva|Hartenstein|Schr[öo]e?der|Kleber|Hukporti|Steinbach|Christian Anderson", 0)
BASKET = re.compile(r"basketball|basket|baloncesto|pallacanestro|basketbol|Eurolega|Evroliga|Evrokup|Eurocup|košark|kosark|μπάσκετ|Ευρωλίγκα|Euroleague|Liga Endesa|\bACB\b|\bLBA\b|Betclic|\bNBA\b|EuroLeague|\bBBL\b|\bDBB\b|dunk|rebound|three-pointer|Dreier|Korb|point guard|Playoffs|" + NBA_TEAMS, re.I)

TYPES = [  # (Typ, Punkte, Regex) – stärkster Treffer zählt
    # Meinung, Ranglisten, Trade-Ideen, Noten-Texte: kein neuer Fakt (Abzug im Score, schnellere Alterung)
    ("Meinung", 3, re.compile(r"trade ideas?|mock trade|trade (targets?|packages?|proposals?|candidates)|landing spots?|ranking (the|every)|rankings?\b|\bgrades?\b|grading|overreactions?|predictions?|bold take|hot take|winners (and|&) losers|takeaways|things (we|to) |observations|mailbag|best (and|&) worst|biggest (surprises|disappointments)|^\d+ (players|teams|trades|reasons|things|moves|takeaways|stars)\b|\b(should|must|needs? to)\b|what if|dream (scenario|trade)|\bverdict\b|Kolumne|Kommentar\b|Meinung\b|\bsollten?\b|op-ed", re.I)),
    ("Transfer offiziell", 20, re.compile(r"\bofficial(ly)?\b|offiziell|\bsigns? (with|a |to |contract|deal|extension|two-|three-|four-|five-|multi)|\bsigned (with|a|to)|\bsigning\b|unterschrieben|agree[sd]? to|\binks?\b|\bextension\b|verlängert|unterschreibt|unterzeichnet|wechselt|verpflichtet|Neuzugang|traded|acquire[sd]?|waive[sd]?|released|entlassen\b.*Spieler|fichaje|\bficha\b|renueva|ufficiale|ingaggia|rinnova|prolonge|\bsigne\b|officiel", re.I)),
    ("Trainerwechsel", 18, re.compile(r"\bfired\b|dismiss|parts ways|head coach.*(hire|named)|Trainer.*(entlassen|gefeuert|trennt)|trennt sich|Trainerwechsel|neuer (Head)?[Cc]oach|neuer Trainer|destituid|destitución|nuevo entrenador|esonerat|nuovo allenatore|limogé|nouvel entraîneur", re.I)),
    ("Verletzung", 16, re.compile(r"injur|out for|sidelined|surgery|torn|sprain|fracture|ACL|Achilles|concussion|Verletz|fällt .*aus|Ausfall|Operation|Kreuzband|ruled? out|rule out|questionable|doubtful|day-to-day|Comeback nach|comeback from injury|return(s|ing)? from|lesión|lesionad|infortunio|blessure|blessé", re.I)),
    ("Sperre/Strafe", 14, re.compile(r"suspend|suspension|\bfined\b|ejected|Sperre|gesperrt|Geldstrafe|Strafe", re.I)),
    # Aufreger und Kurioses abseits des Spielfelds (Eklat, Fan-Szene, Entschuldigung, virale Geschichte) greift die Redaktion gern auf
    ("Aufreger/Kurioses", 14, re.compile(r"apologi[sz]|entschuldigt|backlash|outrage|Empörung|empört|heckl|altercation|confront|goes after|scuffle|brawl|Schlägerei|Rangelei|geht auf .{0,30}los|\bviral\b|bizarre|kurios|skurril|hilarious|podcast|Instagram|TikTok|social media|trolled|\bmocks?\b|\bbeef\b|Seitenhieb|Eklat|Skandal|scandal|free tickets|Gratis-Tickets|Sparmaßnahme", re.I)),
    ("Gerücht", 12, re.compile(r"rumou?r|report(ed|edly)|interest(ed)? in|eyeing|targets?\b|could (sign|trade|land)|considering|trade (talks|market|candidate)|Gerücht|Interesse|soll\b|angeblich|Medienbericht|buhlt", re.I)),
    ("Rekord", 12, re.compile(r"record|career[- ]high|milestone|history|historic|first since|Rekord|Karrierebestwert|historisch|Meilenstein|Bestwert", re.I)),
    ("Kontroverse", 12, re.compile(r"racis|lawsuit|sue[sd]?\b|arrest|feud|slams?\b|blasts?\b|rips?\b|controvers|Eklat|Rassis|Streit|Ärger|Kritik|attackiert|wettert", re.I)),
    ("Spiel", 8, re.compile(r"\bbeat(s)?\b|defeat|\bwin(s)?\b|\bloss\b|rout|edge[sd]? |rally|overtime|buzzer|game recap|siegt|gewinnt|verliert|Niederlage|\bSieg\b|Krimi|Pleite|Erfolg|bezwingt|unterliegt|\d{2,3}[:\-]\d{2,3}", re.I)),
    ("Stimmen/Analyse", 6, re.compile(r"says|said|explains|on why|why |how |what |takeaways|analysis|grades|power rankings|sagt|erklärt|Analyse|warum|wieso|was .* bedeutet", re.I)),
]
MEINUNG_NICHT = re.compile(r"per report|reportedly|report:|\breveals?\b|\bsays?\b|\badmits?\b|weighs in|fans (rip|slam|blast)|\bslams?\b|\brips?\b|Shams|Charania|Stein\b", re.I)  # Zitate und Insider-Meldungen sind keine Meinungsstücke
NOISE = re.compile(r"what does .{0,40} mean|how does .{0,40} work|explained:|fantasy|Practice:|TV & Stream|TV and Stream|^Watch |^Wie |Sendetermin|Pregame|Roster\b|Live Updates|Game Preview|[Ss]chedule|/ 20\d\d-|News and Rumors|Bilder vom|Fotos|Galerie|Bildergalerie|waiver|Livestream|Fan-Infos|injury report|injury update ahead|status (for|vs)|preview|Vorbericht|so sehen Sie|wo läuft|odds|\bbet(s|ting)?\b|picks?\b|prediction|parlay|\bprops?\b|best bets|DFS|how to watch|live stream|tickets?\b|Spielplan|Tipp|Prognose|Quoten|Wettquoten|Liveticker|im TV|im Stream|Übertragung|Game Summary|box score", re.I)

SRC_Q = {"the athletic": 10, "the stein line": 10, "espn": 9, "nba.com": 8, "orlando sentinel": 8, "hoopshype": 8, "basketnews.com": 8, "basketnews": 8,
         "eurohoops": 8, "euroleague basketball": 9, "hoops rumors": 7, "bleacher report": 7, "cbs sports": 7, "the oklahoman": 7, "new york post": 6,
         "yahoo sports": 6, "sportando": 7, "talkbasket": 5, "talkbasket.net": 5, "clutchpoints": 4, "fadeaway world": 3, "hitc": 3, "thescore": 6, "spotrac": 6,
         "dbb": 9, "easycredit bbl": 9, "sportschau": 8, "sportschau.de": 8, "der spiegel": 7, "spiegel": 7, "sport1": 6, "bild": 6, "sport bild": 6,
         "tagesspiegel": 7, "berliner morgenpost": 7, "die zeit": 6, "sz.de": 7, "süddeutsche zeitung": 7, "faz": 7, "ndr.de": 7, "mdr.de": 7, "br24": 7,
         "general-anzeiger bonn": 7, "volksfreund": 7, "freie presse": 7, "main-post": 7, "nordwest-zeitung": 7, "nwzonline": 7, "ostsee-zeitung": 7,
         "hamburger abendblatt": 7, "südwest presse": 7, "abendzeitung münchen": 7, "tz": 6, "merkur": 6, "frankfurter rundschau": 6, "netsdaily": 6,
         "2. basketball-bundesliga": 8, "news.de": 2, "magentasport": 7, "dyn": 7}
OWN = re.compile(r"basketball-world|kicker", re.I)
# Deutsche Konkurrenz: Hat sie ein Thema schon, und vor allem: Hat sie etwas Exklusives (Interview, eigene Information)?
RIVAL = re.compile(r"sport ?bild|^bild$|sport1|spox|sportschau|spiegel|süddeutsche|sz\.de|\bfaz\b|tagesspiegel|magentasport|\bdyn\b|t-online|ran\.de|\bwelt\b|n-tv|zeit|rundschau|morgenpost|abendzeitung|merkur|^tz$|ndr|mdr|br24|wdr|swr", re.I)
EXCL = re.compile(r"interview|exklusiv|im gespräch|im talk|verrät|spricht über|packt aus|offenbart|enthüllt|erfuhr|nach (sport ?)?bild-informationen|nach informationen (von|der|des)", re.I)
def src_quality(name, fallback):
    n = name.lower().strip()
    if n in SRC_Q: return SRC_Q[n]
    for k, v in SRC_Q.items():
        if k in n: return v
    return 3 if name.startswith("www.") or fallback is None else min(fallback, 4)

SKILL = {"Meinung": "/feature", "Transfer offiziell": "/news", "Trainerwechsel": "/news", "Verletzung": "/news", "Sperre/Strafe": "/news",
         "Gerücht": "/news", "Aufreger/Kurioses": "/news", "Rekord": "/slideshow oder /news", "Kontroverse": "/news", "Stimmen/Analyse": "/news",
         "Spiel": "/spielbericht", "Meldung": "/news", "O-Töne (Verein)": "/news"}

STOP = set(norm(w).lower() for w in """the and for with from that this after into over will have has his her their they them what when where while about more than just been were are was its it's who why how new news game games season team teams player players
nba basketball report reports says said vs der die das und mit von für den dem des ein eine einer nach bei auf aus ist sind wird werden zum zur gegen auch noch nicht sich über unter wie was wer wieder jetzt nun
basketball-bundesliga bundesliga sport spiel spieler trainer team sieg niederlage heute live""".split())

IGNORE_SRC = set(CFG.get("ignore_sources", []))
# Vereinsberichte: Gegner muss ein BBL-Klub sein; Fußball (fcbayern.com liefert beides) bleibt draußen
CLUB_GAME = re.compile(r"Bonn|ALBA|Ulm|Chemnitz|Ludwigsburg|Bamberg|Würzburg|Rostock|Skyliners|Braunschweig|Weißenfels|MBC|Göttingen|Towers|Jena|Oldenburg|Heidelberg|Vechta|Trier|Bayreuth|Gießen|Bremerhaven|Crailsheim|Tübingen", re.I)
FOOTBALL = re.compile(r"Champions League|Bundesliga(?!.*Basket)|DFB|Union|Eintracht|HSV|Hertha|Elfmeter|\bTore?\b|Kompany|Kane|Musiala|Allianz Arena|Slavia|Fußball|Frauen", re.I)
CLUB_SRC = re.compile("|".join(re.escape(x) for x in CFG.get("club_sources", [])) or r"(?!)", re.I)  # offizielle Vereinsseiten
IGNORE_DOM = [d for d in CFG.get("ignore_sources", []) if "." in d]

def tokens(t):
    return set(w for w in re.findall(r"[a-z0-9]{4,}", norm(t).lower()) if w not in STOP)

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December|Januar|Februar|März|Mai|Juni|Juli|Oktober|Dezember"
CAPSTOP = set(MONTHS.split("|")) | set("Los Angeles New York Golden State Oklahoma Minnesota San Antonio Portland Trail Blazers Basketball Bundesliga Sport Spiel Sieg Niederlage Team Trainer Coach Fans Fan Game Season Report News Live Video Heute Nach Gegen Warum Wie Was Der Die Das Ein Eine The And With After How Why What Who When NBA BBL".split())
GENERIC = re.compile(r"^(" + NBA_TEAMS + r"|Orlando|Charlotte|Brooklyn|Oklahoma|City|Bayern|Alba|ALBA|Berlin|Notes|Baskets|Basketball-Bundesliga|EuroLeague|Euroleague|Cup)$")
def caps(t):
    return set(w for w in re.findall(r"\b[A-ZÄÖÜ][\wäöüÄÖÜß'.-]{2,}", t) if w not in CAPSTOP and not GENERIC.match(w))

TEAM_ALIAS = {"cavs": "cavaliers", "mavs": "mavericks", "wolves": "timberwolves", "sixers": "76ers"}
def teams(t):
    return set(TEAM_ALIAS.get(w.lower(), w.lower()) for w in re.findall(r"\b(?:" + NBA_TEAMS + r")\b", t))

def conflict(a, b):
    """Zwei Meldungen über verschiedene Spieler oder Teams (z. B. gleiche Floskel „provide injury update on“
    für Curry und Barrett) dürfen nicht über die Wortähnlichkeit zusammenfallen."""
    da, db = a.get("dates", set()), b.get("dates", set())
    if da and db and not (da & db):
        return 2  # verschiedene Tage trennen immer (z. B. „Nightly Recap | December 4“ und „… December 5“)
    pa, pb = a["caps"], b["caps"]
    if pa and pb and not (pa & pb):
        return True
    ta, tb = a["teams"], b["teams"]
    return bool(ta and tb and not (ta & tb))  # verschiedene Teams, z. B. zwei Spiele am selben Abend

def dates(t):
    return set(m.lower() for m in re.findall(r"(?:" + MONTHS + r")\s+\d{1,2}\b|\b\d{1,2}\.\s*(?:" + MONTHS + r")", t))

def clean(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(s or "")))
    return re.sub(r"\s+", " ", s).strip()

def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
        return r.read().decode("utf-8", "ignore")

def parse_items(xml):
    out = []
    for block in re.findall(r"<item[\s>].*?</item>|<entry[\s>].*?</entry>", xml, re.S):
        g = lambda tag: (re.search(r"<%s[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</%s>" % (tag, tag), block, re.S) or [None, ""])[1]
        link = g("link") or (re.search(r'<link[^>]+href="([^"]+)"', block) or [None, ""])[1]
        src = re.search(r"<source[^>]*>(.*?)</source>", block)
        date = g("pubDate") or g("published") or g("updated") or g("dc:date")
        try:
            try:
                dt = parsedate_to_datetime(date)
            except Exception:
                dt = datetime.fromisoformat(date.replace("Z", "+00:00"))
            if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
        title = clean(g("title"))
        if not title:  # Social-Media-Posts (Bluesky) haben keinen Titel: Posttext als Titel
            txt = re.sub(r"https?://\S+|\b\S+\.(com|net|ly|co)/\S*", "", clean(g("description"))).strip()
            title = (txt[:180].rsplit(" ", 1)[0] + " …") if len(txt) > 180 else txt
        out.append({"title": title, "link": clean(link), "time": dt, "desc": clean(g("description"))[:260],
                    "gsource": clean(src.group(1)) if src else None})
    return out

# ---------- Abruf ----------
def load_sources():
    jobs = []
    for f in CFG["feeds"]:
        jobs.append((f["name"], f["url"], f["q"], f.get("basket", False), False))
    try:
        import abroad
        extra = abroad.queries([g["q"] for g in CFG["google_news"]])
    except Exception:
        extra = []
    for g in CFG["google_news"] + [dict(g, q_score=6) for g in GAPS.get("queries", [])] + extra:
        p = {"en": "hl=en-US&gl=US&ceid=US:en", "de": "hl=de&gl=DE&ceid=DE:de", "es": "hl=es&gl=ES&ceid=ES:es",
             "it": "hl=it&gl=IT&ceid=IT:it", "fr": "hl=fr&gl=FR&ceid=FR:fr", "el": "hl=el&gl=GR&ceid=GR:el",
             "sr": "hl=sr&gl=RS&ceid=RS:sr"}[g["lang"]]
        u = "https://news.google.com/rss/search?q=" + urllib.parse.quote(g["q"]) + "&" + p
        jobs.append(("Google News: " + g["q"], u, g["q_score"], g.get("basket", False), True))
    # Allgemeine Medien (AP, USA Today, Boston Globe …): nur Artikel mit NBA-Bezug im Titel, Fanseiten raus
    gopt = {"Google News: " + g["q"]: g for g in CFG["google_news"] if g.get("nur_nba") or g.get("ohne_quelle") or g.get("ohne_titel")}
    namen = set(CFG["stars"]) | set(CFG.get("verletzungen", {}).get("stars", []))
    namen |= {n.split()[-1] for n in namen if " " in n and len(n.split()[-1]) >= 6}   # Nachnamen wie „Antetokounmpo“
    NBA_TITEL = re.compile(r"\bNBA\b|All-Star|" + NBA_TEAMS + "|" + "|".join(r"\b%s\b" % re.escape(k) for k in sorted(namen, key=len, reverse=True) if len(k) >= 5), re.I)
    items, ok, failed = [], [], []
    def run(job):
        name, url, q, basket, is_g = job
        for attempt in range(4):
            try:
                return job, parse_items(fetch(url))
            except Exception as e:
                err = str(e)[:80]
                if "429" not in err and attempt >= 1: break
                # Google News drosselt bei vielen Suchen kurz („Too Many Requests“): länger warten, dann erneut
                time.sleep(8 * (attempt + 1) if "429" in err else 1.5)
        return job, err
    with cf.ThreadPoolExecutor(6) as ex:
        for job, res in ex.map(run, jobs):
            name, url, q, basket, is_g = job
            if isinstance(res, str):
                failed.append({"name": name, "error": res}); continue
            ok.append({"name": name, "count": len(res)})
            for it in res:
                src = it["gsource"] if is_g and it["gsource"] else name
                title = it["title"]
                if is_g and it["gsource"] and title.endswith(" - " + it["gsource"]):
                    title = title[: -len(it["gsource"]) - 3]
                title = re.sub(r"\s+[-|]\s+(SZ\.de|Sport|BILD|SPORT1)$", "", title).strip()
                if re.search(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]", title): continue
                # abgeschnittene Zitat-Schnipsel (HoopsHype, auch über Yahoo weiterverbreitet) und reine Fan-Reaktionen ohne Inhalt
                if re.search(r"(…|\.\.\.)$", title) or re.search(r"\bFans (React|Pile On|Scoff|Blast|Roast|Erupt)", title): continue
                go = gopt.get(name)
                if go and ((go.get("nur_nba") and not NBA_TITEL.search(title)) or (go.get("ohne_quelle") and re.search(go["ohne_quelle"], src)) or (go.get("ohne_titel") and re.search(go["ohne_titel"], title, re.I))): continue
                own = bool(OWN.search(src))
                qq = q if not is_g else src_quality(src, q)
                if is_g: it["desc"] = ""
                items.append({**it, "title": title, "source": src, "q": qq, "basket": basket, "feed": name, "own": own})
    return items, ok, failed

QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "„": '"', "–": "-", "—": "-"})

def cap_sources(clusters):
    """Massenquellen begrenzen (config „quellen_limit“, z. B. Yahoo Sports: 12): Themen, die NUR aus dieser Quelle
    kommen, bleiben mit den besten N je Lauf drin. Themen, die auch andere Quellen melden, zählen nicht mit."""
    lim = CFG.get("quellen_limit", {})
    if not lim: return clusters, {}
    used, out, cut = {}, [], {}
    for c in sorted(clusters, key=lambda c: -max(x["base"] for x in c["items"])):
        srcs = {x["source"] for x in c["items"]}
        if len(srcs) == 1 and (s := next(iter(srcs))) in lim:
            used[s] = used.get(s, 0) + 1
            if used[s] > lim[s]:
                cut[s] = cut.get(s, 0) + 1; continue
        out.append(c)
    return out, cut

BBW_API = {}  # Zustand der Schlagzeilen-Schnittstelle (für feed.json, zur Fehlersuche)
def bbw_recent():
    out = []
    for p in (1, 2, 3, 4):
        j = None
        for attempt in range(2):
            try:
                j = json.loads(fetch("https://www.basketball-world.news/api/headlines/%d/25" % p)); break
            except Exception as e:
                BBW_API["fehler"] = str(e)[:120]
                time.sleep(2)
        for h in (j or {}).get("headlines", []):
            try:
                dt = datetime.strptime(h["datePublished"][4:24], "%b %d %Y %H:%M:%S").replace(tzinfo=timezone(__import__("datetime").timedelta(hours=1)))
            except Exception:
                continue
            path = {"Article": "artikel", "Slideshow": "slideshow", "VideoTeaser": "videos"}.get(h["type"])
            url = ("https://www.basketball-world.news/%s/%s-%s" % (path, h["urlFriendly"], h["id"])) if path else (h.get("teaserLink") or "https://www.basketball-world.news/schlagzeilen")
            out.append({"title": h["title"], "time": dt, "url": url, "caps": caps(h["title"]), "tok": tokens(h["title"])})
    BBW_API["schlagzeilen"] = len(out)
    if out:
        BBW_API["neueste"] = max(x["time"] for x in out).isoformat()
    return out

def remember_coverage(out, bbw):
    """Merkt sich dauerhaft, welche Radar-Themen basketball-world.news umgesetzt hat (Lernsignal), und die
    BBW-Schlagzeilen der letzten 14 Tage (Grundlage der täglichen Analyse in rules.py)."""
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    os.makedirs(base, exist_ok=True)
    try:
        cov = json.load(open(os.path.join(base, "coverage.json"), encoding="utf-8"))
    except Exception:
        cov = []
    known = {e["id"] for e in cov}
    for x in out:
        if x["covered"] and not x["covered"].get("manual") and x["id"] not in known:
            cov.append({"id": x["id"], "t": NOW.isoformat(), "title": x["title"], "bbw": x["covered"]["title"], "feat": x["feat"],
                        "parts": {k: x["parts"][k] for k in ("G", "K", "T", "S", "Q", "C")},
                        "score": x.get("scoreRaw", x["score"])})
    cov = cov[-1500:]
    json.dump(cov, open(os.path.join(base, "coverage.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    try:
        hl = json.load(open(os.path.join(base, "bbw_headlines.json"), encoding="utf-8"))
    except Exception:
        hl = []
    seen = {h["url"] for h in hl}
    for b in bbw:
        if b["url"] not in seen and b["title"] not in {h["title"] for h in hl} and ("basketball-world.news" in b["url"] or b.get("own")):
            hl.append({"title": b["title"], "url": b["url"], "time": b["time"].isoformat()}); seen.add(b["url"])
    cutoff = (NOW - timedelta(days=14)).isoformat()
    hl = sorted([h for h in hl if h["time"] >= cutoff], key=lambda h: h["time"])
    json.dump(hl, open(os.path.join(base, "bbw_headlines.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=0)

# ---------- Bewertung ----------
def score_item(it):
    text = it["title"] + " " + it["desc"]
    nt = norm(text)
    ger, G = [], 0
    for name, w, r in PEOPLE + CLUBS:
        if r.search(nt):
            ger.append(name); G = max(G, w)
    # mehrdeutige Kurzformen nur im passenden Kontext
    if re.search(r"\bWagner\b", text) and re.search(r"Magic|Orlando|Nets|Brooklyn|Bruder|brothers", text): ger.append("Wagner"); G = max(G, 36)
    if re.search(r"\bda Silva\b", text) and re.search(r"Magic|Orlando", text): ger.append("da Silva"); G = max(G, 32)
    if re.search(r"\bObst\b", text) and re.search(r"Bayern|DBB|Dreier|EuroLeague|Nationalmannschaft", text): ger.append("Obst"); G = max(G, 28)
    if re.search(r"\bSchr[öo]der\b", text) and re.search(r"Hornets|Charlotte|DBB|NBA", text): ger.append("Schröder"); G = max(G, 32)
    if re.search(r"\b(Germany|German|Deutschland|deutsche[rn]?)\b", text) and BASKET.search(text): G = max(G, 18); ger.append("Deutschland-Bezug")
    for name, w in CFG.get("german_teams", {}).items():
        if re.search(r"\b" + re.escape(name) + r"\b", text) and BASKET.search(text):
            G = max(G, w)
    S = max([w for n, w, r in STARS if r.search(nt)] or [0])
    stars = [n for n, w, r in STARS if r.search(nt)]
    leg = [(n, w) for n, w, r in LEGENDEN if r.search(nt)]
    if leg:
        S = max(S, max(w for _, w in leg)); stars += [n for n, _ in leg if n not in stars]
    people_hit = any(r.search(nt) for n, w, r in PEOPLE)
    is_basket = it["basket"] or bool(BASKET.search(text)) or people_hit or S > 0
    comp = next((c for c, r in COMP_RULES if r.search(text)), None)
    if not comp:
        if S or NBA_DE.search(text) or "hoopshype" in it["source"].lower(): comp = "NBA"
        else: comp = SOURCE_COMP.get(it["feed"], "Sonstiges")
    K = CFG["competitions"].get(comp, 3)
    ttype, T = "Meldung", 4
    for name, pts, r in TYPES:
        if r.search(it["title"]):
            if name == "Meinung" and MEINUNG_NICHT.search(it["title"]): continue
            ttype, T = name, pts; break
    if ttype == "Transfer offiziell" and next(r for n, p, r in TYPES if n == "Gerücht").search(it["title"]):
        ttype, T = "Gerücht", 12
    noise = bool(NOISE.search(it["title"]))
    if noise: T -= 6
    if comp == "ProA/DBBL" or comp == "WNBA" and G: T += 4   # bewusst gesetzter Lücken-Bonus aus der Themenanalyse
    return {"G": G, "K": K, "T": T, "S": S, "Q": it["q"], "ger": sorted(set(ger)), "stars": stars,
            "comp": comp, "type": ttype, "basket": is_basket, "noise": noise}

# Halbwertszeit der Frische in Stunden je Nachrichtentyp: Eilmeldungen veralten schneller als Hintergrund und Stimmen
HALF = {"Transfer offiziell": 20, "Trainerwechsel": 20, "Verletzung": 18, "Sperre/Strafe": 20, "Spiel": 14, "Gerücht": 24,
        "Meldung": 30, "Kontroverse": 30, "Aufreger/Kurioses": 30, "Rekord": 36, "Stimmen/Analyse": 48, "Meinung": 20}
NAMENSFOLGE = re.compile(r"[A-ZÄÖÜ][\wäöüÄÖÜßćčšžđ'.-]+(?:\s+[A-ZÄÖÜ][\wäöüÄÖÜßćčšžđ'.-]+)*")
def nachnamen(t):
    """Nachnamen in einer Schlagzeile (letztes Wort jeder Namensfolge, ohne Jr./III und Teamnamen): „Michael Porter Jr.“ -> Porter."""
    out = set()
    for seq in NAMENSFOLGE.findall(t):
        w = [x.rstrip(".,'’") for x in seq.split() if x.rstrip(".") not in ("Jr", "Sr", "II", "III", "IV")]
        if len(w) >= 2 and len(w[-1]) > 3 and not re.fullmatch(NBA_TEAMS, w[-1]) and w[-1] not in CAPSTOP:
            out.add(w[-1])
    return out

def merkmale(x):
    """Woran dedupe.endpruefung mögliche Doppelungen erkennt: Namen, Wörter der Originaltitel, deutsche Wörter."""
    ti, de = [x["title"]] + [s["title"] for s in x["sources"]], x.get("aiTitle") or ""
    namen = set().union(*(nachnamen(t) | caps(t) for t in ti)) | nachnamen(de)
    return ({norm(w).lower().rstrip(".'s’") for w in namen}, set().union(*(tokens(t) for t in ti)), tokens(de + " " + (x.get("summary") or "")))

def wettbewerb_plaetze(out):
    """Feste Plätze: Das stärkste Thema je Wettbewerb (EuroLeague, BBL …) rückt in die oberen 30, wenn es nur knapp
    dahinter liegt (Baustein W, höchstens 20 Punkte). Sonst verdrängen die vielen NBA-Themen alles andere."""
    PL, n = CFG.get("wettbewerb_plaetze", {}), CFG.get("wettbewerb_plaetze_oben", 30)
    if not PL or len(out) <= n: return
    th, cand = CFG["thresholds"], []
    for comp, k in PL.items():
        fehlt = k - sum(1 for x in out[:n] if x["comp"] == comp)
        # nur echte Neuigkeiten: nicht umgesetzt, kein Meinungsstück, laut KI-Urteil neue Information
        cand += [x for x in out[n:] if x["comp"] == comp and not x.get("covered") and x["type"] != "Meinung"
                 and (x.get("ki") or {}).get("neu", True) and not (x.get("ki") or {}).get("note", 3) >= 5][:max(0, fehlt)]
    if not cand: return
    cut = out[max(0, n - 1 - len(cand))]["score"]  # so hoch, dass alle hochgezogenen Themen in die oberen n passen
    for x in cand:
            gap = cut - x["score"] + 1
            if 0 < gap <= 20:
                x["parts"]["W"] = gap
                x["score"] += gap
                x["tier"] = "top" if x["score"] >= th["top"] else "wichtig" if x["score"] >= th["wichtig"] else "beobachten" if x["score"] >= th["beobachten"] else "rest"
    out.sort(key=lambda x: (-x["score"], not x["parts"].get("W")))  # bei Gleichstand vor die übrigen

def freshness(hours, ttype="Meldung"):
    return max(0.4, 0.5 ** (hours / HALF.get(ttype, 30)))

def source_balance(learner):
    """Quellen-Bilanz: mittlere Note je Quelle aus Noten, Streichungen (= 6), Umsetzungen (= 2) und automatisch
    erkannten Umsetzungen (= 2, halbes Gewicht). Gute Quellen bekommen bis +8 Punkte, schwache bis -12;
    sehr schwache (mindestens 5 Bewertungen, Schnitt ab 5,3) werden abgeschaltet."""
    st = {}
    def add(feat, g, w, rmv=False, done=False):
        src = next((f[4:] for f in feat if f.startswith("src:")), None)
        if not src: return
        s = st.setdefault(src, {"n": 0.0, "sum": 0.0, "gestrichen": 0, "umgesetzt": 0})
        s["n"] += w; s["sum"] += g * w; s["gestrichen"] += rmv; s["umgesetzt"] += done
    for e in learner.state.values():
        g = e["grade"] or (6 if e["removed"] else 2 if e["done"] else None)
        if g: add(e["feat"], g, 1.0, bool(e["removed"]), bool(e["done"]))
    try:
        for e in json.load(open(os.path.join(HERE, "data", "coverage.json"), encoding="utf-8")):
            if e["id"] not in learner.state: add(e.get("feat", []), 2, 0.5, done=True)
    except Exception:
        pass
    out = {}
    for src, s in st.items():
        avg = s["sum"] / s["n"]
        shrunk = (s["sum"] + 3.5 * 3) / (s["n"] + 3)  # wenige Bewertungen ziehen weniger stark (Vorwissen: 3 x Note 3,5)
        out[src] = {"n": round(s["n"], 1), "schnitt": round(avg, 1), "gestrichen": s["gestrichen"], "umgesetzt": s["umgesetzt"],
                    "punkte": 0 if s["n"] < 3 else max(-12, min(8, round((3.5 - shrunk) * 5))), "aus": s["n"] >= 5 and avg >= 5.3}
    return out

BBL_GAME = re.compile(r"deklass|besieg|schläg|schlag|bezwing|unterl[ie]|verlier|gewinn|sieg|niederlage|pleite|triumph|krimi|\bgegen\b|\bvs\.?\b|\d{2,3}\s*[:\-]\s*\d{2,3}|spielbericht|nachbericht|vorbericht", re.I)

def insights_recent():
    """Letzte Tagesanalysen der KI (rules.py) für den Knopf „KI-Erkenntnisse“ auf der Website."""
    try:
        return json.load(open(os.path.join(HERE, "data", "insights.json"), encoding="utf-8"))[-7:][::-1]
    except Exception:
        return []


PERF_BASE = {"Nationalteams": 45, "NBA": 40, "EuroLeague": 38, "BBL": 30, "BBL-Pokal": 30, "EuroCup": 30, "Champions League": 28,
             "NCAA": 30, "WNBA": 30, "G League": 28, "Ausland": 26}


def performance_items(items, lines):
    """Starke Leistungen deutscher Spieler (20+ Punkte, Double-Double, sehr hoher Game Score) als eigene Karte im Radar,
    sofern es dazu noch keine Meldung gibt. Typ „Leistung“, Link zum Boxscore."""
    prom = CFG["results"]["german_players"]
    def fold(t):
        return re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFKD", t or "")).lower()
    recent = " ".join(fold(x["title"] + " " + " ".join(x.get("german") or [])) for x in items if (x.get("newestH") or 99) <= 30)
    out, seen = [], set()
    for l in sorted(lines, key=lambda l: -(l.get("perf") or 0)):
        st = l.get("st") or {}
        try:
            start = datetime.fromisoformat(l["start"].replace("Z", "+00:00"))
        except Exception:
            continue
        h = (NOW - start).total_seconds() / 3600
        dd = sum(st.get(k, 0) >= 10 for k in ("pts", "reb", "ast", "stl", "blk"))
        if not (0 < h <= 30) or l["name"] in seen or not (l["pts"] >= 20 or dd >= 2 or (l.get("perf") or 0) >= 15):
            continue
        last = fold(l["name"].split()[-1].rstrip("."))
        if len(last) >= 4 and last in recent:  # dazu gibt es schon eine Meldung
            continue
        seen.add(l["name"])
        bits = ["%d Punkte" % l["pts"]] + ["%d %s" % (st[k], n) for k, n in (("reb", "Rebounds"), ("ast", "Assists"), ("blk", "Blocks"), ("stl", "Steals")) if st.get(k, 0) >= 5]
        title = "%s (%s): %s bei %s gegen %s" % (l["name"], l.get("team") or l["comp"], ", ".join(bits), "Sieg" if l.get("won") else "Niederlage", l.get("opp") or "?")
        p = next((v for k, v in prom.items() if fold(k) == fold(l["name"])), 0.45)
        score = int(min(90, PERF_BASE.get(l["comp"], 26) + min(30, l.get("perf") or 0) + 15 * p))
        th = CFG["thresholds"]
        src = "ESPN" if "espn." in (l.get("link") or "") else "Boxscore"
        out.append({"id": "perf-" + hashlib.sha1((l.get("key", "") + l["name"]).encode()).hexdigest()[:8], "title": title,
                    "link": l.get("link") or "", "source": src, "desc": "", "summary": "%s · %s, %s %s" % (l.get("text", ""), l.get("team", ""), "Sieg" if l.get("won") else "Niederlage", l.get("result", "")),
                    "time": start.isoformat(), "firstSeenH": round(h, 1), "newestH": round(h, 1), "comp": l["comp"], "type": "Leistung",
                    "german": [l["name"]], "stars": [], "feat": ["comp:" + l["comp"], "type:Leistung", "ger:" + l["name"]],
                    "parts": {k: 0 for k in ("G", "K", "T", "S", "Q", "C", "L", "B", "V", "X", "R")} | {"F": 1, "P": 1, "N": 1},
                    "learn": [], "sources": [{"name": src, "title": title, "link": l.get("link") or ""}], "score": score, "scoreRaw": score,
                    "tier": "top" if score >= th["top"] else "wichtig" if score >= th["wichtig"] else "beobachten" if score >= th["beobachten"] else "rest",
                    "perf": {"tags": l.get("tags") or [], "team": l.get("team"), "result": l.get("result"), "won": l.get("won")},
                    "covered": None, "rival": None, "trend": None, "breaking": None})
    return sorted(items + out[:6], key=lambda x: -x["score"])


def termine():
    """Feste Termine aus config.json (termine), die in den nächsten 21 Tagen anstehen; Hinweis ab „vorlauf“ Tagen davor."""
    from zoneinfo import ZoneInfo
    today = NOW.astimezone(ZoneInfo("Europe/Berlin")).date()
    out = []
    for t in CFG.get("termine", []):
        try:
            d = datetime.strptime(t["datum"], "%Y-%m-%d").date()
        except Exception:
            continue
        if 0 <= (d - today).days <= min(21, t.get("vorlauf", 10)):
            out.append({"datum": t["datum"], "text": t["text"], "tage": (d - today).days})
    return sorted(out, key=lambda t: t["datum"])


def main():
    global LEARN
    import feedback
    LEARN = feedback.Learner("news")
    try:
        import bruecke
        PLAN_BEGRIFFE = bruecke.plan_begriffe()
    except Exception as e:
        print("Brücke Themenplan → News fehlgeschlagen:", str(e)[:80])
        PLAN_BEGRIFFE = {}
    BAL = source_balance(LEARN)
    t0 = time.time()
    raw, ok, failed = load_sources()
    maxh = CFG["max_age_hours"]
    seen, items, own_items = set(), [], []
    raw.sort(key=lambda it: not it["basket"])  # bei doppelten Schlagzeilen gewinnt die Fassung aus einem reinen Basketball-Feed
    for it in raw:
        age = (NOW - it["time"]).total_seconds() / 3600
        if age > maxh or age < -2 or not it["title"]: continue
        if len(it["title"].split()) < 4: continue
        if it["title"].startswith(("🔁", "Reposted", "RT @")): continue  # reine Reposts ohne eigenen Inhalt
        if it.get("source") in IGNORE_SRC or any(d in (it.get("link") or "") for d in IGNORE_DOM): continue  # Aggregatoren, die nur abschreiben
        key = re.sub(r"[\W_]+", " ", norm(it["title"]).lower().translate(QUOTES)).strip()[:90]  # ’ und ' gelten als gleich
        if key in seen: continue
        seen.add(key)
        if it.get("own"):
            own_items.append({"title": it["title"], "time": it["time"], "url": it["link"], "caps": caps(it["title"]), "tok": tokens(it["title"]), "own": True}); continue
        it["age"] = max(age, 0)
        it["s"] = score_item(it)
        if not it["s"]["basket"]: continue
        it["tok"], it["caps"], it["teams"], it["dates"] = tokens(it["title"]), caps(it["title"]), teams(it["title"]), dates(it["title"])
        it["base"] = it["s"]["G"] + it["s"]["K"] + it["s"]["T"] + it["s"]["S"] + it["s"]["Q"]
        items.append(it)
    # Themen bündeln: gleiche Geschichte aus mehreren Quellen
    items.sort(key=lambda x: -x["base"])
    clusters = []
    for it in items:
        best = None
        for c in clusters:
            # mit der Leitmeldung und mit allen Wörtern des Themas vergleichen (keine Ketten über Nebenmeldungen)
            for x in (c["items"][0], c):
                a, b = it["tok"], x["tok"]
                j = len(a & b) / max(1, len(a | b))
                shared = len(it["caps"] & x["caps"])
                # Vor- und Nachname allein (2 gemeinsame Namen) reichen nicht, es braucht mehr Überschneidung
                cf = conflict(it, x)
                if cf == 2 or (cf and j < 0.6):
                    continue
                # neue Entwicklung derselben Geschichte (mehr als 18 Stunden später, nicht fast gleicher Titel) = eigenes Thema
                if abs(it["age"] - c["items"][0]["age"]) > 18 and j < 0.6:
                    continue
                if j >= 0.34 or (shared >= 3 and j >= 0.22) or (shared >= 2 and j >= 0.28):
                    best = c; break
            if best: break
        if best:
            best["items"].append(it); best["tok"] |= it["tok"]; best["caps"] |= it["caps"]; best["teams"] |= it["teams"]; best["dates"] |= it["dates"]
        else:
            clusters.append({"items": [it], "tok": set(it["tok"]), "caps": set(it["caps"]), "teams": set(it["teams"]), "dates": set(it["dates"])})
    try:  # Claude prüft die Wort-Bündel und löst fremde Meldungen heraus (z. B. zwei verschiedene Curry-Geschichten)
        import dedupe
        clusters, kstat = dedupe.split_clusters(clusters)
    except Exception as e:
        kstat = {"fehler": str(e)[:120]}
    clusters, kstat["gekappt"] = cap_sources(clusters)
    bbw = bbw_recent() + own_items
    out = []
    for c in clusters:
        lead = max(c["items"], key=lambda x: (x["q"], x["base"], -x["age"]))
        s = dict(lead["s"])
        for x in c["items"]:  # bester Wert je Baustein über alle Quellen
            for k in ("G", "K", "S"):
                s[k] = max(s[k], x["s"][k])
            s["ger"] = sorted(set(s["ger"]) | set(x["s"]["ger"]))
        nsrc = len(set(x["source"] for x in c["items"]))
        C = {1: 0, 2: 6, 3: 10}.get(nsrc, 15)
        newest = min(x["age"] for x in c["items"])
        F = freshness(newest, s["type"])
        B = BAL.get(lead["source"], {}).get("punkte", 0)  # Quellen-Bilanz
        # Trend: Greifen in den ersten 2 Stunden schon mindestens 3 Quellen die Geschichte auf, wird sie groß (Bonus, solange sie jung ist)
        first = min(x["time"] for x in c["items"])
        fast = len(set(x["source"] for x in c["items"] if (x["time"] - first).total_seconds() <= 7200))
        V = min(12, 4 * (fast - 1)) if fast >= 3 and (NOW - first).total_seconds() < 8 * 3600 else 0
        cid = hashlib.md5(norm(lead["title"]).lower().encode()).hexdigest()[:10]
        if all(BAL.get(x["source"], {}).get("aus") for x in c["items"]) and not LEARN.mark(cid): continue  # abgeschaltete Quelle
        feats = ["comp:" + s["comp"], "type:" + s["type"], "src:" + lead["source"]] + ["ger:" + g for g in s["ger"]] + ["star:" + x for x in s["stars"]]
        L, why = LEARN.adjust(feats, lead["title"])
        hw = LEARN.hinweise(feats, [x["title"] for x in c["items"]]) or None
        # Brücke Themenplan → News: Meldungen zu Spielern/Teams, über die wir gerade schreiben, rücken nach oben
        pk = (bruecke.woerter(lead["title"]) | {bruecke._key(g.split()[-1]) for g in s["ger"] + s["stars"]}) & set(PLAN_BEGRIFFE) if PLAN_BEGRIFFE else set()
        if pk:
            k = sorted(pk)[0]
            L += 6
            why = list(why) + [["Im Themenplan: „%s“" % PLAN_BEGRIFFE[k][:80], 6]]
        rivals = [x for x in c["items"] if RIVAL.search(x["source"])]
        rx_ex = next((x for x in rivals if EXCL.search(x["title"])), None)
        X = 10 if rx_ex else 0  # Exklusives der Konkurrenz: mit Quellenangabe nachdrehen
        W = LEARN.weights  # aus den Redaktionsnoten gelernte Gewichte der Bausteine (Start: alle 1)
        raw_score = max(0, W["G"] * s["G"] + W["K"] * s["K"] + W["T"] * s["T"] + W["S"] * s["S"] + W["Q"] * s["Q"] + W["C"] * C + L + B + V + X)
        covered = None
        for b in bbw:
            if abs((b["time"] - lead["time"]).total_seconds()) > 40 * 3600: continue
            if len(b["caps"] & c["caps"]) >= 2 or (len(b["caps"] & c["caps"]) >= 1 and len(b["tok"] & c["tok"]) >= 2):
                covered = {"title": b["title"], "url": b["url"], "time": b["time"].isoformat() if b.get("time") else None}; break
        P = 0.6 if covered else 1.0
        if lead["s"]["noise"]: P *= 0.45
        if s["type"] == "Meinung": P *= 0.7  # Meinung, Ranglisten, Trade-Ideen: Platz für echte Meldungen
        score = int(round(min(100, raw_score) * F * P))
        ttype = s["type"]
        if s["comp"] in ("BBL", "BBL-Pokal") and (s["type"] == "Spiel" or BBL_GAME.search(lead["title"])):
            # BBL-Spielberichte deckt BBW selbst ab – außer Berichte der Vereine: Die enthalten O-Töne von Trainern und Spielern
            if not any(CLUB_SRC.search(x["source"]) for x in c["items"]) or not CLUB_GAME.search(lead["title"]) or FOOTBALL.search(lead["title"]): continue
            ttype = "O-Töne (Verein)"
            covered = None  # unser Spielbericht enthält diese Stimmen meist nicht
            score = max(int(round(min(100, raw_score) * F)), CFG["thresholds"]["beobachten"] + 5)
        iid = hashlib.md5(norm(lead["title"]).lower().encode()).hexdigest()[:10]
        if score < CFG["thresholds"]["min"] and not LEARN.mark(iid): continue  # benotete Themen bleiben immer sichtbar
        th = CFG["thresholds"]
        tier = "top" if score >= th["top"] else "wichtig" if score >= th["wichtig"] else "beobachten" if score >= th["beobachten"] else "rest"
        srcs = sorted(c["items"], key=lambda x: x["age"])
        out.append({
            "id": iid, "feat": feats, "learn": why, "fb": LEARN.mark(iid),
            "score": score, "tier": tier, "title": lead["title"], "link": lead["link"], "source": lead["source"],
            "desc": lead["desc"] if lead["desc"] and not lead["desc"].startswith(lead["title"][:30]) else "",
            "time": lead["time"].isoformat(), "firstSeenH": round(max(x["age"] for x in c["items"]), 1), "newestH": round(newest, 1),
            "comp": s["comp"], "type": ttype, "german": s["ger"], "stars": s["stars"], "hinweis": hw,
            "parts": {"G": s["G"], "K": s["K"], "T": s["T"], "S": s["S"], "Q": s["Q"], "C": C, "L": L, "B": B, "V": V, "X": X, "F": round(F, 2), "P": P},
            "rival": ({"exklusiv": True, "source": rx_ex["source"], "title": rx_ex["title"], "link": rx_ex["link"]} if rx_ex else
                      {"exklusiv": False, "sources": sorted(set(x["source"] for x in rivals))[:4]} if rivals else None),
            "trend": fast if V else None,
            "covered": covered, "skill": SKILL.get(ttype, "/news"),
            "sources": [{"name": x["source"], "title": x["title"], "link": x["link"], "time": x["time"].isoformat()} for x in srcs[:8]],
        })
    out.sort(key=lambda x: -x["score"])
    def rescore(x, nsrc):  # mehr Quellen nach dem Zusammenführen -> höhere Bestätigung
        C = {1: 0, 2: 6, 3: 10}.get(nsrc, 15)
        if C > x["parts"]["C"]:
            x["score"] = int(min(100, x["score"] + round(LEARN.weights["C"] * (C - x["parts"]["C"]) * x["parts"]["F"] * x["parts"]["P"])))
            x["parts"]["C"] = C
            th = CFG["thresholds"]
            x["tier"] = "top" if x["score"] >= th["top"] else "wichtig" if x["score"] >= th["wichtig"] else "beobachten" if x["score"] >= th["beobachten"] else "rest"
    # Breaking News: Claude entscheidet (breaking.py); ohne Claude nur NBA-Trades per Wortmuster; „known“ = erste Meldung
    TRADE = re.compile(r"\btrad(e|es|ed|ing)\b.*\bto\b|\btraded\b|\bacquir(e|es|ed|ing)\b|\bswap\b|deal (sends|that sends)|agree(d|s)? to (a )?trade|getauscht|Trade perfekt", re.I)
    NOT_TRADE = re.compile(r"expected to be|\b(un)?likely\b|\bshows?\b|won't|will not|\bopen to\b|weitergeben|trade (idea|package|target|candidate|market|talks|rumou?rs?|proposal|machine|value|request|deadline)|mock|could|should|would|might|possible|potential|eye|interest|explor|ideas?\b|grade|winners|losers|\?|after (the |his |being )?trad|since (the |his |being )?trad|post-trade|following (the |his )?trade|debut|first game|reunion|return(s|ing)? to|revisit|look back|rumou?rs? about", re.I)
    # Die Note der Redaktion setzt den Score direkt in einen festen Bereich (z. B. Note 2 -> mindestens 60).
    BAND = {1: (80, 100), 2: (60, 79), 3: (50, 59), 4: (35, 49), 5: (20, 34), 6: (0, 19)}
    def apply_grade(x):
        g = (x.get("fb") or {}).get("grade")
        if g not in BAND: return
        lo, hi = BAND[g]
        x["parts"]["N"] = g
        x.setdefault("scoreRaw", x["score"])
        x["score"] = min(hi, max(lo, x["score"]))
        th = CFG["thresholds"]
        x["tier"] = "top" if x["score"] >= th["top"] else "wichtig" if x["score"] >= th["wichtig"] else "beobachten" if x["score"] >= th["beobachten"] else "rest"
    def mark_breaking(x):
        trade = x["comp"] == "NBA" and x["type"] != "Meinung" and any(TRADE.search(t) and not NOT_TRADE.search(t) for t in [x["title"]] + [s["title"] for s in x["sources"][:4]])
        known = min(s["time"] for s in x["sources"])
        fresh = (NOW - datetime.fromisoformat(known)).total_seconds() < 24 * 3600  # Breaking nur in den ersten 24 Stunden
        x["breaking"] = "Trade" if trade and fresh else None  # Rückfall ohne Claude; sonst entscheidet breaking.py
        x["_fresh"] = fresh
        if x["breaking"]:
            x["known"] = known
    def uncover(x):  # vermutete Umsetzung war falsch: Abzug und Markierung zurücknehmen
        x["covered"] = None
        if x["parts"]["P"] < 1:
            x["score"] = int(min(100, round(x["score"] / 0.6)))
            x["parts"]["P"] = round(x["parts"]["P"] / 0.6, 2)
            th = CFG["thresholds"]
            x["tier"] = "top" if x["score"] >= th["top"] else "wichtig" if x["score"] >= th["wichtig"] else "beobachten" if x["score"] >= th["beobachten"] else "rest"
    try:  # vermutete Umsetzungen von Claude bestätigen lassen (Wortvergleich allein verwechselt Themen zum selben Spieler)
        import dedupe
        cstat = dedupe.verify_coverage(out, uncover)
    except Exception as e:
        cstat = {"fehler": str(e)[:100]}
    def cover(x, b):  # von Claude erkannte Umsetzung: wie beim Wortvergleich Abzug und Markierung
        x["covered"] = {"title": b["title"], "url": b["url"], "time": b["time"].isoformat() if b.get("time") else None, "ki": True}
        if x["type"] != "O-Töne (Verein)":
            x["score"] = int(round(x["score"] * 0.6)); x["parts"]["P"] = round(x["parts"]["P"] * 0.6, 2)
            th = CFG["thresholds"]
            x["tier"] = "top" if x["score"] >= th["top"] else "wichtig" if x["score"] >= th["wichtig"] else "beobachten" if x["score"] >= th["beobachten"] else "rest"
    try:
        import dedupe
        cstat = {"wortvergleich": cstat, "ki": dedupe.match_coverage(out, bbw, cover)}
    except Exception as e:
        cstat = {"wortvergleich": cstat, "ki": {"fehler": str(e)[:100]}}
    try:  # neue Entwicklung zu einer Geschichte, die wir schon gebracht haben („weiterdrehen“)
        fstat = dedupe.match_followups(out, bbw, NOW)
    except Exception as e:
        fstat = {"fehler": str(e)[:100]}
    # Artikeltexte (nur intern) für die oberen 60 und alle benoteten Themen: Grundlage für Bündelprüfung, Breaking,
    # Beschreibung, präzisen Titel und Lernanalyse
    def text_targets(L):
        # obere 60, alle benoteten und bis zu 40 weitere mit deutschem Bezug (O-Töne, extras.py)
        return L[:60] + [x for x in L[60:] if x.get("fb")] + [x for x in L[60:200] if x.get("german") and not x.get("fb")][:40]
    try:
        import articles
        astat = articles.fetch(text_targets(out))
    except Exception as e:
        astat = {"fehler": str(e)[:100]}
    gestrichene = [x for x in out if (x.get("fb") or {}).get("removed")]  # von der Redaktion gestrichen
    out = [x for x in out if not (x.get("fb") or {}).get("removed")]
    for x in out:  # von der Redaktion selbst als umgesetzt markiert
        if (x.get("fb") or {}).get("done") and not x.get("covered"):
            x["covered"] = {"title": "Von der Redaktion als umgesetzt markiert", "url": None, "manual": True,
                            "time": datetime.fromtimestamp(x["fb"]["dt"], timezone.utc).isoformat() if x["fb"].get("dt") else None}
    geprueft = {x["id"] for x in out[:140]}  # so viele Themen prüft dedupe.merge auf Doppelungen
    try:  # Doppelungen, die die Wortähnlichkeit nicht erkennt, prüft Claude
        import dedupe
        try:
            dedupe.TEXTS = articles.texts_by_title()
        except Exception:
            pass
        out, dstat = dedupe.merge(out, rescore)
    except Exception as e:
        dstat = {"fehler": str(e)[:100]}
    for x in out:
        apply_grade(x)
        mark_breaking(x)
    try:  # Breaking = aktuell und dringlich (Trade, Vertrag, Entlassung, schwere Verletzung …), nicht der Score
        import breaking
        schon = [h["title"] for h in sorted(breaking.load_hist(), key=lambda h: h["time"], reverse=True)[:30]] + \
                [b["title"] for b in sorted([b for b in bbw if b.get("time")], key=lambda b: b["time"], reverse=True) if (NOW - b["time"]).total_seconds() < 3 * 86400][:50]
        res, bstat = breaking.classify([x for x in out if x["_fresh"]], schon)
        if res is not None:
            for x in out:
                x["breaking"] = res.get(x["id"]) if x["_fresh"] else None
                # Trade nur, wenn die Hauptschlagzeile den Tausch meldet (nicht „expected to be traded“, „trade shows …“);
                # schon umgesetzte Themen brauchen keine Eilmarkierung
                if x["breaking"] == "Trade" and NOT_TRADE.search(x["title"]) or x.get("covered"):
                    x["breaking"] = None
                if x["breaking"]:
                    x["known"] = min(s["time"] for s in x["sources"])
            bstat["als_update"] = breaking.nur_update(out, nachnamen, NOW)
    except Exception as e:
        bstat = {"fehler": str(e)[:100]}
    for x in out:
        x.pop("_fresh", None)
    out.sort(key=lambda x: -x["score"])
    remember_coverage(out, bbw)
    try:  # echtes Erscheinungsdatum prüfen (Google News meldet Altartikel teils als neu)
        import verify
        stale, vstat = verify.check(out, NOW)
        ids = {x["id"] for x in stale}
        out = [x for x in out if x["id"] not in ids]
    except Exception as e:
        vstat = {"fehler": str(e)[:100]}
    try:  # nach dem Auflösen der Google-Links fehlende Texte nachladen
        import articles
        a2 = articles.fetch(text_targets(out))
        astat = {"vorher": astat, "nachher": a2}
    except Exception as e:
        astat = {"fehler": str(e)[:100]}
    try:  # Texte, die ein früherer Lauf für Aufsteiger geladen hat (siehe unten), auch dem KI-Urteil geben
        articles.anhaengen(out)
    except Exception:
        pass
    drop, unsure, J = [], [], {}
    vor_urteil = {x["id"]: x["score"] for x in out}  # für runde.py
    try:  # KI-Urteil: News-Charakter (sonst raus), erwartete Note (Baustein R), Neuigkeitswert
        import judge
        th = CFG["thresholds"]
        J, jstat = judge.judge([x for x in out if not (x.get("fb") or {}).get("grade")], LEARN, [b["title"] for b in bbw])
        for rang, x in enumerate(out):
            u = J.get(x["id"])
            if not u or (x.get("fb") or {}).get("grade"): continue
            x["ki"] = {"note": u["note"], "neu": u["neu"], "grund": u["grund"]}
            if judge.raus(x, u):
                x["tier"] = "rest"
                drop.append(x); continue
            gap = judge.BAND_MID[u["note"]] - x["score"]
            if abs(gap) >= 20 and not x.get("fb"): unsure.append((abs(gap), x, rang))
            r = judge.points(x["score"], u)
            if r > 0 and x["id"] not in geprueft:  # nicht auf Doppelungen geprüft: nicht nach oben heben
                r = min(r, max(0, th["beobachten"] - 1 - x["score"]))
            x["parts"]["R"] = r
            x["score"] = max(0, min(100, x["score"] + r))
            x["tier"] = "top" if x["score"] >= th["top"] else "wichtig" if x["score"] >= th["wichtig"] else "beobachten" if x["score"] >= th["beobachten"] else "rest"
        ids = {x["id"] for x in drop}
        out = [x for x in out if x["id"] not in ids]
        out.sort(key=lambda x: -x["score"])
        jstat["aussortiert"] = [x["title"][:90] + (" · " + J[x["id"]]["art"] if J[x["id"]].get("art") else "") for x in drop]
        # „Bitte benoten“: Wo System und KI weit auseinanderliegen, bringt eine Note dem Algorithmus am meisten
        # (höchstens die Hälfte davon von weiter hinten, sonst fragt das Radar nur noch nach Randthemen)
        fragen = sorted([t for t in unsure if t[1]["score"] >= 30], key=lambda t: -t[0])
        hinten = [t for t in fragen if t[2] >= 80][:4]
        for t in [t for t in fragen if t[2] < 80][:8 - len(hinten)] + hinten:
            t[1]["ask"] = True
        jstat["bitte_benoten"] = sum(1 for x in out if x.get("ask"))
    except Exception as e:
        jstat = {"fehler": str(e)[:100]}
    wettbewerb_plaetze(out)
    try:  # Aufsteiger durch das KI-Urteil: Erscheinungsdatum und Artikeltext nachholen (beides wird gespeichert, kostet also nur einmal)
        stale, vstat["aufsteiger"] = verify.check(out[:80], NOW)
        ids = {x["id"] for x in stale}
        out = [x for x in out if x["id"] not in ids]
        astat["aufsteiger"] = articles.fetch(text_targets(out))
    except Exception as e:
        vstat["aufsteiger"] = {"fehler": str(e)[:100]}
    try:
        import summarize
        sstat = summarize.add_summaries(out[:180])
        try:  # deutsche KI-Titel der früheren Karten, die jetzt Updates sind
            sc = json.load(open(summarize.CACHE2, encoding="utf-8"))
            for x in out[:180]:
                for u in x.get("updates") or []:
                    if (sc.get(u["id"]) or {}).get("t"): u["aiTitle"] = sc[u["id"]]["t"]
        except Exception:
            pass
    except Exception as e:
        sstat = {"fehler": str(e)[:100]}
    try:  # Doppelungen in der fertigen Liste: Das KI-Urteil hat sie umsortiert, jetzt gibt es auch deutsche Titel
        import dedupe
        oben, dstat["endpruefung"] = dedupe.endpruefung(out[:180], merkmale, rescore, LEARN.mark, gestrichene)
        out = oben + out[180:]  # 20 mehr als gezeigt, damit nach dem Zusammenlegen nur geprüfte Karten mit deutschem Titel nachrücken
        out.sort(key=lambda x: (-x["score"], not x["parts"].get("W")))
    except Exception as e:
        dstat["endpruefung"] = {"fehler": str(e)[:100]}
    try:  # O-Töne deutscher Spieler und Social-Tipp (Instagram)
        import extras
        estat = extras.add(out[:160])
    except Exception as e:
        estat = {"fehler": str(e)[:100]}
    try:  # Google Trends Deutschland
        import trends
        TR, tstat = trends.load(fetch, NOW)
        tstat["treffer"] = trends.match(out[:160], TR)
    except Exception as e:
        tstat = {"fehler": str(e)[:100]}
    try:  # HoopsHype bündelt nur: Originalquelle (X-Post, ESPN …) per Google-News-Suche, ohne hoopshype.com abzurufen
        import origin
        ostat = origin.finde(out[:160], fetch, parse_items, tokens, caps, src_quality)
    except Exception as e:
        ostat = {"fehler": str(e)[:100]}
    for x in out:
        x.pop("articleDesc", None)
        x.pop("_text", None)  # Artikeltexte bleiben intern
    try:  # Quellen-Bilanz der letzten 7 Tage (Themen, davon wichtig/top, Noten, umgesetzt)
        import quellen
        QW = quellen.bilanz(quellen.record(out + drop, NOW), LEARN.state, set(CFG.get("quellen_neu", {}).get("namen", [])))
        QW["seit"] = CFG.get("quellen_neu", {}).get("seit")
    except Exception as e:
        QW = {"fehler": str(e)[:100]}
    res = {"generated": NOW.isoformat(), "quellenWoche": QW, "runtimeSec": round(time.time() - t0, 1), "articlesScanned": len(items),
           "sourcesOk": ok, "sourcesFailed": failed, "bbwChecked": len(bbw), "bbwApi": BBW_API, "feedbackTopic": CFG["feedback"]["topic"], "learning": {"graded": LEARN.n, "covered": LEARN.covered, "weights": LEARN.weights, "insights": insights_recent(), "readerHits": getattr(LEARN, "reader_hits", 0), "reader": (lambda d: [{"day": k, **v} for k, v in sorted(d.items())][-1:] if d else [])(__import__("reader").load().get("days", {})), "weekly": (__import__("weekly").load(os.path.join(HERE, "data", "weekly.json"), []))[-4:][::-1], "comments": sum(1 for e in __import__("feedback").latest().values() if e["comment"]), "rules": [{k: r[k] for k in ("if", "unless", "points", "reason")} for r in LEARN.rules]}, "dateCheck": vstat, "summaryStatus": sstat, "extrasStatus": estat, "trendsStatus": tstat, "dedupeStatus": dstat, "clusterCheck": kstat, "breakingCheck": bstat, "articleText": astat, "judgeStatus": jstat, "abroad": {"week": ABROAD.get("week"), "players": [{k: p[k] for k in ("name", "club", "liga")} for p in ABROAD.get("players", [])]}, "sourceBalance": BAL, "gaps": {k: GAPS.get(k) for k in ("day", "at", "stats", "missed", "hints", "added")}, "coverageCheck": cstat, "followupCheck": fstat, "originCheck": ostat, "items": out[:160]}
    try:
        import results
        res.update(results.run(CFG))
    except Exception as e:  # Ergebnisse dürfen den News-Lauf nie blockieren
        res.update({"results": [], "germanLines": [], "resultSources": {"fehler": str(e)[:120]}})
    try:  # tägliche Bewertungsrunde: zehn gemischte Meldungen zum Benoten (Lernmaterial für eine eigene Auswahl)
        import runde
        res["runde"] = runde.lauf(out[:160], drop, J, NOW, tokens, vor_urteil, gestrichene)
        # Offene Meldungen der Runde nicht zugleich in der Liste „aussortiert“ zeigen, sonst wird nicht mehr blind benotet
        offen = tuple(m["titel"][:90] for m in res["runde"]["offen"] if m["titel"])
        if offen and jstat.get("aussortiert"):
            jstat["aussortiert"] = [t for t in jstat["aussortiert"] if not t.startswith(offen)]
    except Exception as e:
        res["rundeStatus"] = {"fehler": str(e)[:100]}
    try:
        res["items"] = performance_items(res["items"], res.get("germanLines") or [])
    except Exception as e:
        res["perfStatus"] = {"fehler": str(e)[:100]}
    res["termine"] = termine()
    try:  # Spiel-Links auf die offiziellen Wettbewerbsseiten (nba.com, euroleaguebasketball.net) statt ESPN
        import offiziell
        offiziell.verlinke(res.get("results"), res.get("upcoming"), res.get("reserve"), res.get("germanLines"), res.get("topLines"))
    except Exception as e:
        print("Offizielle Spiel-Links fehlgeschlagen:", str(e)[:80])
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "feed.json")
    json.dump(res, open(path, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("%d Artikel geprüft, %d Themen bewertet, %d Spiele, %d Quellen ok, %d fehlgeschlagen, %.0fs -> %s" % (len(items), len(out), len(res["results"]), len(ok), len(failed), time.time() - t0, path))

if __name__ == "__main__":
    main()
