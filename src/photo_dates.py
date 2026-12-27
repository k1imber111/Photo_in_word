"""Определение даты и времени создания снимка."""

import re
import struct
from datetime import date, time
from pathlib import Path

from PIL import Image

type CaptureStamp = tuple[date, time | None]

_YMD = r"(?P<year>[12][0-9]{3})(?P<sep>[-._:]?)(?P<month>[0-9]{2})(?P=sep)(?P<day>[0-9]{2})"
_DMY = r"(?P<day>[0-9]{2})(?P<sep>[-._])(?P<month>[0-9]{2})(?P=sep)(?P<year>[12][0-9]{3})"
_TIME = r"(?:[Tt _-]+(?P<hour>[0-9]{2})(?P<tsep>[:._-]?)(?P<minute>[0-9]{2})(?P=tsep)(?P<second>[0-9]{2}))?"
_COMPACT = r"(?P<year>[12][0-9]{3})(?P<month>[0-9]{2})(?P<day>[0-9]{2})(?P<hour>[0-9]{2})(?P<minute>[0-9]{2})(?P<second>[0-9]{2})"
_PATTERNS = tuple(
    re.compile(rf"(?<![0-9]){pattern}(?![0-9])")
    for pattern in (_COMPACT, _YMD + _TIME, _DMY + _TIME)
)
_FOLDER = re.compile(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}")


def folder_date(value: str) -> date | None:
    if _FOLDER.fullmatch(value):
        day, month, year = (int(part) for part in value.split("."))
        try:
            return date(year, month, day)
        except ValueError:
            pass
    return None


def _read_stamp(value: object, *, exact: bool = False) -> CaptureStamp | None:
    if isinstance(value, bytes):
        value = value.decode("ascii", errors="replace")
    if not isinstance(value, str):
        return None
    value = value.strip(" \x00")
    days: set[date] = set()
    times: set[time] = set()
    for pattern in _PATTERNS:
        for match in pattern.finditer(value):
            if exact and match.span() != (0, len(value)):
                continue
            try:
                day = date(int(match["year"]), int(match["month"]), int(match["day"]))
            except ValueError:
                continue
            days.add(day)
            if match["hour"]:
                try:
                    times.add(time(int(match["hour"]), int(match["minute"]), int(match["second"])))
                except ValueError:
                    pass
    if len(days) != 1:
        return None
    return days.pop(), times.pop() if len(times) == 1 else None


def capture_stamp(source: Image.Image, filename: str) -> CaptureStamp | None:
    """Приоритет у EXIF даты съёмки, затем даты оцифровки и даты в имени."""
    try:
        exif = source.getexif()
        details = exif.get_ifd(34665)
        for tag in (36867, 36868):
            stamp = _read_stamp(details.get(tag), exact=True) or _read_stamp(exif.get(tag), exact=True)
            if stamp is not None:
                return stamp
    except (OSError, ValueError, TypeError, SyntaxError, OverflowError, struct.error):
        # Повреждённые метаданные не мешают распознать дату в имени.
        pass
    return _read_stamp(Path(filename).stem)
