"""Utilitas bersama penulisan berkas Excel Hifa.

Sel teks yang diawali karakter pemicu formula dinetralkan agar berkas ekspor
tidak dapat mengeksekusi formula saat dibuka di aplikasi spreadsheet.
"""

from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
HEADER_FILL = PatternFill("solid", fgColor="42654A")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def sanitize_excel_text(value):
    """Bersihkan karakter kontrol dan netralkan teks yang tampak seperti formula."""
    text = "" if value is None else str(value)
    text = "".join(
        character
        for character in text
        if character in "\t\n\r" or ord(character) >= 32
    )
    if text.lstrip().startswith(FORMULA_PREFIXES):
        return "'" + text
    return text


def append_styled_header(sheet, headers):
    """Tulis baris header berwarna, bekukan baris pertama, dan aktifkan autofilter."""
    sheet.append(list(headers))
    for cell in sheet[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
    sheet.freeze_panes = "A2"
    return sheet


def set_column_widths(sheet, widths):
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def set_auto_filter(sheet, column_count, row_count):
    last_column = get_column_letter(column_count)
    sheet.auto_filter.ref = f"A1:{last_column}{max(1, row_count)}"
