"""
Export timetable entries to Excel in the format:
- Grouped by time slot (yellow section headers)
- Columns: row# | Unit code | Unit title | Venue | Lecturer Name
- Filtered by day
"""
import json
import re
import sys
import openpyxl
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter


YELLOW_FILL = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
HEADER_FILL = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
THIN_BORDER = Border(
    left=Side(style="thin"),
    right=Side(style="thin"),
    top=Side(style="thin"),
    bottom=Side(style="thin"),
)

COLS = {
    "A": ("#", 6),
    "B": ("Unit code", 16),
    "C": ("Unit title", 48),
    "D": ("Venue", 16),
    "E": ("Lecturer Name", 24),
}


def apply_border(cell):
    cell.border = THIN_BORDER


def write_header_row(ws, row_num):
    """Write the column header row (Unit code, Unit title, Venue, Lecturer Name)."""
    headers = ["#", "Unit code", "Unit title", "Venue", "Lecturer Name"]
    for col_idx, (col_letter, (col_name, col_width)) in enumerate(COLS.items(), start=1):
        cell = ws.cell(row=row_num, column=col_idx, value=col_name)
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        apply_border(cell)


def write_timeslot_header(ws, row_num, time_slot, num_cols):
    """Write a yellow time slot section header spanning all columns."""
    cell = ws.cell(row=row_num, column=1, value=time_slot)
    cell.fill = YELLOW_FILL
    cell.font = Font(bold=True)
    cell.alignment = Alignment(horizontal="left", vertical="center")
    apply_border(cell)
    # Fill remaining columns with yellow
    for col in range(2, num_cols + 1):
        c = ws.cell(row=row_num, column=col)
        c.fill = YELLOW_FILL
        apply_border(c)
    if num_cols > 1:
        ws.merge_cells(start_row=row_num, start_column=1, end_row=row_num, end_column=num_cols)


def slot_start_minutes(slot: str) -> int:
    """Convert 'H:MMAM' or 'H.MMAM' to minutes since midnight for correct AM/PM ordering."""
    import re as _re
    m = _re.match(r'(\d{1,2})[.:](\d{2})\s*(AM|PM)', slot.strip(), _re.IGNORECASE)
    if not m:
        return 0
    h, mn, period = int(m.group(1)), int(m.group(2)), m.group(3).upper()
    if period == "PM" and h != 12:
        h += 12
    if period == "AM" and h == 12:
        h = 0
    return h * 60 + mn


def export(entries_json, filter_val, output_path):
    entries = json.loads(entries_json)

    # Filter by specific date label (if present) or by day name
    def entry_matches(e):
        date = e.get("date", "")
        if date:
            return date.lower() == filter_val.lower()
        return e.get("day", "").lower() == filter_val.lower()

    day_entries = [e for e in entries if entry_matches(e)]

    # Group by time slot, then sort slots by actual start time (not string sort)
    by_slot: dict = {}
    for e in day_entries:
        slot = e["timeSlot"]
        by_slot.setdefault(slot, []).append(e)

    # Sort slots by start time: 8:30AM → 11:30AM → 2:30PM → 5:30PM
    slot_order = sorted(by_slot.keys(), key=lambda s: slot_start_minutes(s.split("-")[0]))

    # Within each slot: normal entries first (by page order), PRACT entries last
    for slot in slot_order:
        by_slot[slot].sort(key=lambda e: (
            1 if e.get("unitCode") == "PRACT" else 0,
            e.get("pageNumber", 0),
        ))

    wb = openpyxl.Workbook()
    ws = wb.active
    # Excel sheet names cannot contain: / \ * ? : [ ]
    safe_title = re.sub(r'[\/\\*?\:\[\]]', '-', filter_val)[:28]
    ws.title = f"{safe_title} Timetable"

    # Set column widths
    for col_idx, (col_letter, (col_name, col_width)) in enumerate(COLS.items(), start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = col_width

    # Freeze first row after column headers
    num_cols = len(COLS)
    current_row = 1

    # Write column header row once at the top
    write_header_row(ws, current_row)
    ws.row_dimensions[current_row].height = 20
    current_row += 1

    # Write each time slot group
    for slot in slot_order:
        slot_entries = by_slot[slot]

        # Yellow time slot header
        write_timeslot_header(ws, current_row, slot, num_cols)
        ws.row_dimensions[current_row].height = 18
        current_row += 1

        # Data rows
        for row_num, entry in enumerate(slot_entries, start=1):
            values = [
                row_num,
                entry.get("unitCode", ""),
                entry.get("unitTitle", ""),
                entry.get("venue", ""),
                entry.get("lecturerName", ""),
            ]
            for col_idx, value in enumerate(values, start=1):
                cell = ws.cell(row=current_row, column=col_idx, value=value)
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                apply_border(cell)
            ws.row_dimensions[current_row].height = 18
            current_row += 1

        # Add a blank spacer row between time slots
        for col in range(1, num_cols + 1):
            apply_border(ws.cell(row=current_row, column=col))
        current_row += 1

    # Freeze the column header row
    ws.freeze_panes = "A2"

    wb.save(output_path)
    print(json.dumps({"success": True, "path": output_path, "rowCount": len(day_entries)}))


if __name__ == "__main__":
    # Args: entries_json_file day output_path
    entries_json_file = sys.argv[1]
    day = sys.argv[2]
    output_path = sys.argv[3]

    with open(entries_json_file, "r") as f:
        entries_json = f.read()

    export(entries_json, day, output_path)
