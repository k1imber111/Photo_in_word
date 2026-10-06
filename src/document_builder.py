"""Создание Word-документа с фотографиями."""

from io import BytesIO
from pathlib import Path

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Mm, Pt

from .config import DocumentConfig
from .image_loader import Photo
from .utils import (
    add_page_number_field,
    calculate_image_size,
    choose_layout,
    set_cell_margins,
    set_table_borders_none,
    set_table_column_widths,
)

__all__ = ["PhotoDocumentBuilder"]

A4_WIDTH_MM = 210
A4_HEIGHT_MM = 297
PAGE_MARGIN_MM = 10  # поля страницы (1 cm с каждой стороны)
TABLE_HEIGHT_BUFFER_CM = 0.3  # запас под служебные абзацы после таблицы
IMAGE_SLACK_CM = 0.05  # запас на округление, чтобы фото не упиралось в край ячейки
FOOTER_FONT_PT = 10


class PhotoDocumentBuilder:
    """Создаёт Word-документ с фотографиями в сетке."""

    def __init__(self, config: DocumentConfig):
        self.config = config
        self.document = Document()
        self._page_count = 0
        self._setup_normal_style()

    def _setup_normal_style(self) -> None:
        """
        Сжимает стиль Normal до минимума.

        Шаблон python-docx задаёт интервал 1.15 и отступ 10 pt после абзаца. Интервал
        растягивает строку с картинкой на 15%, а служебный абзац после таблицы
        не помещается на лист. Стиль наследуют все абзацы, поэтому правим его один раз.
        """
        normal = self.document.styles["Normal"]
        normal.font.size = Pt(1)
        normal.paragraph_format.space_before = Pt(0)
        normal.paragraph_format.space_after = Pt(0)
        normal.paragraph_format.line_spacing = 1

    def _setup_section(self, section, is_landscape: bool) -> None:
        """Настраивает секцию с нужной ориентацией страницы."""
        if is_landscape:
            section.page_width = Mm(A4_HEIGHT_MM)   # 297 mm
            section.page_height = Mm(A4_WIDTH_MM)    # 210 mm
            section.orientation = WD_ORIENT.LANDSCAPE
        else:
            section.page_width = Mm(A4_WIDTH_MM)     # 210 mm
            section.page_height = Mm(A4_HEIGHT_MM)   # 297 mm
            section.orientation = WD_ORIENT.PORTRAIT

        margin = Mm(PAGE_MARGIN_MM)
        section.left_margin = margin
        section.right_margin = margin
        section.top_margin = margin
        section.bottom_margin = margin
        # Footer must stay within the bottom margin, otherwise it eats into content area
        section.footer_distance = Mm(PAGE_MARGIN_MM // 2)
        section.header_distance = Mm(PAGE_MARGIN_MM // 2)

    def _add_page_number_footer(self, section) -> None:
        """Добавляет нумерацию страниц в футер (по центру)."""
        footer = section.footer
        footer.is_linked_to_previous = False
        paragraph = footer.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = paragraph.add_run()
        run.font.size = Pt(FOOTER_FONT_PT)
        add_page_number_field(run, "PAGE")

    def add_page_with_photos(self, photos: list[Photo]) -> None:
        """
        Добавляет страницу с фотографиями в сетке.

        Ориентацию листа и сетку выбирает choose_layout — вариант с самыми крупными фото.
        Размеры изображений рассчитываются с сохранением пропорций (contain).
        """
        if not photos:
            return

        gap_cm = self.config.margin_cm
        short_cm = (A4_WIDTH_MM - 2 * PAGE_MARGIN_MM) / 10
        long_cm = (A4_HEIGHT_MM - 2 * PAGE_MARGIN_MM) / 10
        # Кандидаты: книжный и альбомный лист (область контента минус запас по высоте)
        pages = [
            (short_cm, long_cm - TABLE_HEIGHT_BUFFER_CM),
            (long_cm, short_cm - TABLE_HEIGHT_BUFFER_CM),
        ]
        page_index, rows, cols = choose_layout(
            [photo.width / photo.height for photo in photos], pages, gap_cm
        )
        content_width_cm, content_height_cm = pages[page_index]

        if self._page_count == 0:
            section = self.document.sections[0]
            # Футер задаём один раз: следующие секции наследуют его от первой
            self._add_page_number_footer(section)
        else:
            section = self.document.add_section(WD_SECTION.NEW_PAGE)
        self._setup_section(section, is_landscape=page_index == 1)

        cell_width_cm = content_width_cm / cols
        cell_height_cm = content_height_cm / rows
        available_width_cm = cell_width_cm - gap_cm - IMAGE_SLACK_CM
        available_height_cm = cell_height_cm - gap_cm - IMAGE_SLACK_CM
        if available_width_cm <= 0 or available_height_cm <= 0:
            raise ValueError(
                f"Отступ {gap_cm} см слишком велик: {len(photos)} фото не помещаются на лист"
            )

        # Колонок вдвое больше, чем фото в ряду: пары полуячеек сливаются в ячейку,
        # а неполный ряд сдвигается на целое число полуячеек и встаёт по центру.
        table = self.document.add_table(rows=rows, cols=cols * 2)
        table.autofit = False
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        set_table_borders_none(table)
        set_table_column_widths(table, content_width_cm, [cell_width_cm / 2] * (cols * 2))

        for row in table.rows:
            row.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
            row.height = Cm(cell_height_cm)

        for row_index in range(rows):
            row_photos = photos[row_index * cols : (row_index + 1) * cols]
            offset = cols - len(row_photos)
            for i, photo in enumerate(row_photos):
                left = table.cell(row_index, offset + 2 * i)
                cell = left.merge(table.cell(row_index, offset + 2 * i + 1))
                self._fill_cell(cell, photo, available_width_cm, available_height_cm)

        # Word требует абзац после таблицы; в стиле Normal он занимает доли миллиметра
        self.document.add_paragraph()
        self._page_count += 1

    def _fill_cell(self, cell, photo: Photo, max_width_cm: float, max_height_cm: float) -> None:
        """Вставляет фото в ячейку по центру, вписывая в заданные размеры."""
        # Отступы ячейки обнуляем: нижний отступ Word прибавляет к «точной» высоте строки,
        # и таблица перестаёт помещаться на лист. Зазор между фото даёт центрирование:
        # фото меньше ячейки на величину отступа.
        # Порядок важен: схема OOXML требует tcMar раньше vAlign.
        set_cell_margins(cell)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER

        paragraph = cell.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        width_cm, height_cm = calculate_image_size(
            max_width_cm, max_height_cm, photo.width, photo.height
        )
        paragraph.add_run().add_picture(
            BytesIO(photo.data), width=Cm(width_cm), height=Cm(height_cm)
        )

    def save(self, path: Path | str) -> None:
        """Сохраняет документ."""
        self.document.save(str(path))
