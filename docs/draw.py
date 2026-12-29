"""Draws the README's pictures, light and dark, into docs/img. Run it after changing one: python docs/draw.py"""

import csv
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent / "img"
THEMES = {
    "light": dict(panel="#f6f8fa", card="#ffffff", line="#d1d9e0", ink="#1f2328", soft="#59636e", arrow="#59636e",
                  code="#0f7b6c", codebg="#e3f5f1", model="#8250df", modelbg="#f3ecff", ring="#0969da"),
    "dark": dict(panel="#151b23", card="#212830", line="#3d444d", ink="#f0f6fc", soft="#9198a1", arrow="#9198a1",
                 code="#4fd1b8", codebg="#12332e", model="#b392f0", modelbg="#2b2140", ring="#4493f8"),
}


class Picture:
    def __init__(self, width, height, colours, title):
        self.c, self.size, self.title, self.parts = colours, (width, height), title, []

    def box(self, x, y, w, h, fill="card", edge="line", r=10):
        self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{self.c[fill]}" stroke="{self.c[edge]}" stroke-width="1.5"/>')

    def text(self, x, y, words, size=13, colour="ink", bold=False, anchor="middle"):
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{self.c[colour]}" text-anchor="{anchor}"'
                          f'{" font-weight=\"600\"" if bold else ""}>{escape(words)}</text>')

    def card(self, x, y, w, h, title, lines=(), fill="card", edge="line", ink="ink"):
        self.box(x, y, w, h, fill, edge)
        top = y + (h - 18 - 18 * len(lines)) / 2 + 14
        self.text(x + w / 2, top, title, 15, ink, True)
        for i, line in enumerate(lines):
            self.text(x + w / 2, top + 21 + 18 * i, line, 12.5, "soft")

    def arrow(self, *points, colour="arrow", both=False):
        path = "M" + " L".join(f"{x} {y}" for x, y in points)
        self.parts.append(f'<path d="{path}" fill="none" stroke="{self.c[colour]}" stroke-width="1.8" stroke-linejoin="round" '
                          f'marker-end="url(#{colour})"{f" marker-start=\"url(#{colour})\"" if both else ""}/>')

    def save(self, name):
        w, h = self.size
        heads = "".join(f'<marker id="{k}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
                        f'<path d="M0 0 L10 5 L0 10 z" fill="{self.c[k]}"/></marker>' for k in ("arrow", "code", "model"))
        (OUT / name).write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
            f'font-family="-apple-system, \'Segoe UI\', Helvetica, Arial, sans-serif"><title>{escape(self.title)}</title><defs>{heads}</defs>\n'
            + "\n".join(self.parts) + "\n</svg>\n", encoding="utf-8")


def overview(c):
    p = Picture(960, 372, c, "How the parts fit together")
    # the Dot
    p.box(10, 62, 150, 268, "panel")
    p.text(85, 90, "Echo Dot", 15, bold=True)
    p.parts.append(f'<circle cx="85" cy="150" r="36" fill="{c["card"]}" stroke="{c["line"]}" stroke-width="1.5"/>'
                   f'<circle cx="85" cy="150" r="29" fill="none" stroke="{c["ring"]}" stroke-width="5"/>')
    for i, line in enumerate(("Wake word", "Microphones", "Speaker")):
        p.text(85, 217 + 19 * i, line, 13)
    p.text(85, 292, "or a web page", 12, "soft")
    p.text(85, 308, "on the PC", 12, "soft")
    # the PC
    p.box(200, 10, 560, 352, "panel", r=14)
    p.text(218, 36, "Your PC", 13, "soft", True, "start")
    p.card(220, 62, 150, 118, "Listen", ("Is someone talking?", "Have they finished?", "Speech to text"))
    p.card(420, 62, 140, 118, "Rules", ("Plain code.", "Certain what", "you meant?"), "codebg", "code", "code")
    p.card(420, 232, 140, 98, "Strands agent", ("Muse Glimmer 1.5", "in llama.cpp"), "modelbg", "model", "model")
    p.card(220, 232, 150, 98, "Speak", ("Text to speech,", "sentence by sentence"))
    p.card(652, 62, 92, 268, "Tools", ("Switch,", "look up,", "remember"))
    p.arrow((160, 121), (218, 121))
    p.arrow((370, 121), (418, 121))
    p.arrow((560, 121), (650, 121), colour="code")
    p.text(604, 112, "yes", 13, "code", True)
    p.arrow((510, 180), (510, 230), colour="model")
    p.text(526, 210, "no", 13, "model", True)
    p.arrow((450, 180), (450, 206), (295, 206), (295, 230), colour="code")
    p.arrow((420, 281), (372, 281), colour="model")
    p.arrow((560, 281), (650, 281), colour="model", both=True)
    p.box(578, 267, 54, 28, "card", "model", 14)
    p.text(605, 286, "Guard", 12, "model", True)
    p.arrow((220, 281), (162, 281))
    # outside
    p.card(806, 62, 144, 118, "At home", ("Lights and plugs", "Ceiling fans", "Timers"), "panel")
    p.card(806, 212, 144, 118, "Internet", ("Weather, web search", "Local businesses", "Gmail, Calendar"), "panel")
    p.arrow((744, 121), (804, 121), both=True)
    p.arrow((744, 271), (804, 271), both=True)
    return p


def steps(c):
    p = Picture(960, 196, c, "One request, step by step")
    items = [("1  Wake word", "on the Dot", "", "card", "line", "ink"), ("2  VAD", "someone is", "talking", "card", "line", "ink"),
             ("3  End of turn", "they have", "finished", "card", "line", "ink"), ("4  ASR", "speech", "to text", "card", "line", "ink"),
             ("5  Rules", "plain code", "", "codebg", "code", "code"), ("6  Agent", "when the rules", "aren't sure", "modelbg", "model", "model"),
             ("7  Tools", "do the work", "", "card", "line", "ink"), ("8  TTS", "text", "to speech", "card", "line", "ink")]
    for i, (title, a, b, fill, edge, ink) in enumerate(items):
        x = 10 + i * 119.5
        p.card(x, 40, 103, 92, title, [t for t in (a, b) if t], fill, edge, ink)
        if i:
            p.arrow((x - 16.5, 86), (x - 1, 86), colour="model" if i in (5, 6) else "arrow")
    p.arrow((539.5, 40), (539.5, 20), (778.5, 20), (778.5, 38), colour="code")
    p.box(601, 7, 116, 26, "codebg", "code", 13)
    p.text(659, 25, "rules are sure", 12.5, "code", True)
    p.arrow((659, 132), (659, 150), (880, 150), (880, 134), colour="model")
    p.box(710, 137, 124, 26, "modelbg", "model", 13)
    p.text(772, 155, "no tool needed", 12.5, "model", True)
    p.arrow((916, 132), (916, 178), (181, 178), (181, 134))
    p.box(265, 165, 350, 26, "card", r=13)
    p.text(440, 183, "9  Follow-up: the Dot listens for 5 more seconds", 12.5, "soft")
    return p


def decide(c):
    p = Picture(960, 330, c, "How the rules decide")
    p.card(170, 10, 780, 58, "Do it with code", ("and add it to the conversation, so the model knows about it later",), "codebg", "code", "code")
    p.card(170, 262, 780, 58, "Ask the model", ("nothing has been switched yet",), "modelbg", "model", "model")
    p.card(10, 116, 120, 98, "Your words", ("as text",), "panel")
    p.card(170, 116, 220, 98, "About the last change?", ("\u201cno, the bedroom\u201d", "\u201cundo that\u201d"))
    p.card(450, 116, 220, 98, "Does every word fit?", ("a rule for each command,", "a known name for each device"))
    p.card(730, 116, 220, 98, "Only one way to read it?", ("if there are two,", "it isn\u2019t certain"))
    p.arrow((130, 165), (168, 165))
    p.arrow((390, 165), (448, 165))
    p.text(418, 156, "no", 13, "soft", True)
    p.arrow((670, 165), (728, 165))
    p.text(698, 156, "yes", 13, "soft", True)
    for x in (280, 840):
        p.arrow((x, 116), (x, 70), colour="code")
        p.text(x + 20, 98, "yes", 13, "code", True)
    for x in (560, 840):
        p.arrow((x, 214), (x, 260), colour="model")
        p.text(x + 18, 242, "no", 13, "model", True)
    return p


def power(c):
    """The graphics card's power during a real conversation, from power.csv: seconds, watts, about ten times a second."""
    with open(OUT.parent / "power.csv", encoding="utf-8") as f:
        rows = [(float(r["seconds"]), float(r["watts"])) for r in csv.DictReader(f)]
    p = Picture(960, 330, c, "Power used by the graphics card during a conversation")
    left, right, top, bottom, end = 52, 944, 62, 282, rows[-1][0]
    X = lambda s: round(left + s / end * (right - left), 1)
    Y = lambda w: round(bottom - w / 350 * (bottom - top), 1)
    average = sum(w * (after - s) for (s, w), (after, _) in zip(rows, rows[1:])) / (end - rows[0][0])
    p.text(10, 22, "Graphics card power during a conversation of 16 questions", 15, bold=True, anchor="start")
    p.text(10, 42, "Watts", 12.5, "soft", anchor="start")
    for w in (0, 100, 200, 300):
        p.parts.append(f'<path d="M{left} {Y(w)} H{right}" stroke="{c["line"]}" stroke-width="1"/>')
        p.text(left - 8, Y(w) + 4, str(w), 12.5, "soft", anchor="end")
    for minute in range(int(end // 60) + 1):
        p.text(X(minute * 60), bottom + 20, f"{minute} min" if minute else "0", 12.5, "soft")
    line = " L".join(f"{X(s)} {Y(w)}" for s, w in rows)
    p.parts.append(f'<path d="M{X(rows[0][0])} {bottom} L{line} L{X(end)} {bottom} Z" fill="{c["model"]}" fill-opacity="0.15"/>')
    p.parts.append(f'<path d="M{line}" fill="none" stroke="{c["model"]}" stroke-width="1.5" stroke-linejoin="round"/>')
    p.parts.append(f'<path d="M{left} {Y(average)} H{right}" stroke="{c["ink"]}" stroke-width="1.5" stroke-dasharray="5 4"/>')
    p.text(X(118), Y(average) - 8, f"Average {average:.0f} W", 12.5, bold=True)
    at, most = max(rows, key=lambda r: r[1])
    p.text(X(at), Y(most) - 8, f"Highest {most:.0f} W", 12.5, bold=True)
    p.text(X(53), Y(300) - 8, "Web search: two bursts", 12.5, bold=True)
    p.text(left, 322, "Each spike is the model working on an answer, for about a second. In between, the card settles back to about 13 W.",
           12.5, "soft", anchor="start")
    return p


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for theme, colours in THEMES.items():
        for draw in (overview, steps, decide, power):
            draw(colours).save(f"{draw.__name__}-{theme}.svg")
