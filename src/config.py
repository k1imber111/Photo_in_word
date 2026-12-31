"""Конфигурация и валидация ввода для PhotoReportGenerator."""

import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

OUTPUT_FILENAME_TEMPLATE = "PhotoReport_YYYY-MM-DD_HH-MM.docx"
DEFAULT_MARGIN_CM = 0.5
MARGIN_MIN_CM = 0.1
MARGIN_MAX_CM = 5.0
PHOTOS_PER_PAGE_MIN = 1
PHOTOS_PER_PAGE_MAX = 12
PAGE_ORIENTATIONS = ("portrait", "landscape", "free")

_SELECTION_TOKEN_RE = re.compile(r"(\d+)(?:\s*[-–—]\s*(\d+))?")


def windows_path(path: Path) -> Path:
    """Включает длинный путь для Win32 без изменения системных настроек."""
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    # Оставляем запас под временную папку при сохранении DOCX.
    if absolute.startswith(("\\\\?\\", "\\\\.\\")) or len(absolute.encode("utf-16-le", "surrogatepass")) < 440:
        return path
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)


def generate_output_filename() -> str:
    """Генерирует имя файла по шаблону PhotoReport_YYYY-MM-DD_HH-MM.docx."""
    return datetime.now().strftime("PhotoReport_%Y-%m-%d_%H-%M.docx")


@dataclass
class DocumentConfig:
    """Конфигурация документа."""

    folder_path: Path
    photos_per_page: int
    margin_cm: float
    output_path: Path  # каталог для сохранения или полный путь к файлу
    group_by_orientation: bool = True  # по ТЗ: строгое разделение по ориентации
    show_captions: bool = False
    caption_type: str = "number"
    chronological: bool = False
    page_orientation: str = "free"

    @property
    def output_file_path(self) -> Path:
        """Полный путь к выходному файлу. Если output_path — каталог, имя генерируется по шаблону."""
        p = windows_path(Path(self.output_path))
        if p.suffix.lower() == ".docx" and not p.is_dir():
            return p.resolve()
        base = p.resolve() if p.is_dir() else p
        return windows_path(base / generate_output_filename())


def validate_folder(path: str | Path) -> tuple[bool, str]:
    """
    Проверяет, что путь существует и является директорией.

    Returns:
        (is_valid, error_message). При ошибке — «Папка не найдена» (критерий приёмки ТЗ).
    """
    try:
        p = windows_path(Path(path)).resolve()
        if not p.exists() or not p.is_dir():
            return False, "Папка не найдена"
        return True, ""
    except (OSError, RuntimeError, ValueError):
        return False, "Папка не найдена"


def validate_photos_per_page(value: str | int) -> tuple[bool, int | None, str]:
    """
    Проверяет количество фото на страницу.

    Returns:
        (is_valid, value_or_none, error_message)
    """
    try:
        n = int(value)
        if PHOTOS_PER_PAGE_MIN <= n <= PHOTOS_PER_PAGE_MAX:
            return True, n, ""
        return False, None, f"Введите число от {PHOTOS_PER_PAGE_MIN} до {PHOTOS_PER_PAGE_MAX}"
    except (ValueError, TypeError):
        return False, None, "Введите целое число"


def parse_photo_selection(value: str, count: int) -> list[int]:
    """Разбирает номера и диапазоны, возвращает уникальные номера по порядку."""
    selected: set[int] = set()
    for token in value.split(","):
        match = _SELECTION_TOKEN_RE.fullmatch(token.strip())
        if match is None:
            raise ValueError("Введите номера через запятую, например 1–3, 7.")
        start = int(match[1])
        end = int(match[2] or match[1])
        if not 1 <= start <= end <= count:
            raise ValueError(f"Используйте номера от 1 до {count} и диапазоны по возрастанию.")
        selected.update(range(start, end + 1))
    return sorted(selected)


def validate_margin_cm(value: str | float) -> tuple[bool, float | None, str]:
    """
    Проверяет размер отступа в см.

    Returns:
        (is_valid, value_or_none, error_message)
    """
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return True, DEFAULT_MARGIN_CM, ""

    try:
        v = float(value.replace(",", ".") if isinstance(value, str) else value)
        if MARGIN_MIN_CM <= v <= MARGIN_MAX_CM:
            return True, v, ""
        return False, None, f"Введите число от {MARGIN_MIN_CM} до {MARGIN_MAX_CM} см"
    except (ValueError, TypeError):
        return False, None, "Введите число (например, 0.5)"


def create_config(
    folder_path: Path,
    photos_per_page: int,
    margin_cm: float = DEFAULT_MARGIN_CM,
    output_path: Path | None = None,
    *,
    group_by_orientation: bool = True,
    show_captions: bool = False,
    caption_type: str = "number",
    chronological: bool = False,
    page_orientation: str = "free",
) -> DocumentConfig:
    """
    Создаёт конфигурацию документа.
    output_path: каталог для сохранения или полный путь к .docx; если None — сохраняем в папке с фото.
    """
    folder_path = windows_path(folder_path).resolve()
    out = windows_path(output_path).resolve() if output_path is not None else folder_path
    return DocumentConfig(
        folder_path=folder_path,
        photos_per_page=photos_per_page,
        margin_cm=margin_cm,
        output_path=out,
        group_by_orientation=group_by_orientation,
        show_captions=show_captions,
        caption_type=caption_type,
        chronological=chronological,
        page_orientation=page_orientation,
    )
