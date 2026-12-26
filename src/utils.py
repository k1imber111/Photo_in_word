"""Вспомогательные функции для расчёта размеров и сетки."""

from math import ceil

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

__all__ = [
    "add_page_number_field",
    "calculate_image_size",
    "choose_layout",
    "cm_to_dxa",
    "set_cell_margins",
    "set_table_borders_none",
    "set_table_column_widths",
]


def choose_layout(
    ratios: list[float],
    pages: list[tuple[float, float]],
    gap_cm: float,
    caption_height_cm: float = 0,
) -> tuple[int, int, int]:
    """
    Подбирает лист и сетку, при которых фото получаются крупнее всего.

    Перебирает все листы из pages и все сетки, куда помещаются фото, и считает
    суммарную площадь фото, вписанных в ячейки. При равенстве побеждает первый вариант.

    Args:
        ratios: соотношения сторон фото (ширина / высота)
        pages: размеры области контента листов-кандидатов (width_cm, height_cm)
        gap_cm: отступ между фото в см
        caption_height_cm: запас высоты под подпись в каждом ряду

    Returns:
        (индекс листа в pages, rows, cols)
    """
    count = len(ratios)
    best = (0, 1, max(count, 1))
    best_area = -1.0
    for page_index, (page_width, page_height) in enumerate(pages):
        for cols in range(1, count + 1):
            rows = ceil(count / cols)
            cell_width = page_width / cols - gap_cm
            cell_height = page_height / rows - gap_cm - caption_height_cm
            if cell_width <= 0 or cell_height <= 0:
                continue
            area = 0.0
            for ratio in ratios:
                width, height = calculate_image_size(cell_width, cell_height, ratio, 1)
                area += width * height
            if area > best_area:
                best_area = area
                best = (page_index, rows, cols)
    return best


def calculate_image_size(
    cell_width_cm: float,
    cell_height_cm: float,
    img_width: float,
    img_height: float,
) -> tuple[float, float]:
    """
    Вычисляет размер изображения в см с сохранением пропорций (fit inside).

    Returns:
        (width_cm, height_cm)
    """
    if img_width <= 0 or img_height <= 0:
        return cell_width_cm, cell_height_cm

    img_ratio = img_width / img_height
    cell_ratio = cell_width_cm / cell_height_cm

    if img_ratio > cell_ratio:
        # Изображение шире — ограничиваем по ширине
        width_cm = cell_width_cm
        height_cm = cell_width_cm / img_ratio
    else:
        # Изображение выше — ограничиваем по высоте
        height_cm = cell_height_cm
        width_cm = cell_height_cm * img_ratio

    return width_cm, height_cm


def cm_to_dxa(cm: float) -> int:
    """Конвертирует см в dxa (twentieths of a point, 1/1440 inch)."""
    # 1 cm = 1/2.54 inch, 1 inch = 1440 dxa
    return int(cm / 2.54 * 1440)


def set_cell_margins(cell, top: float = 0, start: float = 0, bottom: float = 0, end: float = 0):
    """
    Устанавливает отступы ячейки таблицы.

    Args:
        cell: ячейка python-docx
        top, start, bottom, end: отступы в см
    """
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")

    # Теги left/right, а не start/end: их понимают и Word 2007, и LibreOffice.
    # Нулевой отступ пишем явно, иначе Word подставит свои 0,19 см из стиля таблицы.
    for margin_name, value in [("top", top), ("left", start), ("bottom", bottom), ("right", end)]:
        node = OxmlElement(f"w:{margin_name}")
        node.set(qn("w:w"), str(cm_to_dxa(value)))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)

    tc_pr.append(tc_mar)


def set_table_borders_none(table) -> None:
    """
    Убирает границы таблицы (невидимая таблица по ТЗ).
    Устанавливает границы каждой ячейки (tcBorders) в nil через OOXML.
    """
    for row in table.rows:
        for cell in row.cells:
            tc = cell._tc
            tc_pr = tc.get_or_add_tcPr()
            tc_borders = OxmlElement("w:tcBorders")
            for side in ("top", "left", "bottom", "right"):
                node = OxmlElement(f"w:{side}")
                node.set(qn("w:val"), "nil")
                tc_borders.append(node)
            tc_pr.append(tc_borders)


def set_table_column_widths(table, total_width_cm: float, col_widths: list[float]) -> None:
    """
    Устанавливает общую ширину таблицы и ширины колонок через OOXML.

    Args:
        table: объект таблицы python-docx
        total_width_cm: общая ширина таблицы в см
        col_widths: список ширин колонок в см
    """
    from docx.shared import Cm

    tbl = table._tbl
    tbl_pr_elements = tbl.findall(qn("w:tblPr"))
    if tbl_pr_elements:
        tbl_pr = tbl_pr_elements[0]
    else:
        tbl_pr = OxmlElement("w:tblPr")
        tbl.insert(0, tbl_pr)

    for el in tbl_pr.findall(qn("w:tblW")):
        tbl_pr.remove(el)

    tbl_w = OxmlElement("w:tblW")
    tbl_w.set(qn("w:w"), str(cm_to_dxa(total_width_cm)))
    tbl_w.set(qn("w:type"), "dxa")
    tbl_pr.append(tbl_w)

    for i, width_cm in enumerate(col_widths):
        if i < len(table.columns):
            table.columns[i].width = Cm(width_cm)


def add_page_number_field(run, field_code: str = "PAGE"):
    """Добавляет поле (PAGE) в run для нумерации страниц."""
    fld_char1 = OxmlElement("w:fldChar")
    fld_char1.set(qn("w:fldCharType"), "begin")

    instr_text = OxmlElement("w:instrText")
    instr_text.set(qn("xml:space"), "preserve")
    instr_text.text = field_code

    fld_char2 = OxmlElement("w:fldChar")
    fld_char2.set(qn("w:fldCharType"), "separate")

    fld_char3 = OxmlElement("w:fldChar")
    fld_char3.set(qn("w:fldCharType"), "end")

    r_element = run._r
    r_element.append(fld_char1)
    r_element.append(instr_text)
    r_element.append(fld_char2)
    r_element.append(fld_char3)
