"""Reusable GCIHS ISMS automation engine integrated with the Flask dashboard."""
from pathlib import Path
from openpyxl import load_workbook
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
import math
import re
import sys
import unicodedata

BASE = Path(__file__).resolve().parent
BOOK = BASE / "ISMS_AUTOMATION_FILE.xlsx"
CDP = "http://127.0.0.1:9222"
FIRST_ROW, LAST_ROW = 6, 505
WAIT_MS = 1200

ACADEMIC = {
    "Homework": "Homework[]", "Classwork": "Classwork[]",
    "Classtest": "Classtest[]", "Project": "Project[]",
    "MCQ": "mcq[]", "Essay": "essay[]", "Mixed": "mixed[]",
    "Orals": "orals[]",
}
DENOMINATORS = {
    "Homework": "dHomework", "Classwork": "dClasswork",
    "Classtest": "dClasstest", "Project": "dProject",
    "MCQ": "dmcq", "Essay": "dessay", "Mixed": "dmixed",
    "Orals": "dorals",
}
NON_ACADEMIC = [
    "attendnonacademicgrade[]", "participatenonacademicgrade[]",
    "effortnonacademicgrade[]", "qworknonacademicgrade[]",
    "attbehnonacademicgrade[]", "performance[]",
]
SELECTORS = {
    "week": "select[name='week']",
    "activity": "select[name='activity']",
    "class": "select[name='class']",
    "subject": "select[name='subjectId']",
}


def blank(v):
    return v is None or str(v).strip() == ""


def num(v):
    if blank(v):
        return None
    try:
        n = float(v)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def shown(v):
    n = num(v)
    return str(int(n)) if n is not None and n.is_integer() else str(v).strip()


def equal(a, b):
    na, nb = num(a), num(b)
    if na is not None and nb is not None:
        return na == nb
    return str(a).strip() == str(b).strip()


def detect_school_week_count(page):
    """Read the school's configured week options, deduplicating exact repeats."""
    selector = SELECTORS["week"]
    dropdown = page.locator(selector)
    if dropdown.count() != 1:
        raise RuntimeError(
            f"ISMS Week dropdown count is {dropdown.count()}, expected exactly 1."
        )

    options = dropdown.locator("option").evaluate_all(
        """(els) => els.map(o => ({
            text: (o.textContent || '').trim(),
            value: (o.value || '').trim()
        }))"""
    )

    week_numbers = set()
    for option in options:
        text_match = re.fullmatch(r"Week(\d+)", option["text"], re.IGNORECASE)
        value_match = re.fullmatch(r"Week(\d+)", option["value"], re.IGNORECASE)

        text_number = int(text_match.group(1)) if text_match else None
        value_number = int(value_match.group(1)) if value_match else None

        if text_number is not None and value_number is not None and text_number != value_number:
            raise RuntimeError(
                "ISMS Week dropdown has a conflicting option: "
                f"text={option['text']!r}, value={option['value']!r}."
            )
        number = text_number if text_number is not None else value_number
        if number is not None:
            if number < 1:
                raise RuntimeError(f"Invalid ISMS week option: {option!r}")
            week_numbers.add(number)

    if not week_numbers:
        raise RuntimeError("Could not identify any Week1, Week2, ... options in ISMS.")

    maximum = max(week_numbers)
    expected_sequence = set(range(1, maximum + 1))
    if week_numbers != expected_sequence:
        missing = sorted(expected_sequence - week_numbers)
        raise RuntimeError(
            "ISMS week options are not a continuous sequence from Week1. "
            f"Missing week(s): {missing}. No workbook data will be entered."
        )

    print("\nSCHOOL ISMS WEEK CONFIGURATION")
    print("-" * 70)
    print("Unique week options detected:", len(week_numbers))
    print("Configured range: Week1 through Week" + str(maximum))
    print("Duplicate option entries, if any, were counted only once.")
    return maximum


def read_week(ws, name):
    """Read every student row in a worksheet, including rows with blank marks.

    A student row is a record when it has an Admission Number. Blank academic
    marks are resolved to zero during population. Students absent from a
    worksheet are added later from the workbook-wide roster with non-academic
    grades set to zero.
    """
    activity = str(ws["B2"].value or "").strip()
    school_class = str(ws["E2"].value or "").strip()
    subject = str(ws["H2"].value or "").strip()
    denominators = {
        field: ws.cell(4, col).value
        for col, field in enumerate(ACADEMIC, start=3)
    }
    students = {}

    for r in range(FIRST_ROW, LAST_ROW + 1):
        admission = ws.cell(r, 1).value
        if blank(admission):
            continue
        admission = str(admission).strip()
        if admission in students:
            raise RuntimeError(f"{name}: duplicate Excel Admission Number {admission}")
        students[admission] = {
            "name": str(ws.cell(r, 2).value or "").strip(),
            "marks": {
                field: ws.cell(r, col).value
                for col, field in enumerate(ACADEMIC, start=3)
            },
            "non_academic_value": 1,
        }

    for admission, student in students.items():
        for field, mark in student["marks"].items():
            if blank(mark):
                continue
            if num(mark) is None:
                raise RuntimeError(f"{name}: {admission} {field} mark is not numeric: {mark!r}")
            denominator = denominators[field]
            if blank(denominator) or num(denominator) is None:
                raise RuntimeError(f"{name}: {field} has marks but no valid denominator.")
            if num(mark) < 0 or num(mark) > num(denominator):
                raise RuntimeError(f"{name}: {admission} {field} mark {mark} is outside 0–{denominator}.")

    for field, value in denominators.items():
        if not blank(value) and num(value) is None:
            raise RuntimeError(f"{name}: {field} denominator is not numeric: {value!r}")

    return {
        "week": name, "activity": activity, "class": school_class,
        "subject": subject, "denominators": denominators, "students": students,
    }


def selected_option(page, selector):
    loc = page.locator(selector)
    return loc.locator("option:checked").evaluate(
        "o => ({text:(o.textContent||'').trim(), value:(o.value||'').trim()})"
    )


def option_matches(option, target):
    return option["text"] == target or option["value"].strip() == target


def choose(page, selector, expected, label, timeout_ms=20000):
    """Keep an exact current match; otherwise wait for and select the exact option."""
    loc = page.locator(selector)
    if loc.count() != 1:
        raise RuntimeError(f"{label} dropdown count is {loc.count()}, expected exactly 1.")

    target = str(expected).strip()
    current = selected_option(page, selector)
    if option_matches(current, target):
        print(f"  {label}: already matched ({current['text'] or current['value']}).")
        return

    # Parent dropdown changes can populate child dropdowns asynchronously.
    # Wait for the exact expected option instead of relying on a fixed sleep.
    import time
    deadline = time.monotonic() + timeout_ms / 1000
    options = []
    while time.monotonic() < deadline:
        options = loc.locator("option").evaluate_all(
            "os => os.map(o => ({value:(o.value||'').trim(), text:(o.textContent||'').trim()}))"
        )
        found = [o for o in options if option_matches(o, target)]
        if found:
            values = {o["value"] for o in found}
            texts = {o["text"] for o in found}
            if len(values) != 1 or len(texts) != 1:
                raise RuntimeError(f"{label}: conflicting dropdown options match {target!r}: {found!r}")
            loc.select_option(value=next(iter(values)))
            page.wait_for_timeout(500)
            current = selected_option(page, selector)
            if not option_matches(current, target):
                raise RuntimeError(
                    f"{label} selection did not stick: expected {target!r}, "
                    f"got text={current['text']!r}, value={current['value']!r}."
                )
            print(f"  {label}: selected {target} from dropdown.")
            return
        page.wait_for_timeout(300)

    available = [o["text"] or o["value"] for o in options]
    raise RuntimeError(
        f"{label}: {target!r} was not available after waiting {timeout_ms/1000:.0f} seconds. "
        f"Available options: {available!r}. No other option was selected."
    )


def select_settings(page, data):
    # This order is intentional: each parent selection may refresh the next dropdown.
    choose(page, SELECTORS["week"], data["week"], "Week")
    choose(page, SELECTORS["activity"], data["activity"], "Activity")
    choose(page, SELECTORS["class"], data["class"], "Class/Form")
    choose(page, SELECTORS["subject"], data["subject"], "Subject", timeout_ms=25000)


def search_and_load_week(page, data):
    """Submit the Search filter and require a fresh Results Processing page load.

    Selecting dropdown values alone does not guarantee that ISMS has loaded the
    corresponding week's student grid. The Search control is therefore mandatory.
    A missing Search control or missing navigation is a hard stop; we never fill a
    potentially stale grid.
    """
    search = page.locator("input[name='search'][type='submit']")
    if search.count() != 1:
        raise RuntimeError(
            f"ISMS Search control count is {search.count()}, expected exactly 1. "
            "The weekly student grid was not refreshed; no marks were entered."
        )
    if not search.first.is_visible() or not search.first.is_enabled():
        raise RuntimeError(
            "ISMS Search control is hidden or disabled. The weekly student grid "
            "was not refreshed; no marks were entered."
        )

    print(f"  Searching ISMS for {data['week']} / {data['activity']} / "
          f"{data['class']} / {data['subject']}...")
    try:
        with page.expect_navigation(wait_until="domcontentloaded", timeout=25000):
            search.first.click()
    except PlaywrightTimeoutError as exc:
        raise RuntimeError(
            f"ISMS Search was clicked for {data['week']}, but the page did not "
            "complete a navigation. To prevent marks entering a stale week, "
            "processing has stopped without submitting."
        ) from exc

    # Require the new page to expose the student record controls before proceeding.
    page.locator("input[name='RecordKey[]']").first.wait_for(
        state="attached", timeout=20000
    )
    page.wait_for_load_state("domcontentloaded", timeout=10000)
    verify_settings(page, data)
    # map_rows performs exact Admission Number matching; legacy Excel also checks names.
    rows = map_rows(page, data)
    print(f"  Search completed. Fresh student grid loaded: {len(rows)} records.")
    return rows


def verify_settings(page, data):
    for key, value in [
        ("week", data["week"]), ("activity", data["activity"]),
        ("class", data["class"]), ("subject", data["subject"]),
    ]:
        loc = page.locator(SELECTORS[key])
        text = loc.locator("option:checked").inner_text().strip()
        actual = loc.input_value().strip()
        if text != value and actual != value:
            raise RuntimeError(f"{key} mismatch: expected {value!r}, got {text!r}.")


# Explicit, admission-number-specific spelling variants observed during the audit.
# Never apply a spelling exception to another admission number or a different name.
NAME_VARIANTS = {}  # Clean staff distribution; no personal student exceptions.


def names_match(source_name, isms_name, admission=None):
    """Compare all name components, allowing order, case and whitespace.

    Called only after exact admission-number matching. Spelling variations are
    accepted only for an explicitly recorded pair under that admission number.
    """
    def components(value):
        return tuple(sorted(unicodedata.normalize("NFC", str(value or "").casefold()).split()))
    left, right = components(source_name), components(isms_name)
    if not left or not right:
        return False
    if left == right:
        return True
    variants = NAME_VARIANTS.get(admission)
    return bool(variants) and {left, right} == {components(v) for v in variants}


def map_rows(page, data):
    result = {}
    rows = page.locator("tr")
    for i in range(rows.count()):
        row = rows.nth(i)
        key = row.locator("input[name='RecordKey[]']")
        if not key.count():
            continue
        cells = row.locator("td")
        if cells.count() < 4:
            if "known_ids" in data:
                raise RuntimeError("ISMS record row has missing identity cells.")
            continue
        admission = cells.nth(2).inner_text().strip()
        if not admission:
            if "known_ids" in data:
                raise RuntimeError("ISMS record row has no admission number.")
            continue
        if admission in result:
            raise RuntimeError(f"Duplicate GCIHS Admission Number: {admission}")
        result[admission] = {
            "row": row,
            "name": cells.nth(3).inner_text().strip(),
            "key": key.first.input_value().strip(),
        }

    missing = [a for a in data["students"] if a not in result]
    if missing:
        raise RuntimeError("Missing from GCIHS: " + ", ".join(missing))
    # PEACE week plans carry the complete, validated source ID roster. Use
    # exact IDs only for cross-system identity; names may differ in school systems.
    # The legacy Excel workflow retains its existing name cross-check.
    if "known_ids" in data:
        if not set(data["students"]) <= set(data["known_ids"]):
            raise RuntimeError("PEACE eligible IDs are not in the verified roster.")
        unexpected = set(result) - set(data["known_ids"])
        if unexpected:
            raise RuntimeError("Unexpected GCIHS Admission Numbers: " + ", ".join(sorted(unexpected)))
    else:
        for admission, student in data["students"].items():
            if not names_match(student["name"], result[admission]["name"], admission):
                raise RuntimeError(
                    f"Name mismatch for {admission}: Excel={student['name']!r}; "
                    f"GCIHS={result[admission]['name']!r}."
                )
    return result


def check_controls(page, data, rows):
    for website_name in DENOMINATORS.values():
        if page.locator(f"[name='{website_name}']").count() != 1:
            raise RuntimeError(f"Missing or duplicate denominator control: {website_name}")
    for admission in data["students"]:
        row = rows[admission]["row"]
        for website_name in ACADEMIC.values():
            if row.locator(f"[name='{website_name}']").count() != 1:
                raise RuntimeError(f"Missing {website_name} control for {admission}")
        for field in NON_ACADEMIC:
            control = row.locator(f"select[name='{field}']")
            if control.count() != 1:
                raise RuntimeError(f"Missing {field} select for {admission}")
            values = control.locator("option").evaluate_all("(os) => os.map(o => o.value)")
            if "1" not in values:
                raise RuntimeError(f"Option 1 is unavailable in {field} for {admission}")


def fill_and_verify(page, data):
    rows = map_rows(page, data)
    check_controls(page, data, rows)
    counts = {
        "denominators changed": 0, "academic marks changed": 0,
        "non-academic fields changed": 0, "already correct": 0,
        "blank denominators kept": 0, "blank marks set to zero": 0,
    }

    for field, website_name in DENOMINATORS.items():
        expected = data["denominators"][field]
        control = page.locator(f"[name='{website_name}']")
        current = control.input_value().strip()
        if blank(expected):
            counts["blank denominators kept"] += 1
        elif equal(current, expected):
            counts["already correct"] += 1
        else:
            control.fill(shown(expected))
            counts["denominators changed"] += 1

    for admission, student in data["students"].items():
        row = rows[admission]["row"]
        for field, website_name in ACADEMIC.items():
            source_mark = student["marks"][field]
            # ISMS interprets a blank mark as zero. Make that explicit in the
            # current week's grid so a previous/non-zero value cannot carry over.
            expected = 0 if blank(source_mark) else source_mark
            control = row.locator(f"[name='{website_name}']")
            current = control.input_value().strip()
            if blank(source_mark):
                if equal(current, 0):
                    counts["already correct"] += 1
                else:
                    control.fill("0")
                    counts["blank marks set to zero"] += 1
            elif equal(current, expected):
                counts["already correct"] += 1
            else:
                control.fill(shown(expected))
                counts["academic marks changed"] += 1

    for admission, student in data["students"].items():
        row = rows[admission]["row"]
        non_academic_expected = str(student.get("non_academic_value", 1))
        for field in NON_ACADEMIC:
            control = row.locator(f"select[name='{field}']")
            if control.input_value().strip() != non_academic_expected:
                control.select_option(value=non_academic_expected)
                counts["non-academic fields changed"] += 1
            else:
                counts["already correct"] += 1

    errors = []
    for field, website_name in DENOMINATORS.items():
        expected = data["denominators"][field]
        actual = page.locator(f"[name='{website_name}']").input_value().strip()
        if not blank(expected) and not equal(actual, expected):
            errors.append(f"Denominator {field}: expected {expected}, got {actual}")

    for admission, student in data["students"].items():
        row = rows[admission]["row"]
        for field, website_name in ACADEMIC.items():
            source_mark = student["marks"][field]
            expected = 0 if blank(source_mark) else source_mark
            actual = row.locator(f"[name='{website_name}']").input_value().strip()
            if not equal(actual, expected):
                errors.append(f"{admission} {field}: expected {expected}, got {actual}")
        non_academic_expected = str(student.get("non_academic_value", 1))
        for field in NON_ACADEMIC:
            actual = row.locator(f"select[name='{field}']").input_value().strip()
            if actual != non_academic_expected:
                errors.append(
                    f"{admission} {field}: expected {non_academic_expected}, got {actual}"
                )

    if errors:
        raise RuntimeError("Pre-submit verification failed:\n - " + "\n - ".join(errors))
    return counts



def submit_once(page):
    """Click only the normal SaveAll2 Submit control, at most once per week."""
    submit = page.locator("button[name='SaveAll2'], input[name='SaveAll2']")
    if submit.count() != 1:
        raise RuntimeError(
            f"Submit control count is {submit.count()}, expected exactly 1. "
            "No submit was attempted."
        )
    if not submit.first.is_visible() or not submit.first.is_enabled():
        raise RuntimeError("Submit control is hidden or disabled. No submit was attempted.")

    print("Clicking the normal Submit button ONCE...")
    try:
        with page.expect_navigation(wait_until="domcontentloaded", timeout=15000):
            submit.first.click()
    except PlaywrightTimeoutError:
        # Some ISMS responses save without a full navigation. Verify persistence below.
        pass
    page.wait_for_timeout(1800)


def verify_persisted(page, data):
    # A second Search is required after Submit. It reloads the selected week from
    # ISMS storage instead of trusting the values left in the submitted form.
    select_settings(page, data)
    search_and_load_week(page, data)
    rows = map_rows(page, data)
    errors = []
    for field, website_name in DENOMINATORS.items():
        expected = data["denominators"][field]
        actual = page.locator(f"[name='{website_name}']").input_value().strip()
        # Blank denominator means preserve the ISMS value; never compare it to zero.
        if not blank(expected) and not equal(actual, expected):
            errors.append(f"Denominator {field}: expected {expected}, got {actual}")
    for admission, student in data["students"].items():
        row = rows[admission]["row"]
        for field, website_name in ACADEMIC.items():
            source_mark = student["marks"][field]
            expected = 0 if blank(source_mark) else source_mark
            actual = row.locator(f"[name='{website_name}']").input_value().strip()
            if not equal(actual, expected):
                errors.append(f"{admission} {field}: expected {expected}, got {actual}")
        non_academic_expected = str(student.get("non_academic_value", 1))
        for field in NON_ACADEMIC:
            actual = row.locator(f"select[name='{field}']").input_value().strip()
            if actual != non_academic_expected:
                errors.append(
                    f"{admission} {field}: expected {non_academic_expected}, got {actual}"
                )
    if errors:
        raise RuntimeError(
            "The submitted values did not pass post-submit Search-and-reload verification:\n - "
            + "\n - ".join(errors)
        )



def process_workbook(workbook_path, page, progress_callback=None):
    """Process every ISMS-configured week, even when its worksheet has no records."""
    from openpyxl import load_workbook

    def report(message, level="info", **details):
        if progress_callback:
            progress_callback({"message": message, "level": level, **details})

    workbook_path = Path(workbook_path)
    if not workbook_path.exists():
        raise FileNotFoundError(f"Workbook not found: {workbook_path}")

    report("Connected to GCIHS Results Processing page.")
    configured_week_count = detect_school_week_count(page)
    report(f"ISMS is configured for Week1 through Week{configured_week_count}.",
           configured_weeks=configured_week_count)

    wb = load_workbook(workbook_path, data_only=True, read_only=True)
    try:
        # Read every available worksheet first and build a workbook-wide student
        # roster. The ISMS dropdown, not workbook sheet count, controls the loop.
        sheet_data = {}
        roster = {}
        metadata_values = {"activity": set(), "class": set(), "subject": set()}
        for n in range(1, configured_week_count + 1):
            name = f"Week{n}"
            if name not in wb.sheetnames:
                sheet_data[name] = None
                continue
            data = read_week(wb[name], name)
            sheet_data[name] = data
            for admission, student in data["students"].items():
                if admission in roster and roster[admission].casefold() != student["name"].casefold():
                    raise RuntimeError(
                        f"Student name mismatch across worksheets for {admission}: "
                        f"{roster[admission]!r} versus {student['name']!r}."
                    )
                roster[admission] = student["name"]
            for key in metadata_values:
                value = data[key]
                if value:
                    metadata_values[key].add(value)

        if not roster:
            raise RuntimeError(
                "No student Admission Numbers were found in any workbook worksheet. "
                "A student roster is required to populate zero marks safely."
            )

        # Metadata for a missing/blank week can only be inherited when the
        # workbook supplies one unambiguous value for that field. Never guess.
        common_metadata = {}
        for key, values in metadata_values.items():
            if len(values) == 1:
                common_metadata[key] = next(iter(values))
            elif len(values) > 1:
                common_metadata[key] = None
            else:
                common_metadata[key] = None

        all_data = []
        for n in range(1, configured_week_count + 1):
            name = f"Week{n}"
            source = sheet_data.get(name)
            if source is None:
                source = {
                    "week": name, "activity": "", "class": "", "subject": "",
                    "denominators": {field: None for field in ACADEMIC},
                    "students": {},
                }
            data = {
                "week": name,
                "activity": source["activity"] or common_metadata["activity"],
                "class": source["class"] or common_metadata["class"],
                "subject": source["subject"] or common_metadata["subject"],
                "denominators": source["denominators"],
                "students": {},
            }
            if not all([data["activity"], data["class"], data["subject"]]):
                raise RuntimeError(
                    f"{name}: Activity, Class/Form or Subject SID is missing and cannot "
                    "be safely inferred from the other worksheets. Complete the metadata; "
                    "the system will not skip this ISMS week or guess a selection."
                )

            # Include the full roster in every ISMS week. An absent student row
            # receives zero for academic marks and zero for all non-academic fields.
            # A present student row receives academic blanks as zero and keeps the
            # established non-academic value of 1.
            for admission, student_name in roster.items():
                if admission in source["students"]:
                    source_student = source["students"][admission]
                    marks = source_student["marks"]
                    non_academic_value = 1
                else:
                    marks = {field: None for field in ACADEMIC}
                    non_academic_value = 0
                data["students"][admission] = {
                    "name": student_name,
                    "marks": marks,
                    "non_academic_value": non_academic_value,
                }
            all_data.append(data)
            present_count = len(source["students"])
            report(
                f"{name} prepared from workbook: {present_count} student records; "
                f"{len(roster) - present_count} roster students absent and set to zero; "
                f"{data['activity']} / {data['class']} / {data['subject']}.",
                week=name, students=len(data["students"]), state="ready",
            )
    finally:
        wb.close()

    # Process every week exposed by ISMS, in order. No empty/missing worksheet
    # can cause a configured ISMS week to be skipped.
    pending = all_data
    report(
        f"Fresh run: all {configured_week_count} ISMS-configured weeks will be processed "
        "from Week1. Empty/missing student records are populated with zeros.",
        state="starting", total=len(pending),
    )

    completed = []
    total = len(pending)
    for index, data in enumerate(pending, start=1):
        week = data["week"]
        report(f"Processing {week} ({index} of {total}).", week=week,
               state="processing", current=index, total=total)
        select_settings(page, data)
        verify_settings(page, data)
        report(f"{week}: dropdown selections verified; clicking ISMS Search to load this week's records.", week=week)
        search_and_load_week(page, data)
        report(f"{week}: fresh student grid loaded and matched. Populating marks now.", week=week)

        counts = fill_and_verify(page, data)
        report(f"{week}: all entered values passed pre-submit verification.",
               week=week, counts=counts)
        report(f"{week}: submitting once.", week=week, state="submitting")
        submit_once(page)
        report(f"{week}: checking saved values.", week=week, state="verifying")
        verify_persisted(page, data)
        completed.append(week)
        report(f"{week}: SUBMITTED AND POST-SUBMIT VERIFIED.", week=week,
               state="completed", completed_weeks=completed.copy())

    return {
        "configured_week_count": configured_week_count,
        "completed_weeks": completed,
        "processed_weeks": len(completed),
        "student_week_entries": sum(len(d["students"]) for d in pending),
    }

