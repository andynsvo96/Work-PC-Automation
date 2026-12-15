"""Build Excel snapshots of the dashboard's Processing data tables."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


STOCK_ISSUE_COLUMNS = (
    ("Style", 16), ("Product", 40), ("Affected color", 23), ("Affected sizes", 25),
    ("Solution", 25), ("Suggestion", 40), ("Reachouts", 13), ("Last reached out", 30),
)
COPYRIGHT_COLUMNS = (("Copyright", 40), ("Orders Affected", 18), ("Last Used", 30))


def build_workbook(rows):
    values = (
        (row["style"], row["description"], row["color"], ", ".join(row["sizes"]), row["solution"],
         row["suggestion"], row["reachout_count"], row["last_reached_at"])
        for row in rows
    )
    return _build_workbook("Stock Issue Data", STOCK_ISSUE_COLUMNS, values)


def build_copyright_workbook(groups):
    values = (
        (group["name"], len({run["order_id"] for run in group["runs"]}), group["runs"][0]["completed_at"])
        for group in groups
    )
    return _build_workbook("Copyright Data", COPYRIGHT_COLUMNS, values)


def _build_workbook(title, columns, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    for column, (label, width) in enumerate(columns, 1):
        cell = sheet.cell(1, column, label)
        cell.fill = PatternFill("solid", fgColor="25344A")
        cell.font = Font(bold=True, color="FFFFFF")
        sheet.column_dimensions[get_column_letter(column)].width = width
    for index, row in enumerate(rows, 2):
        for column, value in enumerate(row, 1):
            if value == "":
                continue
            cell = sheet.cell(index, column, value)
            if isinstance(value, str):
                # CRM-supplied text can start with '=' and must stay text in Excel.
                cell.data_type = "s"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output
