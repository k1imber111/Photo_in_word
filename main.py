"""PhotoReportGenerator — консольное приложение для генерации фотоотчетов в MS Word."""

import argparse
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date, time
from os import stat_result
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from src.config import (
    DEFAULT_MARGIN_CM,
    PAGE_ORIENTATIONS,
    PHOTOS_PER_PAGE_MAX,
    PHOTOS_PER_PAGE_MIN,
    DocumentConfig,
    create_config,
    parse_photo_selection,
    validate_folder,
    validate_margin_cm,
    validate_photos_per_page,
    windows_path,
)
from src.document_builder import LayoutError, PhotoDocumentBuilder
from src.image_loader import (
    Photo,
    group_images_by_orientation,
    list_image_paths,
    list_photo_folders,
    load_images,
    load_photo,
    natural_sort_key,
)
from src.photo_dates import folder_date
from src.photo_organizer import move_photo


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
    parser.add_argument(
        "--order", choices=("orientation", "time"), default="orientation",
        help="Группировать по ориентации или сортировать по времени съёмки",
    )
    parser.add_argument(
        "--captions", choices=("number", "date", "name"),
        help="Подписи над фото: номер, дата съёмки или имя файла",
    )
    parser.add_argument(
        "--page-orientation", choices=PAGE_ORIENTATIONS, default="free",
        help="Ориентация страниц (по умолчанию свободная)",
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
    return windows_path(Path(value)).resolve()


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


def scan_catalog(root: Path) -> dict[Path, list[Path]]:
    """Обходит дерево папок, сохраняя порядок разделов и не переходя по ссылкам."""
    catalog = {root: list_image_paths(root)}
    pending = list(reversed(list_photo_folders(root)))
    while pending:
        folder = pending.pop()
        try:
            catalog[folder] = list_image_paths(folder)
            pending.extend(reversed(list_photo_folders(folder)))
        except OSError as error:
            print(f"Пропущена подпапка «{folder.name}». {error}")
    return catalog


def sections_from_folders(
    root: Path, catalog: dict[Path, list[Path]] | None = None,
) -> tuple[list[ReportSection], int]:
    """Собирает разделы из подпапок и учитывает пропуски."""
    catalog = scan_catalog(root) if catalog is None else catalog
    sections: list[ReportSection] = []
    skipped_without_section = 0
    for folder, paths in catalog.items():
        if folder == root or not paths:
            continue
        photos = load_images(paths)
        skipped = len(paths) - len(photos)
        if photos:
            sections.append(ReportSection(folder.name, folder, photos, skipped))
        else:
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
    root: Path, sections: list[ReportSection], root_paths: list[Path],
) -> list[ReportSection]:
    catalogs = {root: root_paths}
    while True:
        if sections:
            print("\nРазделы в порядке отчёта")
            for index, section in enumerate(sections, start=1):
                size = len(section.photos)
                print(f"{index}. {section.title} — фото: {size}, пропущено: {section.skipped}")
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
        if not 1 <= len(title) <= 255:
            print("Введите название раздела длиной от 1 до 255 символов.")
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
        if config.group_by_orientation:
            portrait, landscape = group_images_by_orientation(section.photos)
            groups = (landscape, portrait) if config.page_orientation == "free" else (landscape + portrait,)
        elif config.chronological:
            groups = (sorted(section.photos, key=lambda photo: (
                photo.stamp[0] if photo.stamp else date.max,
                (photo.stamp[1] or time.max) if photo.stamp else time.max,
                natural_sort_key(Path(photo.name)),
            )),)
        else:
            groups = (section.photos,)
        first_page = True
        for group in groups:
            for start in range(0, len(group), count):
                builder.add_page_with_photos(
                    group[start : start + count],
                    title=title if section_index == 0 and first_page else "",
                    section_title=section.title if first_page else "",
                )
                first_page = False
    return builder


def ask_output(config: DocumentConfig) -> tuple[Path, bool] | None:
    default = config.output_path
    while True:
        value = input(f"Папка или имя файла .docx (0 — отмена) [{default}]: ").strip().strip('"')
        if value == "0":
            return None
        try:
            config.output_path = windows_path(Path(value)).resolve() if value else default
            path = config.output_file_path
            if not path.parent.is_dir():
                print(f"Папка для сохранения не найдена: {path.parent}")
                continue
            if path.is_dir():
                print("По этому имени существует папка. Выберите другое имя.")
                continue
            overwrite = path.is_file()
            if overwrite:
                if path != config.output_path:
                    for index in range(2, 10001):
                        numbered = windows_path(path.with_stem(f"{path.stem}_{index}"))
                        if not numbered.exists():
                            return numbered, False
                    print("Выберите другое имя файла.")
                    continue
                print(f"Файл уже существует: {path}")
                if ask_choice("Заменить файл? 1 — да, 0 — другое имя [0]: ", "10", "0") == "0":
                    continue
            return path, overwrite
        except (OSError, ValueError) as error:
            print(f"Не удалось сохранить файл. {error}")


def organize_photos(paths: list[Path]) -> None:
    """Показывает план и перемещает только подтверждённые снимки."""
    plan: dict[Path, tuple[date, stat_result]] = {}
    unknown = []
    print("\nОпределяю даты съёмки…")
    for path in paths:
        try:
            if path.is_symlink():
                print(f"Оставлен в исходной папке: {path.name} — ссылка.")
                continue
            original = path.stat()
            photo = load_photo(path)
        except OSError as error:
            print(f"Пропуск «{path.name}». {error}")
            continue
        if photo is None:
            print(f"Оставлен в исходной папке: {path.name} — снимок не удалось прочитать.")
        elif photo.stamp:
            plan[path] = photo.stamp[0], original
        else:
            unknown.append((path, original))
    if unknown:
        print(f"Дата съёмки не определилась у {len(unknown)} фото.")
        for path, _ in unknown[:10]:
            print(f"  {path.name}")
        if len(unknown) > 10:
            print(f"  … и ещё {len(unknown) - 10}")
        choice = ask_choice("0 — оставить на месте, 1 — указать даты вручную [0]: ", "01", "0")
        if choice == "1":
            for path, original in unknown:
                while value := input(f"«{path.name}» — ДД.ММ.ГГГГ (Enter — оставить): ").strip():
                    day = folder_date(value)
                    if day is not None:
                        plan[path] = day, original
                        break
                    print("Введите существующую дату в формате ДД.ММ.ГГГГ.")
    if not plan:
        print("Перемещать нечего.")
        return
    counts = Counter(day for day, _ in plan.values())
    print(f"\nК перемещению — {len(plan)} фото. Папок по датам — {len(counts)}.")
    for day, size in sorted(counts.items()):
        print(f"  {day:%d.%m.%Y}   {size} фото")
    if ask_choice("Переместить файлы? 1 — да, 0 — оставить на месте [0]: ", "10", "0") == "0":
        print("Перемещение отменено.")
        return
    moved = 0
    for path, (day, original) in plan.items():
        try:
            current = path.stat()
            if (current.st_ino, current.st_size, current.st_mtime_ns) != (
                original.st_ino, original.st_size, original.st_mtime_ns,
            ):
                print(f"Пропуск «{path.name}». Файл изменился после проверки.")
                continue
            target = move_photo(path, day)
            moved += 1
            if target.name != path.name:
                print(f"Совпадение имён: «{path.name}» перемещён как «{target.name}».")
        except OSError as error:
            print(f"Не удалось переместить «{path.name}». {error}")
    print(f"Перемещено {moved} из {len(plan)} запланированных фото.")


def automatic_sections(
    root: Path, catalog: dict[Path, list[Path]],
) -> tuple[list[ReportSection], int]:
    sections, skipped = sections_from_folders(root, catalog)
    photos = load_images(catalog[root])
    skipped += len(catalog[root]) - len(photos)
    if photos:
        sections.insert(0, ReportSection("Фото из общей папки" if sections else "", root, photos, 0))
    return sections, skipped


def run_interactive(
    output: Path | None = None, root: Path | None = None, *, page_orientation: str = "free",
) -> int:
    print("\n  PhotoInWord  /  Фотоотчёты и сортировка")
    print("  " + "─" * 46)
    while True:
        root = root or ask_folder("Папка с фото или ссылка file:// (0 — выход)")
        if root is None:
            return 0
        try:
            catalog = scan_catalog(root)
        except OSError as error:
            print(f"Не удалось прочитать папку «{root}». {error}")
        else:
            if any(catalog.values()):
                break
            print("В выбранной папке и её подпапках нет файлов поддерживаемых форматов.")
        root = None

    title = root.name or "Фотоотчёт"
    root_paths = catalog[root]
    folders = sum(bool(paths) for folder, paths in catalog.items() if folder != root)
    print(f"\n  {title}   •   в общей папке: {len(root_paths)} фото   •   подпапок с фото: {folders}")
    print("\n  1  Создать фотоотчёт автоматически")
    if root_paths:
        print("  2  Разложить фото общей папки по датам")
        print("  3  Разложить по датам и создать фотоотчёт")
    print("  4  Настроить разделы вручную")
    print("  0  Выход")
    action = ask_choice("Действие [1]: ", "12340" if root_paths else "140", "1")
    if action == "0":
        return 0
    if action == "2":
        organize_photos(root_paths)
        return 0

    print("\n  Настройки фотоотчёта")
    count = ask_photo_count()
    default_orientation = str(PAGE_ORIENTATIONS.index(page_orientation) + 1)
    orientation = ask_choice(
        f"Ориентация страниц: 1 — книжная, 2 — альбомная, 3 — свободная [{default_orientation}]: ",
        "123", default_orientation,
    )
    chronological = ask_choice(
        "Порядок фото: 1 — по времени съёмки, 2 — сначала горизонтальные, затем вертикальные [1]: ",
        "12", "1",
    ) == "1"
    caption = ask_choice(
        "Подписать каждое фото? 0 — нет, 1 — дата, 2 — имя файла, 3 — «Фото №» [0]: ",
        "0123", "0",
    )
    gap = ask_gap() if action == "4" else DEFAULT_MARGIN_CM
    config = create_config(
        root, count, gap, output, group_by_orientation=not chronological,
        show_captions=caption != "0", caption_type={"1": "date", "2": "name"}.get(caption, "number"),
        chronological=chronological,
        page_orientation=PAGE_ORIENTATIONS[int(orientation) - 1],
    )
    destination = ask_output(config)
    if destination is None:
        print("Отчёт отменён.")
        return 0
    if action == "3":
        organize_photos(root_paths)
        catalog = scan_catalog(root)
    print("\nЧитаю снимки для отчёта…")
    if action == "4":
        sections, skipped = sections_from_folders(root, catalog)
        sections = ask_sections(root, sections, root_paths)
        if not sections:
            print("Сборка отменена.")
            return 0
    else:
        sections, skipped = automatic_sections(root, catalog)
    if not sections:
        print("Отчёт не создан. Ни один снимок не удалось прочитать.")
        return 1

    if chronological:
        unknown = sum(photo.stamp is None for section in sections for photo in section.photos)
        if unknown:
            print(f"Дата съёмки неизвестна у {unknown} фото. В каждом разделе они идут в конце по именам.")

    while True:
        try:
            builder = build_report(config, sections, title)
            break
        except LayoutError as error:
            print(error)
            config.margin_cm = ask_gap()

    total = sum(len(section.photos) for section in sections)
    skipped += sum(section.skipped for section in sections)
    while destination is not None:
        path, overwrite = destination
        try:
            builder.save(path, overwrite=overwrite)
        except (OSError, ValueError) as error:
            print(f"Не удалось сохранить «{path}». {error}")
            destination = ask_output(config)
        else:
            print(f"\nГотово. Фото: {total}, пропущено: {skipped}.\n  {path}")
            return 0
    print("Сохранение отчёта отменено.")
    return 0


def run_with_config(config: DocumentConfig) -> int:
    """Запуск с аргументами командной строки."""
    root = config.folder_path
    sections, skipped_without_section = automatic_sections(root, scan_catalog(root))
    if not sections:
        print("В указанной папке и её подпапках нет пригодных фото.")
        return 1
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
        folder = photo_folder(args.path) if args.path is not None else None
        if args.count is None:
            return run_interactive(output, folder, page_orientation=args.page_orientation)
        if folder is None:
            print("Вместе с --count укажите папку через --path.")
            return 1
        is_valid, count, msg = validate_photos_per_page(args.count)
        if not is_valid or count is None:
            print(f"Ошибка: {msg}")
            return 1
        return run_with_config(create_config(
            folder, count, output_path=output, group_by_orientation=args.order == "orientation",
            chronological=args.order == "time",
            show_captions=args.captions is not None, caption_type=args.captions or "number",
            page_orientation=args.page_orientation,
        ))
    except EOFError:
        print("\nВвод завершён.")
        return 1
    except KeyboardInterrupt:
        print("\n\nПрервано пользователем.")
        return 130
    except Exception as error:  # noqa: BLE001 — граница консольного приложения
        print(f"\nНе удалось завершить операцию. {error}")
        return 1


if __name__ == "__main__":
    exit_code = main()
    if sys.platform == "win32" and getattr(sys, "frozen", False) and sys.stdin.isatty():
        from ctypes import c_ulong, windll

        # У PyInstaller onefile консоль делят загрузчик и приложение.
        processes = (c_ulong * 2)()
        if 0 < windll.kernel32.GetConsoleProcessList(processes, len(processes)) <= len(processes):
            try:
                input("\nНажмите Enter, чтобы закрыть окно…")
            except (EOFError, KeyboardInterrupt):
                pass
    sys.exit(exit_code)
