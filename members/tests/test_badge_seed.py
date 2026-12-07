"""The badge catalog seed (loaddata/badges-demo) ships an image for every badge.

import_badges_demo.sh uploads loaddata/badges-demo/<image path> for each image
the fixture names, so every path must exist next to the seed, and each file
must be a real image of the size make_badge_images.py draws.
"""

import json
from pathlib import Path

from PIL import Image

SEED_DIR = Path(__file__).resolve().parents[2] / "loaddata" / "badges-demo"
FIXTURE = SEED_DIR / "members.Badge.json"


def _rows():
    return json.loads(FIXTURE.read_text())


def test_every_badge_and_leg_has_an_image_path():
    rows = _rows()
    assert len(rows) == 15
    assert all(row["fields"]["image"] for row in rows)


def test_every_image_path_ships_with_the_seed():
    for row in _rows():
        path = SEED_DIR / row["fields"]["image"]
        assert path.is_file(), f"{row['fields']['name']}: {path} is missing"
        with Image.open(path) as image:
            assert image.format == "PNG"
            assert image.size == (400, 400)


def test_image_paths_live_under_badge_images_and_are_unique():
    paths = [row["fields"]["image"] for row in _rows()]
    assert all(path.startswith("badge_images/") for path in paths)
    assert len(set(paths)) == len(paths)


def test_no_stray_images_in_the_seed_folder():
    named = {Path(row["fields"]["image"]).name for row in _rows()}
    shipped = {path.name for path in (SEED_DIR / "badge_images").glob("*.png")}
    assert shipped == named


def test_legs_point_at_badges_in_the_same_seed():
    rows = _rows()
    pks = {row["pk"] for row in rows}
    legs = [row for row in rows if row["fields"]["parent_badge"]]
    assert len(legs) == 8
    assert all(row["fields"]["parent_badge"] in pks for row in legs)
