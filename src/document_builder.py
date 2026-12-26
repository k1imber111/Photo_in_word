"""Создание Word-документа с фотографиями."""

import os
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_ALIGN_VERTICAL, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.shared import Cm, Mm, Pt
from docx.table import _Cell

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

__all__ = ["LayoutError", "PhotoDocumentBuilder"]

A4_WIDTH_MM = 210
A4_HEIGHT_MM = 297
PAGE_MARGIN_MM = 10  # поля страницы (1 cm с каждой стороны)
TABLE_HEIGHT_BUFFER_CM = 0.3  # запас под служебные абзацы после таблицы
IMAGE_SLACK_CM = 0.05  # запас на округление, чтобы фото не упиралось в край ячейки
FONT_NAME = "Trebuchet MS"
TEXT_FONT_PT = 12
HEADING_LINE_PT = 16
HEADING_AFTER_PT = 6
CAPTION_LINE_PT = 14
CAPTION_AFTER_PT = 2
CAPTION_RESERVE_CM = Pt(2 * CAPTION_LINE_PT + CAPTION_AFTER_PT).cm
SECTION_INDENT_CM = 1.12


class LayoutError(ValueError):
    """Запрошенная сетка не помещается на странице."""


class PhotoDocumentBuilder:
    """Создаёт Word-документ с фотографиями в сетке."""

    def __init__(self, config: DocumentConfig):
        self.config = config
        self.document = Document()
        self._page_count = 0
        self._photo_count = 0
        self._setup_styles()

    def _setup_styles(self) -> None:
        styles = self.document.styles
        normal = styles["Normal"]
        normal.font.name = FONT_NAME
        normal.font.size = Pt(TEXT_FONT_PT)
        normal.paragraph_format.space_before = Pt(0)
        normal.paragraph_format.space_after = Pt(0)
        normal.paragraph_format.line_spacing = 1

        # Компактный стиль сохраняет высоту встроенного снимка и абзаца после таблицы.
        self._compact = styles.add_style("Фотоотчёт — разметка", WD_STYLE_TYPE.PARAGRAPH)
        self._compact.base_style = normal
        self._compact.font.size = Pt(1)

        self._title = styles.add_style("Название фотоотчёта", WD_STYLE_TYPE.PARAGRAPH)
        self._section_title = styles.add_style("Название раздела", WD_STYLE_TYPE.PARAGRAPH)
        for heading in (self._title, self._section_title):
            heading.base_style = normal
            heading.next_paragraph_style = normal
            spacing = heading.paragraph_format
            spacing.space_after = Pt(HEADING_AFTER_PT)
            spacing.line_spacing = Pt(HEADING_LINE_PT)
            spacing.keep_with_next = True
            spacing.keep_together = True
        self._title.font.bold = True
        self._title.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        self._section_title.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
        self._section_title.paragraph_format.first_line_indent = Cm(SECTION_INDENT_CM)

        self._caption = styles.add_style("Подпись к фото", WD_STYLE_TYPE.PARAGRAPH)
        self._caption.base_style = normal
        self._caption.font.size = Pt(11)
        self._caption.paragraph_format.space_after = Pt(CAPTION_AFTER_PT)
        self._caption.paragraph_format.line_spacing = Pt(CAPTION_LINE_PT)
        self._caption.paragraph_format.keep_with_next = True
        self._caption.paragraph_format.keep_together = True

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
        run.font.size = Pt(10 if self.config.group_by_orientation else TEXT_FONT_PT)
        add_page_number_field(run, "PAGE")

    def add_page_with_photos(
        self, photos: list[Photo], *, title: str = "", section_title: str = "",
    ) -> None:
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
        headings = [(label, style) for label, style in (
            (title, self._title), (section_title, self._section_title)
        ) if label]
        # ponytail: запас на две строки каждого заголовка и короткое пояснение.
        # Для более длинного текста Word переносит ряды, а не обрезает их.
        text_height_cm = Pt(
            len(headings) * (2 * HEADING_LINE_PT + HEADING_AFTER_PT)
            + (2 * HEADING_LINE_PT if headings else 0)
        ).cm
        caption_height_cm = CAPTION_RESERVE_CM if self.config.show_captions else 0
        buffer_cm = TABLE_HEIGHT_BUFFER_CM + text_height_cm
        pages = [
            (short_cm, long_cm - buffer_cm),
            (long_cm, short_cm - buffer_cm),
        ]
        page_index, rows, cols = choose_layout(
            [photo.width / photo.height for photo in photos], pages, gap_cm, caption_height_cm
        )
        content_width_cm, content_height_cm = pages[page_index]

        if self._page_count == 0:
            section = self.document.sections[0]
            # Футер задаём один раз: следующие секции наследуют его от первой
            self._add_page_number_footer(section)
        else:
            section = self.document.add_section(WD_SECTION.NEW_PAGE)
            self.document.paragraphs[-1].style = self._compact
        self._setup_section(section, is_landscape=page_index == 1)

        cell_width_cm = content_width_cm / cols
        cell_height_cm = content_height_cm / rows
        available_width_cm = cell_width_cm - gap_cm - IMAGE_SLACK_CM
        available_height_cm = cell_height_cm - gap_cm - IMAGE_SLACK_CM - caption_height_cm
        if available_width_cm <= 0 or available_height_cm <= 0:
            raise LayoutError(
                f"Отступ {gap_cm} см слишком велик: {len(photos)} фото не помещаются на лист"
            )

        for label, style in headings:
            self.document.add_paragraph(label, style=style)

        # Колонок вдвое больше, чем фото в ряду: пары полуячеек сливаются в ячейку,
        # а неполный ряд сдвигается на целое число полуячеек и встаёт по центру.
        table = self.document.add_table(rows=rows, cols=cols * 2)
        table.autofit = False
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        set_table_borders_none(table)
        set_table_column_widths(table, content_width_cm, [cell_width_cm / 2] * (cols * 2))

        for row in table.rows:
            if self.config.group_by_orientation:
                row.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY
            else:
                row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
                row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            row.height = Cm(cell_height_cm)
            for cell in row.cells:
                cell.paragraphs[0].style = self._compact

        for row_index in range(rows):
            row_photos = photos[row_index * cols : (row_index + 1) * cols]
            offset = cols - len(row_photos)
            for i, photo in enumerate(row_photos):
                left = table.cell(row_index, offset + 2 * i)
                cell = left.merge(table.cell(row_index, offset + 2 * i + 1))
                self._fill_cell(cell, photo, cell_width_cm, available_width_cm, available_height_cm)

        self.document.add_paragraph(style=self._compact)
        self._page_count += 1

    def _fill_cell(
        self, cell: _Cell, photo: Photo, cell_width_cm: float, max_width_cm: float, max_height_cm: float,
    ) -> None:
        """Вписывает фото в ячейку и ставит подпись над его левым краем."""
        # Отступы ячейки обнуляем: нижний отступ Word прибавляет к «точной» высоте строки,
        # и таблица перестаёт помещаться на лист. Зазор между фото даёт центрирование:
        # фото меньше ячейки на величину отступа.
        # Порядок важен: схема OOXML требует tcMar раньше vAlign.
        set_cell_margins(cell)
        cell.vertical_alignment = (
            WD_ALIGN_VERTICAL.CENTER if self.config.group_by_orientation else WD_ALIGN_VERTICAL.TOP
        )

        paragraph = cell.paragraphs[0]
        width_cm, height_cm = calculate_image_size(
            max_width_cm, max_height_cm, photo.width, photo.height
        )
        self._photo_count += 1
        if self.config.show_captions:
            paragraph.style = self._caption
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
            paragraph.paragraph_format.left_indent = Cm((cell_width_cm - width_cm) / 2)
            paragraph.add_run(f"Фото {self._photo_count}")
            paragraph = cell.add_paragraph(style=self._compact)
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.add_run().add_picture(
            BytesIO(photo.data), width=Cm(width_cm), height=Cm(height_cm)
        )

    def save(self, path: Path | str, *, overwrite: bool = True) -> None:
        """Сохраняет готовый документ, не оставляя частично записанный файл."""
        target = Path(path)
        with TemporaryDirectory(dir=target.parent, prefix=".photo-report-") as directory:
            draft = Path(directory) / "report.docx"
            self.document.save(str(draft))
            if overwrite:
                draft.replace(target)
            elif os.name == "nt":
                draft.rename(target)
            else:
                os.link(draft, target)
