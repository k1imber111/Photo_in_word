"""Проверка чтения EXIF-штампа съёмки (DateTimeOriginal) из JPEG."""

import os
from datetime import date, time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

from PIL import Image

from src.image_loader import list_image_paths, load_photo
from src.photo_dates import capture_stamp
from src.photo_organizer import move_photo


def test_capture_stamp_reads_date_time_original() -> None:
    exif = Image.Exif()
    exif[306] = "2024:01:01 11:10:09"
    exif[34665] = {36867: "2026:11:12 14:20:30", 36868: "2026:11:13 14:20:30"}
    for tags, expected in (
        (exif[34665], (date(2026, 11, 12), time(14, 20, 30))),
        ({36868: "2026:11:13 14:20:30"}, (date(2026, 11, 13), time(14, 20, 30))),
        ({36867: "2026:11:31 14:20:30"}, (date(2026, 1, 1), None)),
    ):
        exif[34665] = tags
        with BytesIO() as buffer:
            Image.new("RGB", (8, 8)).save(buffer, format="JPEG", exif=exif)
            buffer.seek(0)
            with Image.open(buffer) as image:
                assert capture_stamp(image, "IMG_20260101.jpg") == expected


def test_filename_and_move() -> None:
    day = date(2026, 11, 12)
    with Image.new("RGB", (8, 8)) as image:
        assert capture_stamp(image, "IMG_20261112_142030.jpg") == (day, time(14, 20, 30))
        assert capture_stamp(image, "IMG_20261112_142030 copy 12.11.2026.jpg") == (
            day, time(14, 20, 30)
        )
        assert capture_stamp(image, "IMG_2026-11-12_14-20-30.jpg") == (day, time(14, 20, 30))
        assert capture_stamp(image, "IMG_20261112142030.jpg") == (day, time(14, 20, 30))
        assert capture_stamp(image, "20261112_111000 to 20261112_142000.jpg") == (day, None)
        assert capture_stamp(image, "12.11.2026 IMG 2.jpg") == (day, None)
        assert capture_stamp(image, "IMG_20261131_142030.jpg") is None
        assert capture_stamp(image, "IMG_202611120001234.jpg") is None
        assert capture_stamp(image, "20261112 backup 20261113.jpg") is None
        assert capture_stamp(image, "20240229.jpg") == (date(2024, 2, 29), None)
        assert capture_stamp(image, "20260229.jpg") is None

    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        source = root / "снимок.jpg"
        folder = root / "12.11.2026"
        folder.mkdir()
        (folder / source.name).write_bytes(b"existing")
        source.write_bytes(b"source")
        target = move_photo(source, day)
        assert target == folder / "снимок (2).jpg"
        assert target.read_bytes() == b"source" and not source.exists()
        assert (folder / source.name).read_bytes() == b"existing"
        source.write_bytes(b"another")
        try:
            (root / "13.11.2026").touch()
            move_photo(source, date(2026, 11, 13))
        except FileExistsError:
            assert source.read_bytes() == b"another"
        else:
            raise AssertionError("Ожидался конфликт с файлом вместо папки")


def test_windows_long_move() -> None:
    if os.name != "nt":
        return
    with TemporaryDirectory(dir="\\\\?\\" + str(Path(gettempdir()).resolve())) as temporary:
        extended = Path(temporary)
        root = Path(temporary.removeprefix("\\\\?\\"))
        day = date(2026, 11, 12)
        folder = extended / "12.11.2026"
        folder.mkdir()
        for stem in ("a" * 204, "📷" * 124 + "abc"):
            source = extended / (stem + ".jpg")
            original = folder / source.name
            Image.new("RGB", (4, 4), "red").save(source)
            Image.new("RGB", (4, 4), "blue").save(original)
            before = source.read_bytes()
            existing = original.read_bytes()
            target = move_photo(root / source.name, day)
            assert target.name.endswith(" (2).jpg")
            assert target.read_bytes() == before and not source.exists()
            assert original.read_bytes() == existing
        photos = list_image_paths(root / "12.11.2026")
        assert len(photos) == 4 and all(load_photo(photo) is not None for photo in photos)


if __name__ == "__main__":
    test_capture_stamp_reads_date_time_original()
    test_filename_and_move()
    test_windows_long_move()
    print("OK")
