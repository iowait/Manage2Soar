"""Draws the badge images shipped with the badge catalog seed
(loaddata/badges-demo/members.Badge.json): one 400x400 transparent PNG per
badge and FAI leg, written to badge_images/ next to this script.

Style: matte, solid bold colour discs with a thin inner ring, flat white
artwork, a realistic sailplane silhouette, rank marks (chevrons, or a gem
for Diamond) and clean sans-serif type (DM Sans).

Original artwork; it does not copy SSA or FAI designs.

Run: python make_badge_images.py   (needs rsvg-convert)
"""

import pathlib
import subprocess

OUT = pathlib.Path(__file__).parent / "badge_images"
OUT.mkdir(exist_ok=True)


# ---- plan-view sailplane silhouette (realistic proportions), nose up ----
def _mirror(path_pts):
    return [(400 - x, y) for x, y in path_pts]


def _poly(pts):
    return "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + " Z"


# right wing, root to tip and back: double taper (kink at ~60% span), small
# rounded tip with a hint of winglet
RIGHT_WING = [
    (204, 146.5),
    (292, 149.4),
    (347, 152.0),
    (352.5, 151.2),
    (356.5, 152.6),
    (355.8, 154.6),
    (351, 156.6),
    (292, 160.8),
    (204, 165.8),
]
# right half of the T-tail stabiliser
RIGHT_TAIL = [
    (201, 223.5),
    (227, 226.4),
    (232, 227.6),
    (232, 230.2),
    (227, 231.0),
    (201, 232.6),
]

FUSELAGE = (
    "M200,104 C203.6,104.6 206.2,110 206.9,119 C207.7,130 207.2,143 205.4,157 "
    "C204.2,168 202.8,190 202.1,236 Q200,238.5 197.9,236 C197.2,190 195.8,168 194.6,157 "
    "C192.8,143 192.3,130 193.1,119 C193.8,110 196.4,104.6 200,104 Z"
)

SHAPES = [
    _poly(RIGHT_WING),
    _poly(list(reversed(_mirror(RIGHT_WING)))),
    _poly(RIGHT_TAIL),
    _poly(list(reversed(_mirror(RIGHT_TAIL)))),
    FUSELAGE,
]

GLIDER = (
    '<g fill="{c}">' + "".join(f'<path d="{d}"/>' for d in SHAPES) + "</g>"
    # canopy, a lighter teardrop on the nose pod
    '<path d="M200,110 C202.6,111 203.6,117 203.6,124 C203.6,131 202.2,136 200,137 '
    'C197.8,136 196.4,131 196.4,124 C196.4,117 197.4,111 200,110 Z" '
    'fill="{canopy}" fill-opacity="0.55"/>'
)


FONT = "DM Sans, Poppins, DejaVu Sans, sans-serif"
WHITE = "#ffffff"

# one solid, bold colour per level (matte: no gradient, gloss or shadow)
LEVELS = {
    "abc": "#3b3fe0",
    "bronze": "#d65a17",
    "silver": "#5b6f8e",
    "gold": "#eea200",
    "diamond": "#0a7fd4",
}


def frame(key):
    return (
        f'<circle cx="200" cy="200" r="190" fill="{LEVELS[key]}"/>'
        '<circle cx="200" cy="200" r="172" fill="none" stroke="#ffffff" '
        'stroke-opacity="0.45" stroke-width="4"/>'
    )


def text(x, y, s, size, weight=800, spacing=0, opacity=1.0):
    return (
        f'<text x="{x}" y="{y}" text-anchor="middle" font-family="{FONT}" '
        f'font-size="{size}" font-weight="{weight}" letter-spacing="{spacing}" '
        f'fill="{WHITE}" fill-opacity="{opacity}">{s}</text>'
    )


def glider(key, scale=1.0, dx=0, dy=0, angle=0):
    canopy = LEVELS[key]
    tx = 200 - 200 * scale + dx
    ty = 170 - 170 * scale + dy
    return (
        f'<g transform="translate({tx:.1f},{ty:.1f}) scale({scale}) rotate({angle} 200 170)">'
        + GLIDER.format(c=WHITE, canopy=canopy)
        + "</g>"
    )


def chevrons(n, y=74):
    rows = "".join(
        f'<path d="M-19,{i * 13 + 7} L0,{i * 13 - 7} L19,{i * 13 + 7}"/>'
        for i in range(n)
    )
    return (
        f'<g transform="translate(200,{y - (n - 1) * 6.5})" fill="none" stroke="{WHITE}" '
        f'stroke-width="6" stroke-linecap="round" stroke-linejoin="round">{rows}</g>'
    )


def small_gem(y=74):
    return (
        f'<g transform="translate(200,{y}) scale(1.3)" stroke-linejoin="round">'
        f'<path d="M-17,-6 L-10,-15 L10,-15 L17,-6 L0,16 Z" fill="{WHITE}"/>'
        '<path d="M-17,-6 L17,-6 M-10,-15 L-5,-6 L0,16 L5,-6 L10,-15" fill="none" '
        'stroke="#000" stroke-opacity="0.18" stroke-width="1.6"/>'
        "</g>"
    )


def svg(key, body):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" '
        f'viewBox="0 0 400 400">{frame(key)}{body}</svg>'
    )


def letter_badge(letter):
    return svg(
        "abc",
        glider("abc", 0.4, dy=-82)
        + text(200, 262, letter, 158, weight=900)
        + text(200, 306, "BADGE", 19, weight=700, spacing=7, opacity=0.9),
    )


def level_badge(key, word, rank):
    return svg(
        key,
        rank
        + glider(key, 0.86, dy=2, angle=-16)
        + text(200, 300, word, 44, weight=800, spacing=4),
    )


# ---- leg icons: clean white line drawings ----
LINE = f'fill="none" stroke="{WHITE}" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"'


def icon_distance():
    return (
        f'<path d="M118,166 C150,118 250,118 282,150" {LINE} stroke-dasharray="0.1 17"/>'
        f'<circle cx="118" cy="166" r="11" fill="{WHITE}"/>'
        # location pin at the far end
        f'<path d="M282,154 C270,140 266,132 266,124 A16,16 0 0 1 298,124 C298,132 294,140 282,154 Z" fill="{WHITE}"/>'
        '<circle cx="282" cy="124" r="6" fill="#000" fill-opacity="0.2"/>'
    )


def icon_altitude():
    return (
        f'<path d="M106,198 L152,146 L176,172 L210,132 L256,198" {LINE}/>'
        f'<path d="M282,198 L282,96 M260,118 L282,94 L304,118" {LINE}/>'
    )


def icon_duration():
    return (
        f'<circle cx="200" cy="146" r="54" {LINE}/>'
        f'<path d="M200,146 L200,112 M200,146 L226,160" {LINE}/>'
        f'<path d="M188,82 L212,82" {LINE}/>'
    )


def icon_goal():
    return (
        f'<circle cx="200" cy="150" r="54" {LINE}/>'
        f'<circle cx="200" cy="150" r="28" {LINE}/>'
        f'<circle cx="200" cy="150" r="9" fill="{WHITE}"/>'
        f'<path d="M242,78 L242,150" {LINE}/>'
        f'<path d="M242,78 L280,91 L242,104 Z" fill="{WHITE}"/>'
    )


ICONS = {
    "distance": icon_distance,
    "altitude": icon_altitude,
    "duration": icon_duration,
    "goal": icon_goal,
}


def leg_badge(key, kind, value, label):
    return svg(
        key,
        ICONS[kind]()
        + text(200, 258, value, 46, weight=800)
        + text(
            200,
            294,
            label,
            17 if len(label) <= 15 else 14,
            weight=700,
            spacing=3,
            opacity=0.9,
        ),
    )


BADGES = [
    ("A Badge", "A-Soaring-Badge-Achievement.png", letter_badge("A")),
    ("B Badge", "B-Soaring-Badge-Achievement.png", letter_badge("B")),
    ("C Badge", "C-Soaring-Badge-Achievement-200x200.png", letter_badge("C")),
    ("Bronze Badge", "Bronze-Badge.png", level_badge("bronze", "BRONZE", chevrons(1))),
    (
        "FAI Silver Badge",
        "FAI-Silver-Badge.png",
        level_badge("silver", "SILVER", chevrons(2)),
    ),
    ("FAI Gold Badge", "FAI-Gold-Badge.png", level_badge("gold", "GOLD", chevrons(3))),
    (
        "FAI Diamond Badge",
        "FAI-Diamond-Badge--200x199.png",
        level_badge("diamond", "DIAMOND", small_gem()),
    ),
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
        print(f"{name:20} -> {OUT.name}/{filename}")
