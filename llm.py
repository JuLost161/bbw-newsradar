"""Zugang zu Claude für Zusammenfassungen und Kommentar-Regeln.

Zwei Wege, je nachdem, welches Secret im GitHub-Repo hinterlegt ist:
- CLAUDE_CODE_OAUTH_TOKEN: läuft über das Claude-Abo (Pro/Max) mit der Claude-Code-Kommandozeile.
  Token einmalig im eigenen Terminal mit `claude setup-token` erzeugen.
- ANTHROPIC_API_KEY: läuft über die Claude API (Abrechnung nach Verbrauch).
Ohne beides gibt available() False zurück und die KI-Teile werden übersprungen.
"""
import json, os, re, shutil, subprocess

MODEL = "claude-opus-5-5"          # seltene Analysen (Lücken, Wochenbericht, Regeln, Briefing, Themenplan …)
MODEL_FAST = "claude-sonnet-5-5"   # Aufgaben in jedem Lauf (alle ~20 Min.): Doppelungen, Breaking, KI-Note, Umsetzungen
MODEL_LIGHT = "claude-haiku-5-5"   # einfache Textarbeit in jedem Lauf: Beschreibungen


def available():
    return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") and shutil.which("claude")) or bool(os.environ.get("ANTHROPIC_API_KEY"))


def via():
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") and shutil.which("claude"):
        return "Abo"
    return "API" if os.environ.get("ANTHROPIC_API_KEY") else None


def ask_json(system, user, schema, model=None):
    """Stellt eine Aufgabe und gibt die JSON-Antwort als dict zurück. model: MODEL (Standard), MODEL_FAST oder MODEL_LIGHT."""
    model = model or MODEL
    if via() == "Abo":
        prompt = (system + "\n\nAntworte ausschließlich mit einem JSON-Objekt nach diesem Schema, ohne Text davor oder danach:\n"
                  + json.dumps(schema, ensure_ascii=False) + "\n\nEingabe:\n" + user)
        # ohne Werkzeuge: sonst versucht v. a. Haiku manchmal eine Websuche und bricht nach einem Zug ab (stop_reason tool_use)
        p = subprocess.run(["claude", "-p", "--output-format", "json", "--max-turns", "1", "--tools", "", "--model", model],
                           input=prompt, capture_output=True, text=True, timeout=600)
        if p.returncode != 0:
            raise RuntimeError("claude-CLI: " + (p.stderr or p.stdout)[:200])
        text = json.loads(p.stdout).get("result", "")
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise RuntimeError("keine JSON-Antwort")
        return json.loads(m.group(0))
    import anthropic
    client = anthropic.Anthropic()
    response = client.messages.create(
        model=model,
        max_tokens=16000,
        system=system,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": user}],
    )
    if response.stop_reason != "end_turn":
        raise RuntimeError("Abbruch: %s" % response.stop_reason)
    return json.loads(next(b.text for b in response.content if b.type == "text"))
