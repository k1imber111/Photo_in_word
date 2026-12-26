"""PhotoReportGenerator — консольное приложение для генерации фотоотчетов в MS Word."""

import argparse
import logging
import sys
from dataclasses import dataclass
from math import ceil
from pathlib import Path

from src.config import (
    DEFAULT_MARGIN_CM,
    PHOTOS_PER_PAGE_MAX,
    PHOTOS_PER_PAGE_MIN,
    DocumentConfig,
    create_config,
    parse_photo_selection,
    validate_folder,
    validate_margin_cm,
    validate_photos_per_page,
)
from src.document_builder import LayoutError, PhotoDocumentBuilder
from src.image_loader import (
    Photo,
    group_images_by_orientation,
    list_image_paths,
    load_images,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
)
logger = logging.getLogger(__name__)


@dataclass
class ReportSection:
    title: str
    folder: Path
    photos: list[Photo]
    skipped: int


def parse_args() -> argparse.Namespace:
    """Разбор аргументов командной строки. При отсутствии path/count запускается интерактивный режим."""
    parser = argparse.ArgumentParser(
        description="Генерация фотоотчёта в формате .docx из папки с изображениями."
    )
    parser.add_argument(
        "--path", "-p",
        type=str,
        help="Путь к папке с фотографиями",
    )
    parser.add_argument(
        "--count", "-c",
        type=int,
        help="Количество фото на одной странице (1–12)",
    )
    parser.add_argument(
        "--output", "-o",
        type=str,
        default=None,
        help="Путь для сохранения: каталог или полный путь к файлу .docx (необязательно)",
    )
    return parser.parse_args()


def ask_choice(prompt: str, choices: str, default: str = "") -> str:
    while True:
        value = input(prompt).strip() or default
        if len(value) == 1 and value in choices:
            return value
        print(f"Допустимые варианты — {', '.join(choices)}.")


def ask_folder(prompt: str) -> Path | None:
    while True:
        folder_input = input(prompt).strip().strip('"')
        if folder_input == "0":
            return None
        is_valid, msg = validate_folder(folder_input)
        if folder_input and is_valid:
            return Path(folder_input).resolve()
        print(msg or "Введите путь к папке.")


def ask_photo_count() -> int:
    while True:
        prompt = f"Количество фото на лист ({PHOTOS_PER_PAGE_MIN}–{PHOTOS_PER_PAGE_MAX}) [4]: "
        photos_input = input(prompt).strip() or "4"
        is_valid, value, msg = validate_photos_per_page(photos_input)
        if is_valid and value is not None:
            return value
        print(msg)


def ask_gap() -> float:
    while True:
        is_valid, value, msg = validate_margin_cm(input(f"Отступ между фото в см [{DEFAULT_MARGIN_CM}]: "))
        if is_valid and value is not None:
            return value
        print(msg)


def ask_section(title: str, by_number: bool, catalogs: dict[Path, list[Path]]) -> ReportSection | None:
    while True:
        folder = ask_folder("Путь к папке с фото (0 — назад): ")
        if folder is None:
            return None
        try:
            if by_number:
                if folder not in catalogs:
                    catalogs[folder] = list_image_paths(folder)
                paths = catalogs[folder]
            else:
                paths = list_image_paths(folder)
        except OSError as error:
            print(f"Не удалось прочитать папку «{folder}». {error}")
            continue
        if not paths:
            print(f"В папке «{folder}» нет файлов поддерживаемых форматов.")
            if by_number:
                catalogs.pop(folder)
            continue

        selection = ""
        if by_number:
            for number, path in enumerate(paths, start=1):
                print(f"{number:>4}. {path.name}")
        while by_number:
            selection = input("Номера фото, например 1–3, 7 (0 — другая папка): ").strip()
            if selection == "0":
                break
            try:
                numbers = parse_photo_selection(selection, len(paths))
            except ValueError as error:
                print(error)
                continue
            paths = [paths[number - 1] for number in numbers]
            break
        if selection == "0":
            continue

        photos = load_images(paths)
        if photos:
            if by_number:
                print("Выбраны файлы " + ", ".join(photo.name for photo in photos))
            return ReportSection(title, folder, photos, len(paths) - len(photos))
        print(f"Для «{title or 'Фотоотчёт'}» нет пригодных снимков. Выберите фото заново.")


def ask_sections(count: int) -> list[ReportSection]:
    sections: list[ReportSection] = []
    catalogs: dict[Path, list[Path]] = {}
    while True:
        if sections:
            print("\nРазделы в порядке отчёта")
            for index, section in enumerate(sections, start=1):
                size = len(section.photos)
                print(f"{index}. {section.title} — фото: {size}, листов: {ceil(size / count)}, пропущено: {section.skipped}")
        print("\n1 — добавить раздел, 2 — изменить, 3 — переместить, 4 — удалить")
        print("5 — продолжить к сохранению, 0 — отменить")
        action = ask_choice("Действие [1]: ", "123450" if sections else "10", "1")
        if action == "0":
            return []
        if action == "5":
            return sections

        if action == "1":
            index = len(sections)
        else:
            while True:
                value = input(f"Номер раздела (1–{len(sections)}, 0 — назад): ").strip()
                if value.isdecimal() and len(value) <= len(str(len(sections))):
                    index = int(value) - 1
                    if -1 <= index < len(sections):
                        break
                print("Введите номер из списка.")
            if index == -1:
                continue

        if action == "3":
            value = input(f"Новая позиция (1–{len(sections)}): ").strip()
            if value.isdecimal() and len(value) <= len(str(len(sections))) and 1 <= int(value) <= len(sections):
                sections.insert(int(value) - 1, sections.pop(index))
            else:
                print("Введите номер позиции из списка.")
            continue
        if action == "4":
            sections.pop(index)
            continue

        current_title = sections[index].title if action == "2" else ""
        hint = f" [{current_title}]" if current_title else ""
        title = input(f"Дата или название раздела{hint}: ").strip() or current_title
        if not title:
            print("Введите дату или название раздела.")
            continue
        choices = "120" if action == "1" else "1230"
        menu = "1 — вся отдельная папка, 2 — номера фото из общей папки"
        if action == "2":
            menu += ", 3 — сохранить текущие фото"
        print(menu)
        source = ask_choice("Источник (0 — назад) [1]: ", choices, "1")
        if source == "3":
            sections[index].title = title
        if source in ("1", "2"):
            section = ask_section(title, source == "2", catalogs)
            if section is not None:
                sections[index : index + 1] = [section]


def build_report(
    config: DocumentConfig, sections: list[ReportSection], title: str = "",
) -> PhotoDocumentBuilder:
    builder = PhotoDocumentBuilder(config)
    count = config.photos_per_page
    for section_index, section in enumerate(sections):
        for start in range(0, len(section.photos), count):
            builder.add_page_with_photos(
                section.photos[start : start + count],
                title=title if section_index == 0 and start == 0 else "",
                section_title=section.title if start == 0 else "",
            )
    return builder


def ask_output(builder: PhotoDocumentBuilder, config: DocumentConfig) -> Path | None:
    default = config.output_path
    while True:
        value = input(f"Папка или имя файла .docx (0 — отмена) [{default}]: ").strip().strip('"')
        if value == "0":
            return None
        try:
            config.output_path = Path(value).resolve() if value else default
            path = config.output_file_path
            if not path.parent.is_dir():
                print(f"Папка для сохранения не найдена: {path.parent}")
                continue
            overwrite = path.is_file()
            if overwrite:
                print(f"Файл уже существует: {path}")
                if ask_choice("Заменить файл? 1 — да, 0 — другое имя [0]: ", "10", "0") == "0":
                    continue
            builder.save(path, overwrite=overwrite)
            return path
        except FileExistsError:
            print("Файл появился по указанному пути. Выберите имя повторно.")
        except (OSError, ValueError) as error:
            print(f"Не удалось сохранить файл. {error}")


def run_interactive(output: Path | None = None) -> int:
    print("\nPhotoInWord — фотоотчёт в Word")
    mode = ask_choice("1 — одна папка, 2 — отчёт с разделами, 0 — выход [1]: ", "120", "1")
    if mode == "0":
        return 0
    count = ask_photo_count()
    gap = ask_gap()
    title = ""
    if ask_choice("Добавить общий заголовок? 1 — да, 0 — нет [0]: ", "10", "0") == "1":
        title = input("Название отчёта [Фотоотчёт]: ").strip() or "Фотоотчёт"
    captions = ask_choice("Добавить подписи «Фото 1», «Фото 2»? 1 — да, 0 — нет [0]: ", "10", "0") == "1"
    if mode == "1":
        section = ask_section("", False, {})
        sections = [section] if section is not None else []
    else:
        sections = ask_sections(count)
    if not sections:
        print("Сборка отменена.")
        return 0

    config = create_config(
        sections[0].folder, count, gap, output, group_by_orientation=False, show_captions=captions,
    )
    while True:
        try:
            builder = build_report(config, sections, title)
            break
        except LayoutError as error:
            print(error)
            config.margin_cm = ask_gap()

    total = sum(len(section.photos) for section in sections)
    skipped = sum(section.skipped for section in sections)
    pages = sum(ceil(len(section.photos) / count) for section in sections)
    print(f"К сохранению — фото: {total}, пропущено: {skipped}, листов по плану: {pages}.")
    path = ask_output(builder, config)
    if path is None:
        print("Сохранение отменено.")
        return 0
    print(f"Готово. Фото: {total}, пропущено: {skipped}. Документ сохранён в «{path}».")
    return 0


def run_with_config(config: DocumentConfig) -> int:
    """Запуск с аргументами командной строки."""
    paths = list_image_paths(config.folder_path)
    images = load_images(paths)
    if not images:
        print("Ошибка: в указанной папке нет пригодных изображений.")
        return 1

    portrait, landscape = group_images_by_orientation(images)
    groups = (landscape, portrait) if config.group_by_orientation else (images,)
    sections = [ReportSection("", config.folder_path, group, 0) for group in groups if group]
    builder = build_report(config, sections)
    output_path = config.output_file_path
    try:
        explicit_file = config.output_path == output_path
        builder.save(output_path, overwrite=explicit_file)
    except FileExistsError:
        print(f"Файл уже существует: {output_path}. Задайте другое имя через --output.")
        return 1
    except PermissionError:
        print(f"Ошибка: нет прав на запись в «{output_path}».")
        return 1
    except OSError as e:
        print(f"Ошибка при сохранении файла: {e}")
        return 1

    print(f"Готово. Фото: {len(images)}, пропущено: {len(paths) - len(images)}. Документ сохранён в «{output_path}».")
    return 0


def main() -> int:
    """Точка входа: CLI или интерактивный режим."""
    try:
        args = parse_args()

        output = Path(args.output) if args.output else None
        if args.path is None and args.count is None:
            return run_interactive(output)
        if args.path is None or args.count is None:
            print("Ошибка: укажите оба аргумента --path и --count.")
            return 1
        is_valid, msg = validate_folder(args.path)
        if not is_valid:
            print(msg)
            return 1
        is_valid, count, msg = validate_photos_per_page(args.count)
        if not is_valid or count is None:
            print(f"Ошибка: {msg}")
            return 1
        return run_with_config(create_config(Path(args.path), count, output_path=output))
    except EOFError:
        print("\nВвод завершён. Документ не сохранён.")
        return 1
    except KeyboardInterrupt:
        print("\n\nПрервано пользователем.")
        return 130
    except Exception as e:
        logger.exception("Критическая ошибка")
        print(f"\nОшибка: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
