"""Самопроверка раскладки и загрузки фото: python test_layout.py"""

import tempfile
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.document import Document as WordDocument
from docx.enum.section import WD_ORIENT
from PIL import Image

from main import ReportSection, build_report, photo_folder, sections_from_folders
from src.config import create_config, parse_photo_selection
from src.document_builder import PhotoDocumentBuilder
from src.image_loader import list_photo_folders, load_photo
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


def test_photo_selection() -> None:
    assert parse_photo_selection("7, 1–3, 3", 7) == [1, 2, 3, 7]
    assert parse_photo_selection("2-4", 7) == [2, 3, 4]
    assert parse_photo_selection(" 1 , 7 ", 7) == [1, 7]
    assert parse_photo_selection("1", 1) == [1]

    invalid = [
        "",              # пустая строка
        "   ",            # только пробелы
        "abc",            # не число
        "4-2",            # обратный диапазон
        "1, 8",            # номер вне границ
        "0",              # нулевой номер
        "-3",              # отрицательный номер
        "3,,7",            # пустой элемент
        "1-7-3",            # лишний разделитель
        "3.5",              # дробный номер
        "1,7,",            # висящая запятая
    ]
    for value in invalid:
        try:
            result = parse_photo_selection(value, 7)
        except ValueError:
            continue
        raise AssertionError((value, result))


def test_folder_sections() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "Отчёт участка"
        (root / "Дата 10").mkdir(parents=True)
        (root / "Дата 2" / "Вложенная папка").mkdir(parents=True)
        (root / "Дата 1.jpg").touch()
        assert [folder.name for folder in list_photo_folders(root)] == ["Дата 2", "Дата 10"]
        assert photo_folder(root.as_uri()) == root.resolve()

        image = Image.new("RGB", (300, 200), "blue")
        image.save(root / "Дата 10" / "снимок.jpg")
        image.save(root / "Дата 2" / "Вложенная папка" / "снимок.jpg")
        (root / "Дата 2" / "битый.jpg").write_bytes(b"broken")
        sections, skipped = sections_from_folders(root)
        assert [(part.title, len(part.photos)) for part in sections] == [
            ("Вложенная папка", 1), ("Дата 10", 1),
        ]
        assert skipped == 1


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


def test_report_sections() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        paths = [folder / "landscape.jpg", folder / "portrait.jpg"]
        Image.new("RGB", (300, 200), "blue").save(paths[0])
        Image.new("RGB", (200, 300), "red").save(paths[1])
        landscape, portrait = map(load_photo, paths)
        assert landscape is not None and portrait is not None
        sections = [
            ReportSection("Поле", folder, [landscape, portrait, landscape, portrait, landscape], 0),
            ReportSection("Ангар", folder, [portrait, landscape] * 5, 0),
        ]
        target = folder / "report.docx"
        config = create_config(folder, 4, group_by_orientation=False, show_captions=True)
        builder = build_report(config, sections, "Фотоотчёт")
        builder.save(target, overwrite=False)
        doc = Document(target)
        assert len(doc.sections) == 5
        assert [section.different_first_page_header_footer for section in doc.sections] == [
            True, False, False, False, False,
        ]
        assert all(
            abs(actual.cm - expected) < 0.002
            for section in doc.sections
            for actual, expected in zip(
                (section.left_margin, section.right_margin, section.top_margin, section.bottom_margin),
                (2, 1, 2, 2), strict=True,
            )
        )
        header = doc.sections[0].header.paragraphs[0]
        assert header.runs[0].font.name == "Trebuchet MS" and header.runs[0].font.size.pt == 10
        assert [element.text for element in header._p.xpath(".//w:instrText")] == ["PAGE"]
        assert [p.text for p in doc.paragraphs if p.text] == ["Фотоотчёт", "Поле", "Ангар"]
        assert [len(table._tbl.xpath(".//w:drawing")) for table in doc.tables] == [4, 1, 4, 4, 2]
        assert [shape.width > shape.height for shape in list(doc.inline_shapes)[:5]] == [
            True, False, True, False, True,
        ]
        indent = doc.styles["Название раздела"].paragraph_format.first_line_indent
        assert abs(indent.cm - 1.12) < 0.001
        assert doc.tables[-1].cell(0, 0).paragraphs[0].text == "Фото 14"
        try:
            builder.save(target, overwrite=False)
        except FileExistsError:
            pass
        else:
            raise AssertionError("Сохранение заменило существующий файл")


def test_report_save_failures() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        target = folder / "report.docx"
        target.write_bytes(b"existing")
        builders = [build_report(create_config(folder, 1), []) for _ in range(2)]

        def partial_save(_document: WordDocument, path: str) -> None:
            Path(path).write_bytes(b"partial")
            raise OSError("Имитируем сбой записи")

        try:
            with patch.object(type(builders[0].document), "save", partial_save):
                builders[0].save(target, overwrite=True)
        except OSError:
            assert target.read_bytes() == b"existing"
            assert list(folder.iterdir()) == [target]
        else:
            raise AssertionError("Ожидался сбой записи")

        target.unlink()

        def publish(builder: PhotoDocumentBuilder) -> bool:
            try:
                builder.save(target, overwrite=False)
            except FileExistsError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sum(pool.map(publish, builders)) == 1
        assert list(folder.iterdir()) == [target]
        Document(target)


def test_page_orientation() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        photos = []
        for name, size in (("панорама.png", (1200, 100)), ("высокое.webp", (100, 1200))):
            path = folder / name
            Image.new("RGB", size).save(path)
            photo = load_photo(path)
            assert photo is not None
            photos.append(photo)
        sections = [ReportSection("Раздел", folder, photos, 0)] * 2
        for mode, expected in (("portrait", WD_ORIENT.PORTRAIT), ("landscape", WD_ORIENT.LANDSCAPE)):
            config = create_config(folder, 2, page_orientation=mode, show_captions=True, caption_type="name")
            builder = build_report(config, sections, "Фотоотчёт")
            target = folder / f"{mode}.docx"
            builder.save(target)
            doc = Document(target)
            assert len(doc.sections) == len(doc.tables) == 2
            assert all(section.orientation == expected for section in doc.sections)
            assert all(
                (section.page_width > section.page_height) == (expected == WD_ORIENT.LANDSCAPE)
                for section in doc.sections
            )
            assert [len(table._tbl.xpath(".//w:drawing")) for table in doc.tables] == [2, 2]
            assert [p.text for p in doc.paragraphs if p.text] == ["Фотоотчёт", "Раздел", "Раздел"]
            for shape, photo in zip(doc.inline_shapes, photos * 2, strict=True):
                assert abs(shape.width / shape.height - photo.width / photo.height) < 0.001

        free = build_report(create_config(folder, 2), sections).document
        assert [section.orientation for section in free.sections] == [
            WD_ORIENT.LANDSCAPE, WD_ORIENT.PORTRAIT,
        ] * 2


if __name__ == "__main__":
    test_choose_layout()
    test_photo_selection()
    test_folder_sections()
    test_load_photo()
    test_report_sections()
    test_report_save_failures()
    test_page_orientation()
    print("OK")
