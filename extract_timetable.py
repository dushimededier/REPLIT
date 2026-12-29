import json
import re
import sys
import pymupdf
import pdfplumber

DAY_ABBREVS = {
    "mo": "Monday",
    "tu": "Tuesday",
    "we": "Wednesday",
    "th": "Thursday",
    "fr": "Friday",
    "sa": "Saturday",
    "su": "Sunday",
    # full names too
    "monday": "Monday",
    "tuesday": "Tuesday",
    "wednesday": "Wednesday",
    "thursday": "Thursday",
    "friday": "Friday",
    "saturday": "Saturday",
    "sunday": "Sunday",
}


def clean_text(text):
    if not text:
        return ""
    return " ".join(text.replace("\n", " ").split())


def _to_24h(hour, period):
    """Convert 12-hour (hour, 'AM'/'PM') to 24-hour integer."""
    h = int(hour)
    p = period.upper()
    if p == "AM":
        return 0 if h == 12 else h
    else:  # PM
        return h if h == 12 else h + 12


def clean_timeslot(text):
    """
    Normalize time slot strings to 'H:MMAM-H:MMPM' format.
    Handles:
      '8.30AM-11.30AM\n0:00 - 0:00' → '8:30AM-11:30AM'  (old PDF: AM/PM on both)
      '8.30-11.30AM'                 → '8:30AM-11:30AM'  (new PDF: AM/PM only at end)
      '11.30-2.30PM'                 → '11:30AM-2:30PM'  (straddles noon)
      '10.30-12.30PM'                → '10:30AM-12:30PM' (ends at noon)
      '1.00-3.00PM'                  → '1:00PM-3:00PM'
    """
    if not text:
        return ""
    # Take only the first line (drop the '0:00 - 0:00' subtitle)
    first_line = text.split("\n")[0].strip()
    # Normalize dots to colons: 8.30 → 8:30
    first_line = re.sub(r'(\d+)\.(\d+)', r'\1:\2', first_line)

    # Parse both start and end parts
    m = re.match(
        r'(\d{1,2}:\d{2})\s*(AM|PM|A|P)?\s*[-–]\s*'
        r'(\d{1,2}:\d{2})\s*(AM|PM|A|P)?',
        first_line.strip(), re.IGNORECASE
    )
    if m:
        start_t, start_p, end_t, end_p = m.group(1), m.group(2), m.group(3), m.group(4)
        sh = int(start_t.split(":")[0])
        eh = int(end_t.split(":")[0])

        # Determine end period (use explicit value, fall back to start_p or AM)
        end_p = (end_p or start_p or "AM").upper()
        end_p = {"A": "AM", "P": "PM"}.get(end_p, end_p)
        end_24 = _to_24h(eh, end_p)

        if not start_p:
            # Try AM then PM — pick whichever gives a short positive range (≤ 6 h)
            am_24 = _to_24h(sh, "AM")
            pm_24 = _to_24h(sh, "PM")
            am_range = end_24 - am_24
            pm_range = end_24 - pm_24
            # Prefer the candidate that gives a positive range ≤ 6 h
            if 0 < am_range <= 6:
                start_p = "AM"
            elif 0 < pm_range <= 6:
                start_p = "PM"
            else:
                # Fall back to same period as end
                start_p = end_p
        else:
            start_p = start_p.upper()
            start_p = {"A": "AM", "P": "PM"}.get(start_p, start_p)

        return f"{start_t}{start_p}-{end_t}{end_p}"

    return first_line.strip()


def extract_unit_info(text):
    """Extract unit code and title from strings like 'BCU8112-Communication and computer skills'"""
    text = clean_text(text)
    match = re.search(
        r'((?:[A-Z]{2,}\d+(?:\s*/\s*)?)+)\s*[-–]\s*(.+)',
        text,
    )
    if match:
        return clean_text(match.group(1)), clean_text(match.group(2))

    # A few aSc exports omit the hyphen after a slash-separated code:
    # "RBM8121/BDP8111Biochemistry". Keep the full combined code.
    match = re.search(
        r'((?:[A-Z]{2,}\d+\s*/\s*)+[A-Z]{2,}\d+)\s*(.+)',
        text,
    )
    if match:
        return clean_text(match.group(1)), clean_text(match.group(2))

    # Some rows omit the separator entirely for a single code.
    match = re.search(
        r'^([A-Z]{2,}\d+(?:\s*/\s*[A-Z]{2,}\d+)*)\s+(.+)$',
        text,
    )
    if match:
        return clean_text(match.group(1)), clean_text(match.group(2))

    return "", text.strip()


def _split_trailing_venue(text):
    """Split venues that share a line with the end of a unit title."""
    value = clean_text(text)
    venue_patterns = (
        r"MS\s+TEAMS",
        r"(?:LR\s*(?:CHEM\s+LAB|[A-Z]+\s+LAB|[A-Z]+)?\s*\d+)",
        r"(?:[A-Z]+\s+LAB(?:\s*\d+)?)",
        r"(?:NURSING\s+(?:SKILLS\s+)?LAB(?:\s*\d+)?)",
        r"SDL",
        r"PRACT",
    )
    pattern = re.compile(r"(?P<title>.*?)(?:\s+)(?P<venue>" + "|".join(venue_patterns) + r")$", re.I)
    match = pattern.match(value)
    if match:
        return clean_text(match.group("title")), clean_text(match.group("venue"))
    return value, ""


def parse_cell(cell_text):
    """
    Cell structure in this PDF:
      Line 0: Lecturer name (or room code prefix)
      Lines 1..n-2: Unit code-title (may span multiple lines)
      Line -1: Venue/room

    Special case — PRACT cells:
      'PRACT'              → unitCode=PRACT, unitTitle=PRACT, venue=PRACT, lecturer=""
      'PRACT\nLR 215'     → unitCode=PRACT, unitTitle=PRACT, venue="LR 215", lecturer=""
    """
    if not cell_text or len(cell_text.strip()) < 3:
        return None

    lines = [l.strip() for l in cell_text.split("\n") if l.strip()]

    # PRACT is a special placeholder: unit code = title = "PRACT", venue = next line if present
    if lines and lines[0].upper() in {"PRACT", "SDL"}:
        placeholder = lines[0].upper()
        venue = lines[1] if len(lines) > 1 else placeholder
        return {
            "unitCode": placeholder,
            "unitTitle": placeholder,
            "venue": venue,
            "lecturerName": "",
            "isPract": placeholder == "PRACT",
        }

    if len(lines) < 2:
        return None

    starts_with_code = bool(re.match(r"^[A-Z]{2,}\d+", lines[0]))
    lecturer = "" if starts_with_code else clean_text(lines[0]).upper()
    lecturer = re.sub(r"\bUMUKW\s+IYE\b", "UMUKWIYE", lecturer)

    if starts_with_code:
        has_venue = len(lines) > 1 and not re.match(r"^[A-Z]{2,}\d+", lines[-1])
        venue = lines[-1] if has_venue else ""
        unit_line = " ".join(lines[:-1]) if has_venue else " ".join(lines)
    else:
        # Some cells represent a class spanning into an adjacent slot and omit
        # the venue. If the second line starts with a unit code, retain it as
        # the unit line instead of accidentally using it as the venue.
        has_venue = len(lines) > 2 or not re.match(r"^[A-Z]{2,}\d+", lines[1])
        venue = lines[-1] if has_venue else ""
        unit_line = " ".join(lines[1:-1]) if has_venue else " ".join(lines[1:])

    title_without_venue, inline_venue = _split_trailing_venue(unit_line)
    if inline_venue:
        unit_line = title_without_venue
        venue = inline_venue

    unit_code, unit_title = extract_unit_info(unit_line)

    if not unit_code and not unit_title:
        return None

    return {
        "unitCode": unit_code,
        "unitTitle": unit_title,
        "venue": venue,
        "lecturerName": lecturer,
    }


def normalize_day(text):
    """
    Convert day labels to full day names.
    Handles plain abbreviations ('Mo', 'Sa'), full names ('Monday'),
    and date-prefixed strings like 'Sa((9/5/2026)', 'Sun(17/5/2026)', ' Sa(((30/5/2026)'.
    """
    if not text:
        return None
    stripped = text.strip()
    key = stripped.lower()
    if key in DAY_ABBREVS:
        return DAY_ABBREVS[key]
    m = re.match(r'^([A-Za-z]+)', stripped)
    if m:
        abbrev = m.group(1).lower()
        result = DAY_ABBREVS.get(abbrev) or DAY_ABBREVS.get(abbrev[:2])
        if result:
            return result
    return None


def extract_date_label(text):
    """
    Extract a formatted date label from row strings like 'Sa((9/5/2026)' → 'Sat 9/5/2026'.
    Returns empty string when no date is present (e.g. plain 'Mo').
    """
    stripped = text.strip()
    m = re.match(r'^([A-Za-z]+)\s*\(*\s*(\d{1,2}/\d{1,2}/\d{4})\s*\)*', stripped)
    if m:
        abbrev = m.group(1)
        date_str = m.group(2)
        day_full = normalize_day(abbrev)
        if day_full:
            return f"{day_full[:3]} {date_str}"  # e.g. "Sat 9/5/2026"
    return ""


def parse_date_sort_key(date_label: str):
    """Parse 'Sat 9/5/2026' → (2026, 5, 9) for chronological sorting."""
    m = re.search(r'(\d{1,2})/(\d{1,2})/(\d{4})', date_label)
    if m:
        return (int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return (9999, 99, 99)


def is_time_slot(text):
    """Detect a timetable header time range in legacy PDFs."""
    return _is_time_range(text)


def _process_table_rows(table, data_start_row, time_slot_map, page_number):
    """Parse rows from a table detected by pdfplumber."""
    entries = []
    for row in table[data_start_row:]:
        if not row:
            continue
        day_raw = (row[0] or "").strip()
        day = normalize_day(day_raw)
        if not day:
            continue
        date_label = extract_date_label(day_raw)
        for col_idx, time_slot in time_slot_map.items():
            if col_idx >= len(row):
                continue
            parsed = parse_cell(row[col_idx] or "")
            if not parsed:
                continue
            parsed.update({
                "day": day,
                "date": date_label,
                "timeSlot": time_slot,
                "pageNumber": page_number,
            })
            for key in list(parsed.keys()):
                if isinstance(parsed[key], str):
                    parsed[key] = clean_text(parsed[key])
            entries.append(parsed)
    return entries


def extract_from_legacy_page(page, page_number, inherited_time_slot_map=None):
    """Extract the original table-based weekday/weekend timetable format."""
    entries = []
    last_map = inherited_time_slot_map
    for table in page.extract_tables():
        if not table:
            continue
        header_row = None
        time_slot_map = None
        for row_index, row in enumerate(table):
            time_columns = {
                column_index: clean_timeslot(cell)
                for column_index, cell in enumerate(row)
                if column_index > 0 and cell and is_time_slot(cell)
            }
            if time_columns:
                header_row = row_index
                time_slot_map = time_columns
                break
        if time_slot_map is not None:
            last_map = time_slot_map
            entries.extend(_process_table_rows(table, header_row + 1, time_slot_map, page_number))
        elif last_map is not None:
            entries.extend(_process_table_rows(table, 0, last_map, page_number))
    return entries, last_map


def _group_words_into_lines(words):
    """Rebuild visual lines from positioned PDF words inside one cell."""
    ordered = sorted(words, key=lambda word: (word[1], word[0]))
    lines = []
    for word in ordered:
        if not lines or word[1] - lines[-1][-1][1] > 2.5:
            lines.append([word])
        else:
            lines[-1].append(word)
    return [" ".join(word[4] for word in line) for line in lines]


def _heading_info(words, day_word):
    """Read the cohort heading while ignoring a preceding cell in the same PDF block."""
    block_words = [word for word in words if word[5] == day_word[5]]
    title_line = [
        word for word in block_words
        if abs(word[1] - day_word[1]) <= 2.5
    ]
    title_line.sort(key=lambda word: word[0])
    title_tokens = [word[4] for word in title_line]
    if not any(token.upper() == "DAY" for token in title_tokens):
        return "", day_word[1], day_word[3]

    # The header block also contains the five time labels below the title.
    header_end = max(
        word[3] for word in block_words
        if word[1] >= day_word[1] - 2.5
    )
    # Keep the group suffix (for example "GRP A" versus "GRP B"). Those
    # groups can contain identical classes and must not be deduplicated.
    return " ".join(title_tokens), day_word[1], header_end


def _date_words(words, low, high):
    """Find one date label per timetable row in a vertical section."""
    date_re = re.compile(
        r"^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|"
        r"Mon|Tu|Tue|Tues|We|Wed|Th|Thu|Fr|Fri|Sa|Sun)"
        r"\D*\d{1,2}/\d{1,2}/\d{4}",
        re.I,
    )
    found = {}
    for word in words:
        if low <= word[1] < high and date_re.match(word[4]):
            center = round((word[1] + word[3]) / 2, 1)
            found[center] = word[4]
    return sorted(found.items())


def _is_time_range(text):
    """Recognize dotted/colon time ranges with optional spaces and AM/PM."""
    return bool(re.search(
        r"\d{1,2}\s*[.:]\s*\d{1,2}\s*(?:AM|PM|A|P)?\s*[-–]\s*"
        r"\d{1,2}\s*[.:]\s*\d{1,2}\s*(?:AM|PM|A|P)?",
        text or "",
        re.I,
    ))


def _coordinate_x_bounds(page):
    """
    Detect the five class-time columns from the page's six-column grid.

    Headerless continuation pages do not expose the time labels, so their
    columns must be identified from the repeated vertical cell boundaries.
    Older weekend exports have only four class-time columns and intentionally
    return None so they continue through the legacy parser.
    """
    x_values = []
    for drawing in page.get_drawings():
        rect = drawing["rect"]
        # aSc draws the table as many thin/filled rectangles. Their repeated
        # left/right edges are more reliable than text positions.
        if rect.width <= 2 or rect.height >= 5:
            x_values.extend((rect.x0, rect.x1))

    if not x_values:
        return None

    clusters = []
    for value in sorted(x_values):
        if not clusters or value - clusters[-1][-1] > 3:
            clusters.append([value])
        else:
            clusters[-1].append(value)

    major = [
        sum(cluster) / len(cluster)
        for cluster in clusters
        if len(cluster) >= 5
    ]
    if len(major) != 7:
        return None

    # Leave the date column out. Add a small inset so date-cell text cannot
    # leak into the first class-time cell, while preserving wrapped content.
    return [
        major[1] + 2,
        major[2] + 2,
        major[3] + 2,
        major[4] + 2,
        major[5] + 2,
        major[6] - 2,
    ]


def _extract_coordinate_page(page, page_number, inherited_cohort=""):
    """
    Extract a page using its five fixed timetable columns and positioned words.

    pdfplumber's table detector splits these Word-generated PDFs into many
    artificial tables when text wraps or a page contains two schedules. The
    coordinates remain stable, so grouping words between date-row midpoints
    preserves the actual visual cells.
    """
    # The first column is the date; the remaining five are the time slots.
    # Headerless pages still have the same six-column grid.
    x_bounds = _coordinate_x_bounds(page) or [92.0, 230.0, 364.0, 502.0, 640.0, 778.0]
    time_slots = [
        "8:30AM-10:30AM",
        "10:30AM-12:30PM",
        "1:00PM-3:00PM",
        "3:00PM-5:00PM",
        "5:00PM-7:00PM",
    ]
    words = page.get_text("words")
    headers = []
    seen_header_blocks = set()
    for word in words:
        if word[4].upper() != "DAY" or word[5] in seen_header_blocks:
            continue
        seen_header_blocks.add(word[5])
        heading, header_y, header_end = _heading_info(words, word)
        if heading:
            headers.append((header_y, header_end, heading))
    headers.sort()

    # A page can contain the end of one cohort above the next cohort's heading.
    section_starts = sorted({0.0, *(header[0] for header in headers)})
    entries = []
    active_cohort = inherited_cohort

    for section_index, section_start in enumerate(section_starts):
        section_end = (
            section_starts[section_index + 1]
            if section_index + 1 < len(section_starts)
            else page.rect.height - 35
        )
        matching_header = next(
            (header for header in headers if abs(header[0] - section_start) <= 1),
            None,
        )
        if matching_header:
            active_cohort = matching_header[2]
            # The title and time labels are sometimes emitted as separate PDF
            # text blocks. Use the last actual time-range label, not just the
            # title block's bottom edge, as the start of the first data row.
            first_date_y = min(
                (
                    (word[1] + word[3]) / 2
                    for word in words
                    if matching_header[0] <= word[1] < section_end
                    and re.search(r"\d{1,2}/\d{1,2}/\d{4}", word[4])
                ),
                default=section_end,
            )
            range_words = [
                word for word in words
                if matching_header[0] <= word[1] < first_date_y
                and _is_time_range(word[4])
            ]
            range_bottom = max(
                (word[3] for word in range_words),
                default=matching_header[1],
            )
            header_subtitle_words = [
                word for word in words
                if matching_header[0] <= word[1] <= range_bottom + 12
                and word[4] in {"0:00", "-"}
            ]
            data_start = max(
                matching_header[1],
                max(
                    (
                        word[3]
                        for word in [*range_words, *header_subtitle_words]
                    ),
                    default=matching_header[1],
                ),
            )
        else:
            data_start = section_start

        dates = _date_words(words, section_start, section_end)
        if not dates:
            continue

        centers = [center for center, _ in dates]
        row_lows = [data_start] + [
            (centers[index - 1] + centers[index]) / 2
            for index in range(1, len(centers))
        ]
        row_highs = [
            (centers[index] + centers[index + 1]) / 2
            for index in range(len(centers) - 1)
        ] + [section_end]

        for (_, raw_date), row_low, row_high in zip(dates, row_lows, row_highs):
            day = normalize_day(raw_date)
            if not day:
                continue
            date_label = extract_date_label(raw_date)

            for slot_index, (x0, x1) in enumerate(zip(x_bounds, x_bounds[1:])):
                cell_words = [
                    word for word in words
                    if row_low <= (word[1] + word[3]) / 2 < row_high
                    and x0 <= (word[0] + word[2]) / 2 < x1
                ]
                cell_lines = _group_words_into_lines(cell_words)
                parsed = parse_cell("\n".join(cell_lines))
                if not parsed:
                    continue
                parsed.update({
                    "day": day,
                    "date": date_label,
                    "timeSlot": time_slots[slot_index],
                    "pageNumber": page_number,
                    "cohort": active_cohort,
                })
                for key in list(parsed.keys()):
                    if isinstance(parsed[key], str):
                        parsed[key] = clean_text(parsed[key])
                entries.append(parsed)

    return entries, active_cohort


def _is_coordinate_pdf(pdf_path):
    """The coordinate parser is reserved for the five-column DAY export."""
    with pymupdf.open(pdf_path) as pdf:
        for page in pdf:
            words = page.get_text("words")
            has_day_heading = any(word[4].upper() == "DAY" for word in words)
            range_count = sum(_is_time_range(word[4]) for word in words)
            date_count = sum(bool(re.search(r"\d{1,2}/\d{1,2}/\d{4}", word[4])) for word in words)
            if has_day_heading and range_count >= 5 and date_count >= 2:
                return True
            # Some files omit the title and time header on every page. A
            # six-column grid plus multiple dated rows is enough to identify
            # the same DAY export without misclassifying four-slot weekend
            # tables.
            if date_count >= 2 and _coordinate_x_bounds(page):
                return True
    return False


def _fill_inherited_cell_fields(entries):
    """Fill omitted venue/lecturer text from the same class on adjacent slots."""
    groups = {}
    for entry in entries:
        key = (
            entry.get("cohort", ""),
            entry.get("date") or entry.get("day", ""),
            entry.get("unitCode", ""),
        )
        if key[2]:
            groups.setdefault(key, []).append(entry)

    for entry in entries:
        key = (
            entry.get("cohort", ""),
            entry.get("date") or entry.get("day", ""),
            entry.get("unitCode", ""),
        )
        candidates = groups.get(key, [])
        if not candidates:
            continue
        if not entry.get("venue"):
            venues = {candidate.get("venue", "") for candidate in candidates if candidate.get("venue")}
            if len(venues) == 1:
                entry["venue"] = venues.pop()
        if not entry.get("lecturerName"):
            lecturers = {
                candidate.get("lecturerName", "")
                for candidate in candidates
                if candidate.get("lecturerName")
            }
            if len(lecturers) == 1:
                entry["lecturerName"] = lecturers.pop()


def extract(pdf_path):
    all_entries = []

    if _is_coordinate_pdf(pdf_path):
        with pymupdf.open(pdf_path) as pdf:
            cohort = ""
            for page_number, page in enumerate(pdf, start=1):
                page_entries, cohort = _extract_coordinate_page(page, page_number, cohort)
                all_entries.extend(page_entries)
    else:
        with pdfplumber.open(pdf_path) as pdf:
            last_map = None
            for page_number, page in enumerate(pdf.pages, start=1):
                page_entries, last_map = extract_from_legacy_page(page, page_number, last_map)
                all_entries.extend(page_entries)

    _fill_inherited_cell_fields(all_entries)

    # Deduplicate — use specific date in key when available so different dates are kept separate
    seen = set()
    unique_entries = []
    for e in all_entries:
        date_or_day = e.get("date") or e["day"]
        key = (
            e.get("cohort", ""),
            e["unitCode"],
            e["unitTitle"],
            e["venue"],
            e["lecturerName"],
            date_or_day,
            e["timeSlot"],
        )
        if key not in seen:
            seen.add(key)
            unique_entries.append(e)

    duplicates_removed = len(all_entries) - len(unique_entries)

    # Sort: day → time slot (by actual start time, not string) → page order
    day_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

    def slot_start_minutes(slot: str) -> int:
        """Convert 'H:MMAM' or 'H.MMAM' to minutes since midnight for correct ordering."""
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

    has_dates = any(e.get("date") for e in unique_entries)

    if has_dates:
        # Sort by specific date chronologically, then by time slot, then PRACT last, then page order
        unique_entries.sort(key=lambda x: (
            parse_date_sort_key(x.get("date", "")),
            slot_start_minutes(x["timeSlot"].split("-")[0]),
            1 if x.get("unitCode") == "PRACT" else 0,
            x.get("pageNumber", 0),
        ))
    else:
        # Sort by day of week, then time slot, then PRACT last, then page order
        unique_entries.sort(key=lambda x: (
            day_order.index(x["day"]) if x["day"] in day_order else 99,
            slot_start_minutes(x["timeSlot"].split("-")[0]),
            1 if x.get("unitCode") == "PRACT" else 0,
            x.get("pageNumber", 0),
        ))

    return {
        "entries": unique_entries,
        "totalCount": len(unique_entries),
        "duplicatesRemoved": duplicates_removed,
    }


if __name__ == "__main__":
    pdf_path = sys.argv[1]
    result = extract(pdf_path)
    print(json.dumps(result))
