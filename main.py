"""PhotoReportGenerator — консольное приложение для генерации фотоотчетов в MS Word."""

import argparse
import logging
import sys
from dataclasses import dataclass, replace
from math import ceil
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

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
    list_photo_folders,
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


def photo_folder(value: str) -> Path:
    """Принимает путь к папке или локальную ссылку file://."""
    value = value.strip().strip('"')
    if value.lower().startswith("file://"):
        url = urlsplit(value)
        if url.query or url.fragment:
            raise ValueError("Укажите ссылку file:// на папку без параметров.")
        server = "" if url.netloc.lower() in ("", "localhost") else f"//{url.netloc}"
        value = url2pathname(server + url.path)
    if not value:
        raise ValueError("Введите путь к папке.")
    valid, message = validate_folder(value)
    if not valid:
        raise ValueError(message)
    return Path(value).resolve()


def ask_folder(prompt: str, default: Path | None = None) -> Path | None:
    while True:
        hint = f" [{default}]" if default is not None else ""
        folder_input = input(f"{prompt}{hint}: ").strip()
        if folder_input == "0":
            return None
        if not folder_input and default is not None:
            return default
        try:
            return photo_folder(folder_input)
        except (OSError, ValueError) as error:
            print(error)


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


def sections_from_folders(root: Path) -> tuple[list[ReportSection], int]:
    """Собирает разделы из непосредственных подпапок и учитывает пропуски."""
    sections: list[ReportSection] = []
    skipped_without_section = 0
    for folder in list_photo_folders(root):
        try:
            paths = list_image_paths(folder)
        except OSError as error:
            print(f"Пропущена подпапка «{folder.name}». {error}")
            continue
        photos = load_images(paths)
        skipped = len(paths) - len(photos)
        if photos:
            sections.append(ReportSection(folder.name, folder, photos, skipped))
        elif paths:
            print(f"В подпапке «{folder.name}» нет пригодных снимков.")
            skipped_without_section += skipped
    return sections, skipped_without_section


def ask_section(
    title: str, by_number: bool, catalogs: dict[Path, list[Path]], root: Path,
) -> ReportSection | None:
    while True:
        folder = ask_folder("Папка с фото (0 — назад)", default=root if by_number else None)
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
            selection = input("Номера фото, например 1–3, 7 (Enter — все, 0 — другая папка): ").strip()
            if selection in ("", "0"):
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


def ask_sections(
    count: int, root: Path, sections: list[ReportSection], root_paths: list[Path],
) -> list[ReportSection]:
    catalogs = {root: root_paths}
    while True:
        if sections:
            print("\nРазделы в порядке отчёта")
            for index, section in enumerate(sections, start=1):
                size = len(section.photos)
                print(f"{index}. {section.title} — фото: {size}, листов: {ceil(size / count)}, пропущено: {section.skipped}")
        print("\n1 — добавить раздел, 2 — изменить, 3 — переместить, 4 — удалить")
        print("5 — продолжить к сохранению, 0 — отменить")
        default = "5" if sections else "1"
        action = ask_choice(f"Действие [{default}]: ", "123450" if sections else "10", default)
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
        default_source = "3" if action == "2" else "2" if root_paths else "1"
        source = ask_choice(f"Источник (0 — назад) [{default_source}]: ", choices, default_source)
        if source == "3":
            sections[index].title = title
        if source in ("1", "2"):
            section = ask_section(title, source == "2", catalogs, root)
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
    while True:
        root = ask_folder("Путь или ссылка file:// на каталог с фото (0 — выход)")
        if root is None:
            return 0
        try:
            root_paths = list_image_paths(root)
            sections, skipped_without_section = sections_from_folders(root)
        except OSError as error:
            print(f"Не удалось прочитать папку «{root}». {error}")
            continue
        if sections or root_paths:
            break
        print("В выбранной папке и её непосредственных подпапках нет пригодных фото.")

    title = root.name or "Фотоотчёт"
    print(f"Название отчёта — «{title}».")
    if sections:
        print(f"Разделы по подпапкам — {len(sections)}.")
        if root_paths:
            print(f"В корневой папке есть отдельные фото ({len(root_paths)}). Их можно добавить отдельным разделом.")
    else:
        print("Введите названия разделов и выберите для них снимки.")
    count = ask_photo_count()
    gap = ask_gap()
    captions = ask_choice("Добавить подписи «Фото 1», «Фото 2»? 1 — да, 0 — нет [0]: ", "10", "0") == "1"
    sections = ask_sections(count, root, sections, root_paths)
    if not sections:
        print("Сборка отменена.")
        return 0

    config = create_config(
        root, count, gap, output, group_by_orientation=False, show_captions=captions,
    )
    while True:
        try:
            builder = build_report(config, sections, title)
            break
        except LayoutError as error:
            print(error)
            config.margin_cm = ask_gap()

    total = sum(len(section.photos) for section in sections)
    skipped = skipped_without_section + sum(section.skipped for section in sections)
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
    root = config.folder_path
    paths = list_image_paths(root)
    sections, skipped_without_section = sections_from_folders(root)
    if sections:
        config = replace(config, group_by_orientation=False)
        if paths:
            print(f"В отчёт вошли подпапки. Отдельных фото в корне — {len(paths)}.")
    else:
        images = load_images(paths)
        if not images:
            print("Ошибка: в указанной папке и её непосредственных подпапках нет пригодных фото.")
            return 1
        portrait, landscape = group_images_by_orientation(images)
        groups = (landscape, portrait) if config.group_by_orientation else (images,)
        sections = [ReportSection("", root, group, 0) for group in groups if group]
        skipped_without_section += len(paths) - len(images)
    builder = build_report(config, sections, root.name or "Фотоотчёт")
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

    total = sum(len(section.photos) for section in sections)
    skipped = skipped_without_section + sum(section.skipped for section in sections)
    print(f"Готово. Фото: {total}, пропущено: {skipped}. Документ сохранён в «{output_path}».")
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
        try:
            folder = photo_folder(args.path)
        except (OSError, ValueError) as error:
            print(error)
            return 1
        is_valid, count, msg = validate_photos_per_page(args.count)
        if not is_valid or count is None:
            print(f"Ошибка: {msg}")
            return 1
        return run_with_config(create_config(folder, count, output_path=output))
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
