"""EduTools Stage B — PEACE → audit → live ISMS (ported from GCIHS Module B).

Mounted at /results inside the single EduTools process. Keeps the working
automation path; Classroom → PEACE remains under /score-sheet.
"""

import csv
import os
import peace_connector
import peace_browser
import peace_sync
import peace_registry
from copy import deepcopy
import uuid
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from flask import (
    Blueprint,
    jsonify,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    send_from_directory,
    current_app,
)
from openpyxl import load_workbook

from browser_manager import (
    open_school_browser,
    browser_connection_status,
    edge_connection_status,
    list_available_browsers,
    get_preferred_browser,
    connect_over_cdp,
)
import automation_engine
from werkzeug.utils import secure_filename


BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads" / "results"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {".xlsx"}

results_bp = Blueprint(
    "results",
    __name__,
    url_prefix="/results",
    template_folder="templates",
    static_folder=None,
)

# Single-user in-memory automation state for this process.
ACTIVE_WORKBOOK = None
ANALYSIS_RESULT = None
RUN_LOCK = threading.Lock()
RUN_STATE = {
    "running": False, "finished": False, "success": False,
    "message": "No automation has been started yet.", "events": [],
    "completed_weeks": [], "started_at": None, "finished_at": None,
}


def valid_http_url(value):
    """Return True only for a complete HTTP or HTTPS URL."""
    try:
        parsed = urlparse((value or "").strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except (TypeError, ValueError):
        return False


def inspect_workbook(workbook_path):
    """Find populated weeks and check IDs, names and marks against denominators."""
    workbook = load_workbook(
        workbook_path,
        data_only=True,
        read_only=True,
    )

    weeks = []

    try:
        for week_number in range(1, 21):
            sheet_name = f"Week{week_number}"

            if sheet_name not in workbook.sheetnames:
                continue

            sheet = workbook[sheet_name]

            # Workbook metadata locations.
            activity = sheet["B2"].value
            class_form = sheet["E2"].value
            subject_sid = sheet["H2"].value

            # Denominators for C:J, in the same order as the eight marks.
            denominators = [
                sheet.cell(row=4, column=column).value
                for column in range(3, 11)
            ]

            students_with_marks = 0
            row_errors = []

            for row_number, row in enumerate(
                sheet.iter_rows(
                    min_row=6,
                    max_row=505,
                    min_col=1,
                    max_col=10,
                    values_only=True,
                ),
                start=6,
            ):
                student_id = row[0]
                student_name = row[1]
                marks = row[2:10]

                # Ignore rows where no assessment mark has been entered.
                if all(mark in (None, "") for mark in marks):
                    continue

                students_with_marks += 1

                if student_id in (None, ""):
                    row_errors.append(f"Row {row_number}: student ID is missing.")

                if student_name in (None, ""):
                    row_errors.append(f"Row {row_number}: student name is missing.")

                for mark_index, mark in enumerate(marks):
                    if mark in (None, ""):
                        continue

                    maximum = denominators[mark_index]

                    if maximum in (None, ""):
                        row_errors.append(
                            f"Row {row_number}: denominator is missing "
                            f"for assessment column {mark_index + 3}."
                        )
                        continue

                    try:
                        numeric_mark = float(mark)
                        numeric_maximum = float(maximum)

                        if numeric_mark < 0 or numeric_mark > numeric_maximum:
                            row_errors.append(
                                f"Row {row_number}: mark {mark} is outside "
                                f"the denominator {maximum}."
                            )
                    except (TypeError, ValueError):
                        row_errors.append(
                            f"Row {row_number}: non-numeric mark in "
                            f"assessment column {mark_index + 3}."
                        )

            # Include only sheets where at least one student has marks.
            if students_with_marks > 0:
                weeks.append(
                    {
                        "week": sheet_name,
                        "activity": activity,
                        "class_form": class_form,
                        "subject": subject_sid,
                        "students": students_with_marks,
                        "benchmarks": denominators,
                        "errors": row_errors,
                    }
                )
    finally:
        workbook.close()

    return weeks


# -----------------------------------------------------------------------------
# Generate one school-format import file for every populated week
# -----------------------------------------------------------------------------

def generate_week_csvs(workbook_path):
    """Create tab-separated .csv files using the school's exported column order."""
    workbook = load_workbook(
        workbook_path,
        data_only=True,
        read_only=True,
    )

    csv_folder_name = f"csv_{uuid.uuid4().hex}"
    csv_directory = UPLOAD_DIR / csv_folder_name
    csv_directory.mkdir(parents=True, exist_ok=True)

    # Keep this order exactly as shown in the school's exported template.
    headers = [
        "AdmissionNo",
        "StudentName",
        "Class",
        "SubjectID",
        "Homework",
        "Classwork",
        "ClassTest",
        "Project",
        "Attendance",
        "Participation",
        "Effort",
        "Qualitywork",
        "Attitude",
        "Performance",
        "MCQ",
        "Essay",
        "Mixed",
        "Orals",
    ]

    generated_files = []

    try:
        for week_number in range(1, 21):
            sheet_name = f"Week{week_number}"

            if sheet_name not in workbook.sheetnames:
                continue

            sheet = workbook[sheet_name]
            activity = sheet["B2"].value
            class_form = sheet["E2"].value
            subject_sid = sheet["H2"].value

            filename = f"{sheet_name}.csv"
            csv_path = csv_directory / filename
            rows_written = 0

            # The exported school template uses tab-separated columns.
            with open(
            csv_path,
            "w",
            newline="",
            encoding="cp1252"
            ) as csvfile:
                writer = csv.writer(
                csvfile,
                delimiter=","
)
                writer.writerow(headers)

                for row in sheet.iter_rows(
                    min_row=6,
                    max_row=505,
                    min_col=1,
                    max_col=10,
                    values_only=True,
                ):
                    student_id = row[0]
                    student_name = row[1]
                    marks = row[2:10]

                    # Only students with at least one entered mark are exported.
                    if all(mark in (None, "") for mark in marks):
                        continue

                    # Preserve the eight academic marks in their correct order.
                    academic_marks = [
                        "" if mark is None else mark
                        for mark in marks
                    ]

                    # User's rule: all six non-academic grade fields are 1.
                    non_academic_grades = [1, 1, 1, 1, 1, 1]

                    csv_row = [
                        student_id,
                        student_name,
                        class_form,
                        subject_sid,
                        academic_marks[0],  # Homework
                        academic_marks[1],  # Classwork
                        academic_marks[2],  # Class Test
                        academic_marks[3],  # Project
                        *non_academic_grades,
                        academic_marks[4],  # Progressive MCQ
                        academic_marks[5],  # Progressive Essay
                        academic_marks[6],  # Progressive Mixed
                        academic_marks[7],  # Progressive Orals/Project
                    ]

                    writer.writerow(csv_row)
                    rows_written += 1

            if rows_written > 0:
                generated_files.append(
                    {
                        "week": sheet_name,
                        "filename": filename,
                        "folder": csv_folder_name,
                        "path": str(csv_path),
                        "students": rows_written,
                        "activity": activity,
                        "class_form": class_form,
                        "subject": subject_sid,
                    }
                )
            else:
                # Remove the header-only file for an empty week.
                csv_path.unlink(missing_ok=True)
    finally:
        workbook.close()

    return generated_files


# -----------------------------------------------------------------------------
# Main page: accept workbook, analyse it and generate weekly import files
# -----------------------------------------------------------------------------

@results_bp.route("/", methods=["GET", "POST"])
def index():
    global ACTIVE_WORKBOOK, ANALYSIS_RESULT
    result = ANALYSIS_RESULT

    if request.method == "POST":
        if RUN_STATE.get("running"):
            flash("Wait for the current automation to finish before changing sources.", "error")
            return redirect(url_for("results.index"))
        ACTIVE_WORKBOOK = None
        ANALYSIS_RESULT = None
        result = None
        results_url = request.form.get("results_url", "").strip()
        uploaded_file = request.files.get("workbook")

        # The results URL is retained for the user's reference in the report.
        if not valid_http_url(results_url):
            flash(
                "Enter a valid Results Processing URL starting with http:// or https://.",
                "error",
            )
            return redirect(url_for("results.index"))

        if not uploaded_file or not uploaded_file.filename:
            flash("Choose your Excel workbook.", "error")
            return redirect(url_for("results.index"))

        if Path(uploaded_file.filename).suffix.lower() not in ALLOWED_EXTENSIONS:
            flash("Please upload an .xlsx workbook.", "error")
            return redirect(url_for("results.index"))

        safe_filename = secure_filename(uploaded_file.filename)
        saved_path = UPLOAD_DIR / f"{uuid.uuid4().hex}_{safe_filename}"
        uploaded_file.save(saved_path)

        try:
            weeks = inspect_workbook(saved_path)
            generated_files = generate_week_csvs(saved_path)

            result = {
                "results_url": results_url,
                "filename": uploaded_file.filename,
                "saved_name": saved_path.name,
                "weeks": weeks,
                "generated_files": generated_files,
                "total_students": sum(week["students"] for week in weeks),
            }
            ACTIVE_WORKBOOK = saved_path
            ANALYSIS_RESULT = result

            if not weeks:
                flash(
                    "No marks were found in Week1–Week20. Check the weekly sheets.",
                    "error",
                )
            elif any(week["errors"] for week in weeks):
                flash(
                    "CSV files were generated, but some workbook checks found issues. "
                    "Review the validation messages before using the files.",
                    "error",
                )
            else:
                flash(
                    "Workbook analysis and weekly CSV generation completed.",
                    "success",
                )

        except Exception as error:
            flash(f"Could not process the workbook: {error}", "error")

    registry = peace_registry.registry_status(BASE_DIR)
    return render_template(
        "results/index.html",
        result=result,
        peace_sources=peace_browser.load_links(),
        browsers=list_available_browsers(),
        preferred_browser=get_preferred_browser(),
        browser_status=browser_connection_status(),
        suite_url=url_for("suite_home"),
        score_sheet_url=url_for("score_sheet_upload"),
        registry_path=registry.get("path"),
        registry_count=registry.get("count", 0),
    )


# -----------------------------------------------------------------------------
# Launch the selected browser with remote debugging enabled for Playwright
# -----------------------------------------------------------------------------

@results_bp.post("/peace/links")
def peace_links():
    global ACTIVE_WORKBOOK, ANALYSIS_RESULT
    if RUN_STATE.get("running"):
        flash("Wait for the current automation to finish.", "error")
        return redirect(url_for("results.index"))
    action = request.form.get("action")
    sid = request.form.get("sheet_id", "")
    try:
        if action == "register":
            peace_browser.register(request.form.get("sheet_url", ""), request.form.get("sheet_name", ""))
            flash("PEACE link saved. Select it and Fetch and analyze.", "success")
        elif action == "rename":
            peace_browser.rename(sid, request.form.get("rename_name", ""))
            flash("PEACE Sheet renamed locally.", "success")
        elif action == "remove":
            peace_browser.remove(sid)
            if ANALYSIS_RESULT and ANALYSIS_RESULT.get('saved_sheet_id') == sid:
                ANALYSIS_RESULT = None
            flash("Saved link removed locally.", "success")
        elif action in ("open", "fetch"):
            if sid not in peace_browser.load_links():
                raise ValueError("Select a saved PEACE Sheet first.")
            if action == "open":
                peace_browser.open_sheet(sid)
                flash("PEACE Sheet opened in the dedicated browser. Sign into Google with your school account if required.", "success")
            else:
                ACTIVE_WORKBOOK = None
                ANALYSIS_RESULT = None
                result = peace_browser.fetch(sid)
                result['saved_sheet_id'] = sid
                ANALYSIS_RESULT = result
                flash("PEACE Sheet fetched and analyzed. Review the detected class, subject and term.", "success")
        else:
            raise ValueError("Unknown action.")
    except Exception as error:
        flash(f"PEACE Sheet: {error}", "error")
    return redirect(url_for("results.index"))


@results_bp.post("/peace/analyze")
def peace_analyze():
    global ACTIVE_WORKBOOK, ANALYSIS_RESULT
    if RUN_STATE.get("running"):
        flash("Wait for the current automation to finish before changing sources.", "error")
        return redirect(url_for("results.index"))
    ACTIVE_WORKBOOK = None
    ANALYSIS_RESULT = None
    try:
        uploaded = request.files.get("peace_file")
        if not uploaded or not uploaded.filename or Path(uploaded.filename).suffix.lower() != ".xlsx":
            raise ValueError("Choose the original PEACE Sheet downloaded as Microsoft Excel (.xlsx).")
        ANALYSIS_RESULT = peace_connector.analyze_download(None, uploaded.stream)
        flash("PEACE download analyzed. Review the assessment mapping and use the read-only audit or live automation below.", "success")
    except Exception as error:
        flash(f"Could not analyze PEACE download: {error}", "error")
    return redirect(url_for("results.index"))


@results_bp.post("/open-school")
def open_school():
    if RUN_STATE.get("running"):
        flash("Stop or finish the current run before opening another browser page.", "error")
        return redirect(url_for("results.index"))
    login_url = request.form.get("login_url", "").strip()
    browser_id = request.form.get("browser", "").strip()

    if not valid_http_url(login_url) or urlparse(login_url).scheme != "https" or urlparse(login_url).hostname != "isms.gcihs.edu.gh":
        flash("Please enter the HTTPS GCIHS ISMS login URL.", "error")
        return redirect(url_for("results.index"))

    try:
        open_school_browser(login_url, browser_id=browser_id or None)
        status = browser_connection_status()
        label = status.get("browser_label") or "Browser"
        flash(
            f"{label} is open and Playwright is connected through "
            f"127.0.0.1:{status['port']}. Sign in to GCIHS ISMS manually in that browser window.",
            "success",
        )
    except Exception as error:
        flash(f"Could not start the debugging browser: {error}", "error")

    return redirect(url_for("results.index"))


@results_bp.get("/edge-status")
def edge_status():
    return edge_connection_status()


@results_bp.get("/browser-status")
def browser_status():
    return {
        "status": browser_connection_status(),
        "browsers": list_available_browsers(),
        "preferred": get_preferred_browser(),
    }


# -----------------------------------------------------------------------------
# Start and monitor the integrated, sequential ISMS automation
# -----------------------------------------------------------------------------

def _automation_worker(workbook_path, peace_result=None, audit=False, first_week=1, last_week=None):
    global RUN_STATE
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            browser = connect_over_cdp(playwright, timeout=15000)
            page = None
            for context in browser.contexts:
                for tab in context.pages:
                    if urlparse(tab.url).scheme == "https" and urlparse(tab.url).hostname == "isms.gcihs.edu.gh" and urlparse(tab.url).path.endswith("/processresultabridged.php"):
                        page = tab
                        break
                if page:
                    break
            if page is None:
                raise RuntimeError(
                    "The debugging browser is connected, but the GCIHS Results "
                    "Processing page is not open. Open it and sign in first."
                )

            def progress(event):
                with RUN_LOCK:
                    RUN_STATE["events"].append({
                        "time": time.strftime("%H:%M:%S"), **event
                    })
                    RUN_STATE["message"] = event.get("message", RUN_STATE["message"])
                    if event.get("completed_weeks") is not None:
                        RUN_STATE["completed_weeks"] = event["completed_weeks"]
                    if event.get("current") is not None:
                        RUN_STATE["current"] = event["current"]
                    if event.get("total") is not None:
                        RUN_STATE["total"] = event["total"]

            if peace_result is not None:
                summary = peace_sync.process_peace(peace_result, page, progress_callback=progress, audit=audit, first_week=first_week, last_week=last_week, stop=lambda: RUN_STATE.get("stop_requested", False))
            else:
                summary = automation_engine.process_workbook(workbook_path, page, progress_callback=progress)
            with RUN_LOCK:
                RUN_STATE.update({
                    "running": False, "finished": True, "success": True,
                    "message": (f"Read-only audit completed. No submissions. Log: {summary.get('audit_log')}" if audit else f"Automation completed. Verified all processed weeks. Log: {summary.get('audit_log', 'legacy workflow')}"),
                    "summary": summary, "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
    except Exception as error:
        with RUN_LOCK:
            RUN_STATE.update({
                "running": False, "finished": True, "success": False,
                "message": f"AUTOMATION STOPPED: {error}",
                "error": str(error), "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            })


@results_bp.post("/start-automation")
def start_automation():
    global RUN_STATE
    is_peace = bool(ANALYSIS_RESULT and ANALYSIS_RESULT.get("source") == "peace")
    audit = is_peace and request.form.get("mode") == "audit"
    first_week, last_week = 1, None
    if is_peace:
        try:
            peace_sync.validate_source(ANALYSIS_RESULT)
            first_week = int(request.form.get("first_week", "1"))
            last = request.form.get("last_week", "").strip()
            last_week = int(last) if last else None
            if not 1 <= first_week <= (last_week or peace_connector.CONFIG['max_week']) <= peace_connector.CONFIG['max_week']:
                raise ValueError('Invalid week range.')
            if not audit and request.form.get("term_confirm") != "yes":
                raise ValueError('Confirm that ISMS is on the same academic year and term as the PEACE download.')
        except (ValueError, KeyError) as error:
            flash(str(error), "error")
            return redirect(url_for("results.index"))
    elif not ACTIVE_WORKBOOK or not Path(ACTIVE_WORKBOOK).exists():
        flash("Analyze and validate an Excel workbook before starting automation.", "error")
        return redirect(url_for("results.index"))
    if not browser_connection_status()["connected"]:
        flash("Launch the debugging browser and sign in before starting automation.", "error")
        return redirect(url_for("results.index"))
    if ANALYSIS_RESULT and any(week.get("errors") for week in ANALYSIS_RESULT.get("weeks", [])):
        flash("Resolve all workbook validation issues before live processing.", "error")
        return redirect(url_for("results.index"))
    if not audit and request.form.get("authorization", "").strip() != "POPULATE AND SUBMIT":
        flash("Type POPULATE AND SUBMIT to authorize live result submission.", "error")
        return redirect(url_for("results.index"))
    with RUN_LOCK:
        if RUN_STATE.get("running"):
            flash("An automation run is already in progress.", "error")
            return redirect(url_for("results.index"))
        RUN_STATE = {
            "running": True, "finished": False, "success": False,
            "message": "Preparing the selected reconciliation run.", "events": [],
            "stop_requested": False, "peace_run": is_peace, "audit": audit,
            "completed_weeks": [], "started_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": None,
        }
    worker = threading.Thread(
        target=_automation_worker,
        args=(str(ACTIVE_WORKBOOK), deepcopy(ANALYSIS_RESULT) if is_peace else None, audit, first_week, last_week),
        daemon=True,
        name="EduTools-ISMS-Automation",
    )
    worker.start()
    flash("Automation started. Keep this dashboard open to monitor progress.", "success")
    return redirect(url_for("results.index"))


@results_bp.post("/stop-automation")
def stop_automation():
    with RUN_LOCK:
        if RUN_STATE.get("running") and RUN_STATE.get("peace_run"):
            RUN_STATE["stop_requested"] = True
            RUN_STATE["message"] = "Stop requested. An in-flight submission may finish; no new submission will start."
    return redirect(url_for("results.index"))


@results_bp.get("/automation-status")
def automation_status():
    with RUN_LOCK:
        return jsonify(RUN_STATE)


# -----------------------------------------------------------------------------
# Download a generated weekly import file
# -----------------------------------------------------------------------------

@results_bp.get("/download-csv/<folder>/<filename>")
def download_csv(folder, filename):
    # Restrict downloads to generated CSV folders and CSV filenames.
    if not folder.startswith("csv_") or not filename.endswith(".csv"):
        return "Invalid file request", 400

    directory = UPLOAD_DIR / folder

    return send_from_directory(
        directory,
        filename,
        as_attachment=True,
    )


# -----------------------------------------------------------------------------
# Start the local Flask application
# -----------------------------------------------------------------------------

