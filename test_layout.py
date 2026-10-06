"""Самопроверка раскладки и загрузки фото: python test_layout.py"""

import tempfile
from math import ceil
from pathlib import Path

from PIL import Image

from src.image_loader import load_photo
from src.utils import calculate_image_size, choose_layout

PORTRAIT_PAGE = (19.0, 27.4)
LANDSCAPE_PAGE = (27.4, 18.7)
PAGES = [PORTRAIT_PAGE, LANDSCAPE_PAGE]
GAP = 0.5


def test_choose_layout() -> None:
    landscape, portrait = 3 / 2, 2 / 3
    # 4 альбомных — альбомный лист 2×2
    assert choose_layout([landscape] * 4, PAGES, GAP) == (1, 2, 2)
    # 2 альбомных — друг под другом на книжном листе
    assert choose_layout([landscape] * 2, PAGES, GAP) == (0, 2, 1)
    # 4 книжных — книжный лист 2×2
    assert choose_layout([portrait] * 4, PAGES, GAP) == (0, 2, 2)
    # 1 фото — лист той же ориентации
    assert choose_layout([landscape], PAGES, GAP) == (1, 1, 1)
    assert choose_layout([portrait], PAGES, GAP) == (0, 1, 1)

    for ratio in (landscape, portrait, 1.0, 16 / 9, 9 / 16):
        for count in range(1, 13):
            page_index, rows, cols = choose_layout([ratio] * count, PAGES, GAP)
            assert rows == ceil(count / cols), (ratio, count, rows, cols)
            page_width, page_height = PAGES[page_index]
            cell = (page_width / cols - GAP, page_height / rows - GAP)
            width, height = calculate_image_size(*cell, ratio, 1)
            # Фото не больше ячейки и упирается в неё хотя бы одной стороной
            assert width <= cell[0] + 1e-9 and height <= cell[1] + 1e-9
            assert abs(width - cell[0]) < 1e-9 or abs(height - cell[1]) < 1e-9
            assert abs(width / height - ratio) < 1e-9


def test_load_photo() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)

        # EXIF Orientation=6: пиксели лежат боком, после поворота фото книжное
        rotated = folder / "rotated.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (300, 200), "red").save(rotated, exif=exif)
        photo = load_photo(rotated)
        assert photo is not None and (photo.width, photo.height) == (200, 300)

        # Большое фото уменьшается, прозрачный PNG и WebP перекодируются в JPEG
        big = folder / "big.png"
        Image.new("RGBA", (5000, 2500), (0, 0, 255, 0)).save(big)
        photo = load_photo(big)
        assert photo is not None and (photo.width, photo.height) == (2000, 1000)
        assert photo.data[:2] == b"\xff\xd8"

        webp = folder / "pic.webp"
        Image.new("RGB", (100, 80)).save(webp)
        photo = load_photo(webp)
        assert photo is not None and photo.data[:2] == b"\xff\xd8"

        broken = folder / "broken.jpg"
        broken.write_bytes(b"not an image")
        assert load_photo(broken) is None


if __name__ == "__main__":
    test_choose_layout()
    test_load_photo()
    print("OK")
