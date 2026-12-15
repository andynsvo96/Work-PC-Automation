"""Build Excel snapshots of the dashboard's Processing data tables."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.hyperlink import Hyperlink


STOCK_ISSUE_COLUMNS = (
    ("Style", 16), ("Product", 40), ("Affected color", 23), ("Affected sizes", 25),
    ("Solution", 25), ("Suggestion", 40), ("Reachouts", 13), ("Last reached out", 30),
)
COPYRIGHT_COLUMNS = (("Copyright", 40), ("Orders Affected", 18), ("Last Used", 30))
STOCK_ISSUE_DETAIL_COLUMNS = (
    ("Style", 16), ("Affected Color", 23), ("CRM Order", 15), ("Affected Sizes", 25),
    ("Activity", 27), ("Suggestion", 40), ("Recorded", 30),
)
COPYRIGHT_DETAIL_COLUMNS = (
    ("Copyright", 32), ("CRM Order", 15), ("Method", 16), ("Matched Names", 34),
    ("Original Input", 45), ("Completed", 30),
)
COPYRIGHT_METHODS = {"full": "Full Cancel", "partial": "Partial", "reachout": "Reachout"}
HEADER_FILL = PatternFill("solid", fgColor="25344A")
HEADER_FONT = Font(bold=True, color="FFFFFF")
LINK_FONT = Font(color="0563C1", underline="single")
CELL_ALIGNMENT = Alignment(vertical="top", wrap_text=True)


def build_workbook(rows, crm_order_url):
    groups = (
        ((row["style"], row["description"], row["color"], ", ".join(row["sizes"]), row["solution"],
          row["suggestion"], row["reachout_count"], row["last_reached_at"]), _stock_issue_details(row))
        for row in rows
    )
    return _build_workbook(STOCK_ISSUE_COLUMNS, STOCK_ISSUE_DETAIL_COLUMNS, groups, crm_order_url, order_column=3)


def _stock_issue_details(row):
    stock = (row["style"], row["color"])
    by_solution = {}
    for reachout in row["reachouts"]:
        for offer in reachout["details"]:
            solution = offer.get("solution", reachout["solution"])
            by_solution.setdefault(solution, []).append((
                *stock, str(reachout["order_id"]), ", ".join(offer["sizes"]), solution,
                offer["suggestion"], reachout["confirmed_at"],
            ))
    for solution in sorted(by_solution, key=str.casefold):
        yield from by_solution[solution]
    for scan in row["scans"]:
        yield (*stock, str(scan["order_id"]), ", ".join(scan["sizes"]), "CRM Scan", "", scan["scanned_at"])


def build_copyright_workbook(groups, crm_order_url):
    values = (
        ((group["name"], len({run["order_id"] for run in group["runs"]}), group["runs"][0]["completed_at"]),
         _copyright_details(group))
        for group in groups
    )
    return _build_workbook(COPYRIGHT_COLUMNS, COPYRIGHT_DETAIL_COLUMNS, values, crm_order_url, order_column=2)


def _copyright_details(group):
    by_method = {}
    for run in group["runs"]:
        method = COPYRIGHT_METHODS.get(run["method"], run["method"])
        by_method.setdefault(method, []).append((
            group["name"], str(run["order_id"]), method, ", ".join(run["names"]), run["input"], run["completed_at"],
        ))
    for method in sorted(by_method, key=str.casefold):
        yield from by_method[method]


def _build_workbook(summary_columns, detail_columns, groups, crm_order_url, *, order_column):
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Summary"
    details = workbook.create_sheet("Details")
    _format_header(summary, summary_columns)
    _format_header(details, detail_columns)
    next_detail_row = 2
    for summary_row, (summary_values, detail_rows) in enumerate(groups, 2):
        _write_values(summary, summary_row, summary_values)
        first_detail_row = next_detail_row
        for detail_values in detail_rows:
            _write_values(details, next_detail_row, detail_values)
            order_cell = details.cell(next_detail_row, order_column)
            order_url = crm_order_url(order_cell.value)
            if order_url:
                order_cell.hyperlink = order_url
                order_cell.font = LINK_FONT
            next_detail_row += 1
        cell = summary.cell(summary_row, 1)
        if cell.value and next_detail_row > first_detail_row:
            cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'Details'!A{first_detail_row}",
                                       tooltip="Open this entry's details")
            cell.font = LINK_FONT
    for sheet in workbook:
        sheet.auto_filter.ref = sheet.dimensions
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return output


def _format_header(sheet, columns):
    for column, (label, width) in enumerate(columns, 1):
        cell = sheet.cell(1, column, label)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = "A2"


def _write_values(sheet, row, values):
    for column, value in enumerate(values, 1):
        if value == "":
            continue
        if isinstance(value, str):
            value = ILLEGAL_CHARACTERS_RE.sub("", value)
        cell = sheet.cell(row, column, value)
        if isinstance(value, str):
            # Saved names and notes can start with '=' and must stay literal text.
            cell.data_type = "s"
        cell.alignment = CELL_ALIGNMENT
