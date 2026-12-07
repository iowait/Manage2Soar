"""Original medallion artwork for the 15 SSA/FAI badges in the Manage2Soar
badge seed (loaddata/badges-demo/members.Badge.json).

Every design here is drawn from scratch: coloured medallions with a simple
top-view glider, a letter or level name, and plain icons for the FAI legs.
None of it copies SSA or FAI artwork.

Writes 400x400 transparent PNGs named as the seed expects for the 7 main
badges, plus one per leg, and a contact sheet.
"""

import pathlib
import subprocess

OUT = pathlib.Path(__file__).parent / "badge_images"
OUT.mkdir(exist_ok=True)
FONT = "DejaVu Sans, Liberation Sans, sans-serif"

METALS = {
    # ring gradient stops (light, mid, dark), inner disc (centre, edge),
    # accent drawn on the disc
    "abc": (("#e6f3ff", "#3d9bff", "#0a4fc4"), ("#4fb0ff", "#0b5ed7"), "#ffffff"),
    "bronze": (("#ffe0bf", "#f08a35", "#a8480c"), ("#ff9d4d", "#c4560e"), "#ffffff"),
    "silver": (("#ffffff", "#e8eef6", "#9aa7ba"), ("#c3d6f0", "#5d82b8"), "#ffffff"),
    "gold": (("#fff7c7", "#ffcc1f", "#c98600"), ("#ffd84a", "#f09a00"), "#5a3500"),
    "diamond": (("#ffffff", "#7fe6ff", "#0f9fd6"), ("#33d1ff", "#0874c4"), "#ffffff"),
}

GLIDER = (
    # top-view sailplane: long tapered wing, slim fuselage, T-tail
    '<g fill="{c}">'
    '<path d="M60,172 L188,160 L212,160 L340,172 L340,178 L212,170 L188,170 L60,178 Z"/>'
    '<path d="M195,128 Q200,114 205,128 L203.5,232 L196.5,232 Z"/>'
    '<path d="M170,226 L230,226 L230,233 L170,233 Z"/>'
    "</g>"
)


def defs(key):
    light, mid, dark = METALS[key][0]
    return f"""<defs>
  <linearGradient id="ring" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="{light}"/><stop offset="0.45" stop-color="{mid}"/>
    <stop offset="1" stop-color="{dark}"/></linearGradient>
  <radialGradient id="disc" cx="0.4" cy="0.32" r="0.8">
    <stop offset="0" stop-color="{METALS[key][1][0]}"/>
    <stop offset="1" stop-color="{METALS[key][1][1]}"/></radialGradient>
  <filter id="lift" x="-10%" y="-10%" width="120%" height="120%">
    <feDropShadow dx="0" dy="2" stdDeviation="2" flood-color="#000" flood-opacity="0.3"/>
  </filter>
</defs>"""


def frame(key, inner_r=158):
    return (
        '<circle cx="200" cy="200" r="192" fill="url(#ring)"/>'
        f'<circle cx="200" cy="200" r="{inner_r + 8}" fill="none" '
        'stroke="#ffffff" stroke-opacity="0.6" stroke-width="3"/>'
        f'<circle cx="200" cy="200" r="{inner_r}" fill="url(#disc)"/>'
        # soft gloss across the top of the disc
        '<ellipse cx="200" cy="118" rx="128" ry="66" fill="#ffffff" fill-opacity="0.16"/>'
    )


def text(x, y, s, size, fill, weight="bold", spacing=0):
    return (
        f'<text x="{x}" y="{y}" text-anchor="middle" font-family="{FONT}" '
        f'font-size="{size}" font-weight="{weight}" letter-spacing="{spacing}" '
        f'fill="{fill}">{s}</text>'
    )


def glider(color, scale=1.0, dx=0, dy=0):
    # scale about the glider's centre (200, 175)
    tx = 200 - 200 * scale + dx
    ty = 175 - 175 * scale + dy
    return f'<g transform="translate({tx},{ty}) scale({scale})">{GLIDER.format(c=color)}</g>'


def svg(body, key):
    # the first three elements of body are the frame; lift the artwork on top
    # of it with a soft shadow so it stands out against the bright disc
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" '
        f'viewBox="0 0 400 400">{defs(key)}{body}</svg>'
    )


def lifted(frame_svg, art):
    return frame_svg + f'<g filter="url(#lift)">{art}</g>'


def letter_badge(letter):
    accent = METALS["abc"][2]
    body = lifted(
        frame("abc"),
        glider(accent, 0.45, dy=-95)
        + text(200, 262, letter, 170, accent)
        + text(200, 318, "BADGE", 26, "#dff0ff", spacing=6),
    )
    return svg(body, "abc")


def level_badge(key, word):
    accent = METALS[key][2]
    stars = {"bronze": 1, "silver": 2, "gold": 3}[key]
    star_row = "".join(
        f'<path transform="translate({200 + (i - (stars - 1) / 2) * 34},92) scale(0.9)" '
        f'd="M0,-12 L3.5,-4 L12,-4 L5,1.5 L7.5,10 L0,5 L-7.5,10 L-5,1.5 L-12,-4 L-3.5,-4 Z" '
        f'fill="{accent}"/>'
        for i in range(stars)
    )
    body = lifted(
        frame(key),
        star_row
        + glider(accent, 0.85, dy=10)
        + text(200, 300, word, 40, accent, spacing=4),
    )
    return svg(body, key)


def diamond_badge():
    accent = METALS["diamond"][2]
    gem = (
        '<g transform="translate(200,150)" stroke="#06456f" stroke-width="2.5" '
        'stroke-linejoin="round">'
        '<path d="M-62,-22 L-36,-52 L36,-52 L62,-22 L0,58 Z" fill="#e9fbff"/>'
        '<path d="M-62,-22 L62,-22" fill="none"/>'
        '<path d="M-36,-52 L-20,-22 L0,58 L20,-22 L36,-52" fill="none"/>'
        '<path d="M-20,-22 L0,-52 L20,-22" fill="none"/>'
        '<path d="M-62,-22 L-20,-22 L-36,-52 Z" fill="#e8fbff"/>'
        '<path d="M20,-22 L62,-22 L0,58 Z" fill="#a8ecff"/>'
        "</g>"
    )
    body = lifted(
        frame("diamond"),
        gem
        + glider(accent, 0.5, dy=75)
        + text(200, 320, "DIAMOND", 36, accent, spacing=4),
    )
    return svg(body, "diamond")


# ---- leg icons (drawn in the accent colour, centred near y=150) ----
def icon_distance(c):
    return (
        f'<g stroke="{c}" stroke-width="8" stroke-linecap="round" fill="none">'
        '<path d="M110,165 C150,120 250,120 290,150" stroke-dasharray="2 16"/>'
        "</g>"
        f'<circle cx="110" cy="165" r="12" fill="{c}"/>'
        f'<path d="M290,150 L268,128 L304,136 L282,170 Z" fill="{c}"/>'
    )


def icon_altitude(c):
    return (
        f'<path d="M120,200 L170,140 L195,168 L230,120 L280,200 Z" fill="{c}" fill-opacity="0.35"/>'
        f'<path d="M200,190 L200,95" stroke="{c}" stroke-width="12" stroke-linecap="round"/>'
        f'<path d="M172,118 L200,82 L228,118 Z" fill="{c}"/>'
    )


def icon_duration(c):
    return (
        f'<circle cx="200" cy="145" r="58" fill="none" stroke="{c}" stroke-width="10"/>'
        f'<path d="M200,145 L200,108 M200,145 L228,160" stroke="{c}" '
        'stroke-width="10" stroke-linecap="round"/>'
        f'<circle cx="200" cy="145" r="7" fill="{c}"/>'
    )


def icon_goal(c):
    return (
        f'<circle cx="200" cy="150" r="58" fill="none" stroke="{c}" stroke-width="8"/>'
        f'<circle cx="200" cy="150" r="34" fill="none" stroke="{c}" stroke-width="8"/>'
        f'<circle cx="200" cy="150" r="11" fill="{c}"/>'
        f'<path d="M244,74 L244,150" stroke="{c}" stroke-width="6" stroke-linecap="round"/>'
        f'<path d="M244,74 L284,88 L244,102 Z" fill="{c}"/>'
    )


ICONS = {
    "distance": icon_distance,
    "altitude": icon_altitude,
    "duration": icon_duration,
    "goal": icon_goal,
}


def leg_badge(key, kind, value, label):
    accent = METALS[key][2]
    body = lifted(
        frame(key, inner_r=162),
        ICONS[kind](accent)
        + text(200, 262, value, 46, accent)
        + text(
            200,
            310,
            label,
            24 if len(label) <= 15 else 19,
            accent,
            weight="normal",
            spacing=3 if len(label) <= 15 else 1,
        ),
    )
    return svg(body, key)


# seed name -> (file name, svg)
BADGES = [
    ("A Badge", "A-Soaring-Badge-Achievement.png", letter_badge("A")),
    ("B Badge", "B-Soaring-Badge-Achievement.png", letter_badge("B")),
    ("C Badge", "C-Soaring-Badge-Achievement-200x200.png", letter_badge("C")),
    ("Bronze Badge", "Bronze-Badge.png", level_badge("bronze", "BRONZE")),
    ("FAI Silver Badge", "FAI-Silver-Badge.png", level_badge("silver", "SILVER")),
    ("FAI Gold Badge", "FAI-Gold-Badge.png", level_badge("gold", "GOLD")),
    ("FAI Diamond Badge", "FAI-Diamond-Badge--200x199.png", diamond_badge()),
    (
        "Silver Distance",
        "Silver-Distance.png",
        leg_badge("silver", "distance", "50 km", "SILVER DISTANCE"),
    ),
    (
        "Silver Altitude",
        "Silver-Altitude.png",
        leg_badge("silver", "altitude", "1,000 m", "SILVER ALTITUDE"),
    ),
    (
        "Silver Duration",
        "Silver-Duration.png",
        leg_badge("silver", "duration", "5 hours", "SILVER DURATION"),
    ),
    (
        "Gold Altitude",
        "Gold-Altitude.png",
        leg_badge("gold", "altitude", "3,000 m", "GOLD ALTITUDE"),
    ),
    (
        "Gold Distance",
        "Gold-Distance.png",
        leg_badge("gold", "distance", "300 km", "GOLD DISTANCE"),
    ),
    (
        "Diamond Altitude",
        "Diamond-Altitude.png",
        leg_badge("diamond", "altitude", "5,000 m", "DIAMOND ALTITUDE"),
    ),
    (
        "Diamond Distance",
        "Diamond-Distance.png",
        leg_badge("diamond", "distance", "500 km", "DIAMOND DISTANCE"),
    ),
    (
        "Diamond Goal",
        "Diamond-Goal.png",
        leg_badge("diamond", "goal", "300 km", "DIAMOND GOAL"),
    ),
]

if __name__ == "__main__":
    for name, filename, content in BADGES:
        src = OUT / filename.replace(".png", ".svg")
        src.write_text(content)
        subprocess.run(
            [
                "rsvg-convert",
                "-w",
                "400",
                "-h",
                "400",
                "-o",
                str(OUT / filename),
                str(src),
            ],
            check=True,
        )
        src.unlink()
        print(f"{name:20} -> badge_images/{filename}")
