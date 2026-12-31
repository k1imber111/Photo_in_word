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
_DATE_SEPARATOR = r"[-._:–—\s]+"
_DATE_TOKEN = re.compile(
    rf"(?<!\d)(?=(?P<token>[0-9]{{14}}|[0-9]{{8}}|"
    rf"[0-9]{{1,4}}{_DATE_SEPARATOR}[0-9]{{1,4}}{_DATE_SEPARATOR}[0-9]{{1,4}})(?!\d))"
)
_SPLIT_DATE = re.compile(f"({_DATE_SEPARATOR})")
_FILENAME_TIME = re.compile(_TIME + r"(?!\d)")


def folder_date(value: str) -> date | None:
    if _FOLDER.fullmatch(value):
        day, month, year = (int(part) for part in value.split("."))
        try:
            return date(year, month, day)
        except ValueError:
            pass
    return None


def _read_exif_stamp(value: object) -> CaptureStamp | None:
    if isinstance(value, bytes):
        value = value.decode("ascii", errors="replace")
    if not isinstance(value, str):
        return None
    value = value.strip(" \x00")
    for pattern in _PATTERNS:
        match = pattern.fullmatch(value)
        if match is not None:
            try:
                day = date(int(match["year"]), int(match["month"]), int(match["day"]))
            except ValueError:
                continue
            return day, _read_time(match)
    return None


def _read_time(match: re.Match[str] | None) -> time | None:
    if match is not None and match["hour"]:
        try:
            return time(int(match["hour"]), int(match["minute"]), int(match["second"]))
        except ValueError:
            pass
    return None


def _date_from_parts(parts: tuple[str, str, str]) -> tuple[date, bool] | None:
    for year_index in (0, 2, 1):
        year = parts[year_index]
        if len(year) != 4 or year[0] not in "12":
            continue
        first, second = (part for index, part in enumerate(parts) if index != year_index)
        if max(len(first), len(second)) > 2:
            continue
        month, day = (first, second) if year_index == 0 else (second, first)
        for m, d in ((month, day), (day, month)):
            try:
                return date(int(year), int(m), int(d)), year_index != 1
            except ValueError:
                continue
    return None


def _filename_stamp(stem: str) -> CaptureStamp | None:
    candidates: list[tuple[bool, bool, int, int, date, time | None]] = []
    for match in _DATE_TOKEN.finditer(stem):
        start, end = match.span("token")
        token = match["token"]
        if token.isdecimal():
            digits = token[:8]
            layouts = (
                (digits[:4], digits[4:6], digits[6:]),
                (digits[:2], digits[2:4], digits[4:]),
                (digits[:2], digits[2:6], digits[6:]),
            )
            clock = _FILENAME_TIME.match(" " + token[8:]) if len(token) == 14 else None
            uniform = True
        else:
            first, left, second, right, third = _SPLIT_DATE.split(token)
            layouts = ((first, second, third),)
            clock = None
            uniform = left == right
        readings = [result for parts in layouts if (result := _date_from_parts(parts)) is not None]
        if readings:
            # Например, 03202617 может дать 2617 или 2026. Предпочитаем XX–XXI век.
            day, year_at_edge = min(readings, key=lambda result: not 1900 <= result[0].year < 2100)
            stamp_time = _read_time(clock if clock is not None else _FILENAME_TIME.match(stem, end))
            candidates.append((not year_at_edge, not uniform, start, end, day, stamp_time))

    # ponytail: попарно сравниваем совпадения только в коротком имени файла.
    # Для длинного текста понадобился бы проход по отсортированным интервалам.
    spans: list[tuple[int, int]] = []
    days: set[date] = set()
    times: set[time] = set()
    for _, _, start, end, day, stamp_time in sorted(candidates, key=lambda candidate: candidate[:4]):
        if any(start < stop and end > begin for begin, stop in spans):
            continue
        spans.append((start, end))
        days.add(day)
        if stamp_time is not None:
            times.add(stamp_time)
    if len(days) != 1:
        return None
    return days.pop(), times.pop() if len(times) == 1 else None


def capture_stamp(source: Image.Image, filename: str) -> CaptureStamp | None:
    """Приоритет у EXIF даты съёмки, затем даты оцифровки и даты в имени."""
    try:
        exif = source.getexif()
        details = exif.get_ifd(34665)
        for tag in (36867, 36868):
            stamp = _read_exif_stamp(details.get(tag)) or _read_exif_stamp(exif.get(tag))
            if stamp is not None:
                return stamp
    except (OSError, ValueError, TypeError, SyntaxError, OverflowError, struct.error):
        # Повреждённые метаданные не мешают распознать дату в имени.
        pass
    return _filename_stamp(Path(filename).stem)
