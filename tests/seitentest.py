"""Seitentest vor dem Veröffentlichen: lädt site/index.html mit den aktuellen Daten in einem Browser ohne Fenster,
klickt alle Reiter (und im Themenplan Tag/Woche/Monat) durch und bricht ab, sobald die Seite einen JavaScript-Fehler wirft
oder ein Reiter leer bleibt. Nichts verlässt den Test: Anfragen an fremde Server (ntfy, ESPN, Bilder) werden abgefangen.

Aufruf: python tests/seitentest.py [site-Ordner]   (braucht: pip install playwright; nutzt das installierte Chrome)
"""
import functools, http.server, os, sys, threading
from playwright.sync_api import sync_playwright

SITE = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "site"))


def server():
    class Leise(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    h = functools.partial(Leise, directory=SITE)
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def main():
    s = server()
    url = "http://127.0.0.1:%d/" % s.server_address[1]
    fehler = []
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome")
        except Exception:
            b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1400, "height": 900})
        # alles außerhalb des Test-Servers abfangen: ntfy-Abfragen leer beantworten, Rest (Bilder, ESPN …) abbrechen
        pg.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url) else
                 r.fulfill(status=200, body="") if "ntfy.sh" in r.request.url else r.abort())
        pg.on("pageerror", lambda e: fehler.append("JS-Fehler: %s" % e))
        pg.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and "net::ERR" not in m.text
              and fehler.append("Konsole: " + m.text[:200]))
        pg.goto(url, wait_until="load")
        pg.wait_for_function("!document.getElementById('status').innerText.includes('Lade Daten')", timeout=15000)
        pg.evaluate("document.querySelectorAll('dialog[open]').forEach(d=>d.close())")

        def reiter(v, pruef):
            pg.evaluate("document.querySelector('.dtabs button[data-v=%s]')?.click()" % v)
            pg.wait_for_timeout(700)
            if not pg.evaluate(pruef):
                fehler.append("Reiter „%s“ bleibt leer" % v)

        reiter("start", "document.querySelector('#sec-start')?.innerText.trim().length>50")
        reiter("news", "document.querySelectorAll('#list > *').length>0")
        reiter("res", "document.querySelector('#sec-res, #sec-games')?.innerText.trim().length>20")
        reiter("plan", "document.querySelector('#sec-plan')?.innerText.trim().length>50")
        for m in ("tag", "woche", "monat"):
            pg.evaluate("document.querySelector('[data-plmode=%s]')?.click()" % m)
            pg.wait_for_timeout(500)
            if not pg.evaluate("document.querySelector('#sec-plan')?.innerText.trim().length>50"):
                fehler.append("Themenplan-Ansicht „%s“ bleibt leer" % m)
        # schmaler Bildschirm (Handy)
        pg.set_viewport_size({"width": 390, "height": 800})
        pg.wait_for_timeout(400)
        reiter("start", "document.querySelector('#sec-start')?.innerText.trim().length>50")
        b.close()
    s.shutdown()
    if fehler:
        print("Seitentest fehlgeschlagen:")
        for f in dict.fromkeys(fehler):
            print(" -", f)
        sys.exit(1)
    print("Seitentest ok")


if __name__ == "__main__":
    main()
