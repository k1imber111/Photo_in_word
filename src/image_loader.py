"""Загрузка и подготовка изображений из папки."""

import logging
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "Photo",
    "group_images_by_orientation",
    "list_image_paths",
    "list_photo_folders",
    "load_images",
    "load_images_from_folder",
    "load_photo",
]

SUPPORTED_EXTENSIONS = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".bmp",
    ".tiff",
    ".tif",
    ".webp",
    ".heic",
    ".heif",
)

# Длинная сторона фото в документе: 2000 px на листе A4 — около 180 dpi
MAX_SIDE_PX = 2000
JPEG_QUALITY = 88

# Регистрация pillow-heif для поддержки HEIC (iPhone)
try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIC_SUPPORTED = True
except ImportError:
    HEIC_SUPPORTED = False

logger = logging.getLogger(__name__)


@dataclass
class Photo:
    """Фото, готовое к вставке: JPEG в памяти и размеры с учётом EXIF-поворота."""

    name: str
    data: bytes
    width: int
    height: int


def _natural_sort_key(path: Path) -> tuple[tuple[str | int, ...], str]:
    """Ключ для естественной сортировки (IMG_1, IMG_2, IMG_10)."""
    parts = re.split(r"(\d+)", path.name.lower())
    return tuple(int(part) if part.isdecimal() else part for part in parts), path.name


def load_photo(path: Path) -> Photo | None:
    """
    Читает изображение и готовит его к вставке в Word.

    Применяет EXIF-поворот, уменьшает до MAX_SIDE_PX по длинной стороне и
    перекодирует в JPEG (python-docx не умеет вставлять WebP и HEIC).

    Returns:
        Photo или None, если файл повреждён.
    """
    try:
        with Image.open(path) as source:
            img = ImageOps.exif_transpose(source)
            img.thumbnail((MAX_SIDE_PX, MAX_SIDE_PX))
            if img.mode != "RGB":
                # Прозрачность кладём на белый фон: JPEG её не хранит
                rgba = img.convert("RGBA")
                img = Image.new("RGB", rgba.size, "white")
                img.paste(rgba, mask=rgba.getchannel("A"))
            buffer = BytesIO()
            img.save(buffer, "JPEG", quality=JPEG_QUALITY)
            return Photo(path.name, buffer.getvalue(), img.width, img.height)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        logger.debug("Ошибка при чтении %s: %s", path.name, e)
        return None


def list_photo_folders(root: Path) -> list[Path]:
    """Возвращает непосредственные подпапки в естественном порядке имён."""
    return sorted(
        (path for path in root.iterdir() if path.is_dir()),
        key=_natural_sort_key,
    )


def list_image_paths(folder_path: str | Path) -> list[Path]:
    """Возвращает поддерживаемые файлы в естественном порядке имён."""
    folder = Path(folder_path).resolve()
    if not folder.is_dir():
        return []

    return sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS),
        key=_natural_sort_key,
    )


def load_images_from_folder(folder_path: str | Path) -> list[Photo]:
    """Загружает все пригодные фотографии из папки."""
    return load_images(list_image_paths(folder_path))


def load_images(paths: list[Path]) -> list[Photo]:
    """Загружает выбранные файлы в заданном порядке с пропуском повреждённых."""
    # ponytail: все JPEG держатся в памяти (~0,3 МБ на фото), python-docx всё равно
    # хранит их до save(). При десятках тысяч фото — писать документ частями.
    result: list[Photo] = []
    for path in paths:
        if path.suffix.lower() in (".heic", ".heif") and not HEIC_SUPPORTED:
            logger.warning("Пропуск %s: для HEIC установите pillow-heif", path.name)
            continue

        photo = load_photo(path)
        if photo is not None:
            result.append(photo)
        else:
            logger.warning("Пропуск повреждённого файла: %s", path.name)

    return result


def group_images_by_orientation(photos: list[Photo]) -> tuple[list[Photo], list[Photo]]:
    """
    Группирует фото по ориентации (ТЗ): книжная (portrait) — высота ≥ ширины;
    альбомная (landscape) — ширина > высоты. Квадрат считается portrait.

    Returns:
        (portrait, landscape)
    """
    portrait = [p for p in photos if p.height >= p.width]
    landscape = [p for p in photos if p.width > p.height]
    return portrait, landscape
