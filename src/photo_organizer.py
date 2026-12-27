"""Перемещение снимков внутри общего каталога."""

import os
from datetime import date
from itertools import count
from pathlib import Path


def move_photo(path: Path, day: date) -> Path:
    """Перемещает файл в папку даты, выбирая свободное имя при совпадении."""
    folder = path.parent / day.strftime("%d.%m.%Y")
    folder.mkdir(exist_ok=True)
    if folder.is_symlink() or folder.is_junction() or path.is_symlink():
        raise OSError("Перемещение через ссылку или точку подключения пропущено.")

    for number in count(1):
        target = folder / (path.name if number == 1 else f"{path.stem} ({number}){path.suffix}")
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
