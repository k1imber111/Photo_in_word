"""Перемещение снимков внутри общего каталога."""

import os
from datetime import date
from itertools import count
from pathlib import Path

from .config import windows_path


def move_photo(path: Path, day: date) -> Path:
    """Перемещает файл в папку даты, выбирая свободное имя при совпадении."""
    path = windows_path(path)
    folder = windows_path(path.parent / day.strftime("%d.%m.%Y"))
    folder.mkdir(exist_ok=True)
    if folder.is_symlink() or folder.is_junction() or path.is_symlink():
        raise OSError("Перемещение через ссылку или точку подключения пропущено.")

    for number in count(1):
        name = path.name
        if number > 1:
            stem, suffix = path.stem, f" ({number}){path.suffix}"
            if os.name == "nt":
                # Под суффикс надо освободить место в пределах 255 кодовых единиц NTFS.
                budget = 510 - len(suffix.encode("utf-16-le", "surrogatepass"))
                encoded = stem.encode("utf-16-le", "surrogatepass")
                stem = encoded[:budget].decode("utf-16-le", "ignore")
            name = stem + suffix
        target = windows_path(folder / name)
        try:
            if os.name == "nt":
                path.rename(target)  # Windows не разрешает заменять существующий файл через rename.
            else:
                target.hardlink_to(path)
        except FileExistsError:
            continue
        if os.name != "nt":
            path.unlink()  # При отказе записи в каталоге обе ссылки сохранят данные.
        return target
