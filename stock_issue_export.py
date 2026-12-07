"""Build an Excel snapshot of the dashboard's Stock Issue Data table."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


COLUMNS = (
    ("Style", "style", 16), ("Product", "description", 40), ("Affected color", "color", 23),
    ("Affected sizes", "sizes", 25), ("Solution", "solution", 25), ("Suggestion", "suggestion", 40),
    ("Reachouts", "reachout_count", 13), ("Last reached out", "last_reached_at", 30),
)


def build_workbook(rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Stock Issue Data"
    for column, (label, _, width) in enumerate(COLUMNS, 1):
        cell = sheet.cell(1, column, label)
        cell.fill = PatternFill("solid", fgColor="25344A")
        cell.font = Font(bold=True, color="FFFFFF")
        sheet.column_dimensions[get_column_letter(column)].width = width
    for index, row in enumerate(rows, 2):
        for column, (_, key, _) in enumerate(COLUMNS, 1):
            value = ", ".join(row[key]) if key == "sizes" else row[key]
            if value == "":
                continue
            cell = sheet.cell(index, column, value)
            if isinstance(value, str):
                # CRM-supplied text can start with '=' and must stay text in Excel.
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:H{sheet.max_row}"
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output
