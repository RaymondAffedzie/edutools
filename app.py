import os, io, csv, json, uuid, zipfile, random, tempfile, shutil, glob
from pathlib import Path
from flask import Flask, request, render_template, jsonify, send_file, send_from_directory, session, redirect, url_for, flash
from flask_session import Session
import opendataloader_pdf

import score_sheet as ss
import peace_links
import peace_official
import peace_fetch
import peace_registry
from results_automation import results_bp

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'edutools-dev-secret-2026')
app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024
app.config['SESSION_TYPE'] = 'filesystem'
app.config['SESSION_FILE_DIR'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'flask_session')
os.makedirs(app.config['SESSION_FILE_DIR'], exist_ok=True)
Session(app)

# Stage B (PEACE → ISMS) lives in-process under /results
app.register_blueprint(results_bp)
MODULE_B_URL = os.environ.get('MODULE_B_URL', '/results').rstrip('/') or '/results'

_dl_store = {}
# Larger binary blobs (PEACE xlsx) kept outside the Flask session cookie/files.
_peace_blob_store = {}


# ── Shared helpers ───────────────────────────────────────────────────────────
def fix_name(word):
    return ss.fix_name(word)


# ── Routes ───────────────────────────────────────────────────────────────────
@app.route('/')
def index():
    return render_template('index.html')


@app.route('/suite')
def suite_home():
    """Staff entry listing Stage A (Classroom→PEACE) and Stage B (PEACE→ISMS)."""
    port = int(os.environ.get('PORT', '5000'))
    return render_template(
        'suite.html',
        cdp_ready=peace_fetch.cdp_available(),
        cdp_port=getattr(peace_fetch, 'DEBUG_PORT', 9222),
        registry=peace_registry.registry_status(Path(__file__).resolve().parent),
        module_a_port=port,
        module_b_url=url_for('results.index'),
    )


@app.route('/suite/runbook')
def suite_runbook():
    runbook = Path(__file__).resolve().parent / 'RUNBOOK.md'
    if not runbook.exists():
        return 'Runbook not found.', 404
    return (
        runbook.read_text(encoding='utf-8'),
        200,
        {'Content-Type': 'text/markdown; charset=utf-8'},
    )


# ── Group Generator ──────────────────────────────────────────────────────────
@app.route('/group-generator')
def group_generator():
    return render_template('group_generator.html')


@app.route('/upload', methods=['POST'])
def upload():
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        file = request.files['file']
        if file.filename == '' or not file.filename.lower().endswith('.csv'):
            return jsonify({'error': 'Please upload a valid CSV file'}), 400

        stream = io.StringIO(file.stream.read().decode("UTF8"), newline=None)
        csv_reader = csv.reader(stream)
        students = []
        for row in csv_reader:
            if not row or len(row) < 4:
                continue
            student_id = row[0].strip()
            surname = row[1].strip()
            first_names = row[2].strip()
            sex = row[3].strip().upper()
            if not surname or not first_names or sex not in ['M', 'F']:
                continue
            full_name = f"{surname} {first_names}".strip()
            students.append({"name": full_name, "sex": sex, "id": student_id})

        if not students:
            return jsonify({'error': 'No valid students found. Ensure Sex column contains only M or F.'}), 400
        return jsonify({'success': True, 'students': students, 'count': len(students)})
    except Exception as e:
        return jsonify({'error': f'Error processing file: {str(e)}'}), 500


@app.route('/generate-groups', methods=['POST'])
def generate_groups():
    try:
        data = request.get_json()
        students = data.get('students', [])
        num_groups = int(data.get('num_groups', 2))
        create_extra_group = data.get('create_extra_group', False)

        if not students:
            return jsonify({'error': 'No students loaded'}), 400

        total = len(students)
        max_allowed_groups = total // 2

        if num_groups < 1 or num_groups > max_allowed_groups:
            return jsonify({'error': f'Number of groups must be between 1 and {max_allowed_groups}'}), 400

        base_size = total // num_groups
        remainder = total % num_groups
        random.shuffle(students)
        students_sorted = sorted(students, key=lambda x: x['sex'])
        groups = [[] for _ in range(num_groups)]
        for i, student in enumerate(students_sorted):
            groups[i % num_groups].append(student)

        note = ""
        if create_extra_group and remainder > 0:
            threshold = max(1, (base_size * 2) // 3)
            if remainder >= threshold:
                extra_group = []
                for _ in range(remainder):
                    largest = max(range(num_groups), key=lambda x: len(groups[x]))
                    extra_group.append(groups[largest].pop())
                groups.append(extra_group)
                note = f"Extra group created with {remainder} surplus members"
        elif remainder > 0:
            extra_students = []
            for _ in range(remainder):
                largest = max(range(num_groups), key=lambda x: len(groups[x]))
                extra_students.append(groups[largest].pop())
            random.shuffle(extra_students)
            for i in range(remainder):
                groups[i].append(extra_students[i])

        for group in groups:
            random.shuffle(group)

        formatted = []
        for i, group in enumerate(groups, 1):
            males = sum(1 for s in group if s['sex'] == 'M')
            females = len(group) - males
            formatted.append({
                'number': i, 'size': len(group),
                'males': males, 'females': females,
                'members': [s['name'] for s in group]
            })

        return jsonify({'success': True, 'groups': formatted, 'note': note})
    except Exception as e:
        return jsonify({'error': 'Error generating groups. Please try again.'}), 500


# ── Student Picker ───────────────────────────────────────────────────────────
@app.route('/student-picker')
def student_picker():
    return render_template('student_picker.html')


# ── Legacy Assessment / PEACE routes → Score Sheet ───────────────────────────
@app.route('/assessment-generator')
def assessment_generator():
    return redirect(url_for('score_sheet_upload'), code=302)


@app.route('/peace-sheet', methods=['GET', 'POST'])
@app.route('/peace-sheet/mapping')
@app.route('/peace-sheet/preview', methods=['POST'])
@app.route('/peace-sheet/download', methods=['POST'])
def peace_legacy_redirect():
    return redirect(url_for('score_sheet_upload'), code=302)


@app.route('/parse', methods=['POST'])
@app.route('/generate', methods=['POST'])
def assessment_legacy_api():
    return jsonify({
        'error': 'This endpoint has moved. Use the Classroom Score Sheet module at /score-sheet.'
    }), 410


# ── Classroom Score Sheet (merged PEACE + ISMS) ──────────────────────────────
@app.route('/score-sheet', methods=['GET', 'POST'])
def score_sheet_upload():
    if request.method == 'POST':
        if 'csv_file' not in request.files:
            flash('No file part in the request.', 'error')
            return redirect(url_for('score_sheet_upload'))

        file = request.files['csv_file']
        if file.filename == '':
            flash('No file selected.', 'error')
            return redirect(url_for('score_sheet_upload'))

        if not file.filename.lower().endswith('.csv'):
            flash('Only .csv files are accepted.', 'error')
            return redirect(url_for('score_sheet_upload'))

        try:
            parsed = ss.parse_classroom_csv(file.read())
        except ValueError as e:
            flash(str(e), 'error')
            return redirect(url_for('score_sheet_upload'))

        ss.clear_ss_session(session)
        session['ss_assessments'] = parsed['assessments']
        session['ss_students'] = parsed['students']
        session['ss_student_count'] = parsed['student_count']
        session['ss_detected_term'] = parsed['detected_term']
        session['ss_detected_year'] = parsed['detected_year']
        session['ss_filename'] = file.filename
        session['ss_inferred_class'] = parsed.get('inferred_class', '')
        session['ss_inferred_subject'] = parsed.get('inferred_subject', '')

        return redirect(url_for('score_sheet_mapping'))

    return render_template('score_sheet_upload.html')


@app.route('/score-sheet/mapping', methods=['GET', 'POST'])
def score_sheet_mapping():
    if not session.get('ss_students'):
        flash('Please upload a file first.', 'error')
        return redirect(url_for('score_sheet_upload'))

    assessments = session.get('ss_assessments', [])
    student_count = session.get('ss_student_count', 0)
    detected_term = session.get('ss_detected_term')
    detected_year = session.get('ss_detected_year', '')
    filename = session.get('ss_filename', '')

    term_years = sorted({
        (a['term'], a.get('year_code', ''))
        for a in assessments if a.get('year_code')
    })
    all_years = sorted({ty[1] for ty in term_years if ty[1]})
    all_terms = sorted({ty[0] for ty in term_years})

    # Prefer title-row inference from Classroom Marks; fall back to filename
    name_parts = os.path.splitext(filename)[0].split('_')
    inferred_subject_id = f"{name_parts[0]}-{name_parts[1]}" if len(name_parts) >= 2 else ''
    inferred_class = (
        session.get('ss_inferred_class')
        or (name_parts[2] if len(name_parts) >= 3 else '')
    )
    inferred_subject = session.get('ss_inferred_subject', '')

    if request.method == 'POST':
        meta = {
            'class_name': request.form.get('class_name', '').strip(),
            'academic_year': request.form.get('academic_year', '').strip(),
            'term': request.form.get('term', '').strip(),
            'subject': request.form.get('subject', '').strip(),
            'subject_id': request.form.get('subject_id', '').strip(),
            'class_size': student_count,
        }

        mapping_dict = {}
        for key, value in request.form.items():
            if key.startswith('map_') and value:
                mapping_dict[key[4:]] = value

        # ISMS overrides from conflict resolution (JSON field)
        overrides_raw = request.form.get('isms_overrides_json', '{}')
        try:
            isms_overrides = json.loads(overrides_raw) if overrides_raw else {}
        except json.JSONDecodeError:
            isms_overrides = {}

        errors = []
        for field in ('class_name', 'academic_year', 'term', 'subject'):
            if not meta[field]:
                errors.append(f'"{field.replace("_", " ").title()}" is required.')
        if not meta['subject_id']:
            errors.append('"Subject ID" is required for ISMS weekly exports.')
        if not mapping_dict:
            errors.append('Please map at least one assessment to a PEACE slot.')
        if errors:
            for e in errors:
                flash(e, 'error')
            return redirect(url_for('score_sheet_mapping'))

        session['ss_mapping'] = mapping_dict
        session['ss_isms_overrides'] = isms_overrides
        session['ss_metadata'] = meta
        return redirect(url_for('score_sheet_export'))

    return render_template(
        'score_sheet_mapping.html',
        assessments=assessments,
        student_count=student_count,
        main_sections=ss.PS_MAIN_SECTIONS,
        prog_sections=ss.PS_PROG_SECTIONS,
        detected_term=detected_term,
        detected_year=detected_year,
        term_years=term_years,
        all_years=all_years,
        all_terms=all_terms,
        inferred_class=inferred_class,
        inferred_subject=inferred_subject,
        inferred_subject_id=inferred_subject_id,
        section_to_isms=ss.SECTION_TO_ISMS,
        slot_key_to_section=ss.SLOT_KEY_TO_SECTION,
        all_types=ss.ALL_TYPES,
    )


@app.route('/score-sheet/export')
def score_sheet_export():
    if not session.get('ss_mapping') or not session.get('ss_students'):
        flash('Please complete mapping first.', 'error')
        return redirect(url_for('score_sheet_upload'))

    meta = session.get('ss_metadata', {})
    mapping_dict = session.get('ss_mapping', {})
    assessments = session.get('ss_assessments', [])
    students = session.get('ss_students', [])
    isms_overrides = session.get('ss_isms_overrides', {})

    peace_rows = ss.build_peace_rows(students, assessments, mapping_dict, meta)
    peace_filename = (
        f"{meta.get('class_name', 'CLASS')} PEACE SHEET "
        f"{meta.get('academic_year', '')} {meta.get('term', '')}.csv"
    )

    column_map = ss.build_isms_column_map(assessments, mapping_dict, isms_overrides)
    weeks = sorted({int(cm['output_week']) for cm in column_map})
    plan = session.get('ss_peace_plan')

    return render_template(
        'score_sheet_export.html',
        rows=peace_rows,
        columns=ss.PS_HEADER_ROW,
        filename=peace_filename,
        meta=meta,
        mapping_dict=mapping_dict,
        student_count=session.get('ss_student_count', 0),
        preview_count=len(students),
        isms_weeks=weeks,
        mapped_count=len(mapping_dict),
        peace_links=peace_links.load_links(),
        selected_peace_sid=session.get('ss_peace_sid', ''),
        peace_plan=plan,
        peace_plan_rows=peace_official.plan_summary_rows(plan) if plan else [],
        cdp_ready=peace_fetch.cdp_available(),
        handoff_ready=bool(session.get('ss_peace_applied')),
        module_b_url=url_for('results.index'),
        registry_path=str(peace_links.registry_path()),
    )


@app.route('/score-sheet/download/peace', methods=['POST'])
def score_sheet_download_peace():
    if not session.get('ss_mapping') or not session.get('ss_students'):
        flash('Session expired. Please upload again.', 'error')
        return redirect(url_for('score_sheet_upload'))

    meta = session.get('ss_metadata', {})
    mapping_dict = session.get('ss_mapping', {})
    assessments = session.get('ss_assessments', [])
    students = session.get('ss_students', [])

    csv_bytes, filename = ss.peace_csv_bytes(students, assessments, mapping_dict, meta)
    return send_file(
        io.BytesIO(csv_bytes),
        mimetype='text/csv',
        as_attachment=True,
        download_name=filename,
    )


@app.route('/score-sheet/download/peace-official', methods=['POST'])
def score_sheet_download_peace_official():
    """Phase 2: Module-B-readable official PEACE xlsx from Classroom mapping alone."""
    try:
        if not session.get('ss_mapping') or not session.get('ss_students'):
            raise ValueError('Session expired. Please upload again.')
        meta = session.get('ss_metadata', {})
        mapping_dict = session.get('ss_mapping', {})
        assessments = session.get('ss_assessments', [])
        students = session.get('ss_students', [])
        out, _plan = peace_official.build_official_workbook_bytes(
            students, assessments, mapping_dict, ss.SLOT_KEY_TO_SECTION, meta,
        )
        filename = (
            f"{meta.get('class_name', 'CLASS')} PEACE official "
            f"{meta.get('academic_year', '')} {meta.get('term', '')}.xlsx"
        ).strip()
        return send_file(
            io.BytesIO(out),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=filename,
        )
    except Exception as e:
        flash(str(e), 'error')
        return redirect(url_for('score_sheet_export'))


@app.route('/score-sheet/download/isms', methods=['POST'])
def score_sheet_download_isms():
    if not session.get('ss_mapping') or not session.get('ss_students'):
        flash('Session expired. Please upload again.', 'error')
        return redirect(url_for('score_sheet_upload'))

    meta = session.get('ss_metadata', {})
    mapping_dict = session.get('ss_mapping', {})
    assessments = session.get('ss_assessments', [])
    students = session.get('ss_students', [])
    isms_overrides = session.get('ss_isms_overrides', {})

    weeks_raw = request.form.get('weeks', '')
    if weeks_raw:
        try:
            weeks = [int(w) for w in weeks_raw.split(',') if w.strip()]
        except ValueError:
            weeks = None
    else:
        weeks = None

    try:
        column_map = ss.build_isms_column_map(assessments, mapping_dict, isms_overrides)
        generated = ss.generate_isms_weekly(
            students,
            column_map,
            class_name=meta.get('class_name', ''),
            subject_id=meta.get('subject_id', ''),
            weeks=weeks,
        )
    except ValueError as e:
        flash(str(e), 'error')
        return redirect(url_for('score_sheet_export'))

    if len(generated) == 1:
        g = generated[0]
        return send_file(
            io.BytesIO(g['content'].encode('utf-8-sig')),
            mimetype='text/csv',
            as_attachment=True,
            download_name=g['filename'],
        )

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for g in generated:
            zf.writestr(g['filename'], g['content'].encode('utf-8-sig'))
    zip_buf.seek(0)
    return send_file(
        zip_buf,
        mimetype='application/zip',
        as_attachment=True,
        download_name='weekly_assessments.zip',
    )


@app.route('/score-sheet/download/both', methods=['POST'])
def score_sheet_download_both():
    if not session.get('ss_mapping') or not session.get('ss_students'):
        flash('Session expired. Please upload again.', 'error')
        return redirect(url_for('score_sheet_upload'))

    meta = session.get('ss_metadata', {})
    mapping_dict = session.get('ss_mapping', {})
    assessments = session.get('ss_assessments', [])
    students = session.get('ss_students', [])
    isms_overrides = session.get('ss_isms_overrides', {})

    weeks_raw = request.form.get('weeks', '')
    if weeks_raw:
        try:
            weeks = [int(w) for w in weeks_raw.split(',') if w.strip()]
        except ValueError:
            weeks = None
    else:
        weeks = None

    peace_bytes, peace_name = ss.peace_csv_bytes(
        students, assessments, mapping_dict, meta
    )
    try:
        column_map = ss.build_isms_column_map(assessments, mapping_dict, isms_overrides)
        generated = ss.generate_isms_weekly(
            students,
            column_map,
            class_name=meta.get('class_name', ''),
            subject_id=meta.get('subject_id', ''),
            weeks=weeks,
        )
    except ValueError as e:
        flash(str(e), 'error')
        return redirect(url_for('score_sheet_export'))

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(peace_name, peace_bytes)
        for g in generated:
            zf.writestr(g['filename'], g['content'].encode('utf-8-sig'))
    zip_buf.seek(0)
    return send_file(
        zip_buf,
        mimetype='application/zip',
        as_attachment=True,
        download_name='score_sheet_exports.zip',
    )


def _require_score_session():
    if not session.get('ss_mapping') or not session.get('ss_students'):
        raise ValueError('Session expired. Please upload again.')


def _build_plan_from_xlsx(xlsx_bytes: bytes) -> dict:
    formula_wb, formula_sheet, cached_sheet, _cached_wb = peace_official.load_peace_pair(xlsx_bytes)
    info = peace_official.read_peace_roster(formula_sheet, cached_sheet)
    plan = peace_official.build_write_plan(
        info,
        session.get('ss_students', []),
        session.get('ss_assessments', []),
        session.get('ss_mapping', {}),
        ss.SLOT_KEY_TO_SECTION,
        session.get('ss_metadata', {}),
    )
    peace_official.fill_previous_values(formula_sheet, plan, cached_sheet)
    old_key = session.get('ss_peace_xlsx_key')
    if old_key:
        _peace_blob_store.pop(old_key, None)
    blob_key = str(uuid.uuid4())
    _peace_blob_store[blob_key] = xlsx_bytes
    session['ss_peace_xlsx_key'] = blob_key
    session['ss_peace_plan'] = plan
    # Keep formula workbook path only via bytes; callers reload on apply.
    _ = formula_wb
    return plan


@app.route('/score-sheet/peace-links', methods=['POST'])
def score_sheet_peace_links():
    try:
        _require_score_session()
        action = request.form.get('action', 'register')
        if action == 'register':
            sid = peace_links.register(
                request.form.get('sheet_url', ''),
                request.form.get('sheet_name', ''),
            )
            session['ss_peace_sid'] = sid
            flash(
                'PEACE link saved and selected. Next: Open in browser & sign in, '
                'or upload a Microsoft Excel export and Preview.',
                'success',
            )
        elif action == 'remove':
            peace_links.remove(request.form.get('sheet_id', ''))
            session.pop('ss_peace_sid', None)
            flash('PEACE link removed.', 'success')
        elif action == 'select':
            sid = request.form.get('sheet_id', '')
            if sid not in peace_links.load_links():
                raise ValueError('Select a saved PEACE Sheet first.')
            session['ss_peace_sid'] = sid
            label = peace_links.load_links()[sid].get('label') or sid[-8:]
            flash(
                f'Selected “{label}”. Next: Open in browser (sign in if prompted), '
                'then Fetch — or upload the Excel export and Preview.',
                'success',
            )
        else:
            raise ValueError('Unknown link action.')
    except Exception as e:
        flash(str(e), 'error')
    return redirect(url_for('score_sheet_export'))


@app.route('/score-sheet/peace-open', methods=['POST'])
def score_sheet_peace_open():
    """Launch/focus the debugging browser on the selected PEACE Sheet."""
    try:
        _require_score_session()
        sid = request.form.get('sheet_id') or session.get('ss_peace_sid')
        if not sid or sid not in peace_links.load_links():
            raise ValueError('Select a saved PEACE Sheet first.')
        session['ss_peace_sid'] = sid
        result = peace_fetch.open_peace_sheet(sid)
        flash(result.get('message') or 'Debugging browser opened.', 'success')
    except Exception as e:
        flash(str(e), 'error')
    return redirect(url_for('score_sheet_export'))


@app.route('/score-sheet/peace-plan', methods=['POST'])
def score_sheet_peace_plan():
    """Build a write plan from uploaded PEACE xlsx or browser fetch."""
    try:
        _require_score_session()
        source = request.form.get('source', 'upload')
        xlsx_bytes = None

        if source == 'upload':
            f = request.files.get('peace_file')
            if not f or not f.filename.lower().endswith('.xlsx'):
                raise ValueError('Upload the original PEACE Sheet as Microsoft Excel (.xlsx).')
            xlsx_bytes = f.read()
        elif source == 'fetch':
            sid = request.form.get('sheet_id') or session.get('ss_peace_sid')
            if not sid:
                raise ValueError('Select a saved PEACE Sheet first.')
            session['ss_peace_sid'] = sid
            xlsx_bytes = peace_fetch.fetch_peace_xlsx(sid)
        else:
            raise ValueError('Choose upload or fetch.')

        if not xlsx_bytes:
            raise ValueError('No PEACE workbook data received.')

        plan = _build_plan_from_xlsx(xlsx_bytes)
        if plan['errors']:
            flash(
                'Plan built with blocking issues: ' + '; '.join(plan['errors'][:3]),
                'error',
            )
        elif not plan['writable']:
            if not plan.get('matched_students'):
                flash(
                    'No Classroom students matched the PEACE roster. '
                    'IDs are taken from Classroom column C '
                    '(e.g. 12207-074@gcihs.edu.gh → 12207-074) and must match PEACE Student ID, '
                    'or surname + first name must match.',
                    'error',
                )
            elif not plan.get('column_plans'):
                flash(
                    'Students matched, but no mapped assessments could be assigned to PEACE columns.',
                    'error',
                )
            else:
                flash('No writable mappings against this PEACE sheet.', 'error')
        else:
            extra = ''
            if plan.get('warnings'):
                extra = ' Note: ' + plan['warnings'][0]
            flash(
                f"Preview ready: {plan['matched_students']} students matched, "
                f"{len(plan['column_plans'])} assessment column(s) planned. "
                f'Review the diff, then apply.{extra}',
                'success',
            )
    except Exception as e:
        flash(str(e), 'error')
    return redirect(url_for('score_sheet_export'))


@app.route('/score-sheet/peace-apply', methods=['POST'])
def score_sheet_peace_apply():
    """Apply planned writes: download populated xlsx, or type assessment cells online."""
    try:
        _require_score_session()
        plan = session.get('ss_peace_plan')
        blob_key = session.get('ss_peace_xlsx_key')
        if not plan or not blob_key or blob_key not in _peace_blob_store:
            raise ValueError('Build a PEACE populate preview first.')
        if not plan.get('writable'):
            raise ValueError('Plan is not writable. Fix errors and rebuild the preview.')

        confirm = (request.form.get('confirm_phrase') or '').strip().upper()
        if confirm != 'POPULATE PEACE':
            raise ValueError('Type POPULATE PEACE to confirm writing scores into the sheet workbook.')

        mode = (request.form.get('apply_mode') or 'download').strip().lower()
        meta = session.get('ss_metadata', {})
        filename = (
            f"{meta.get('class_name', 'CLASS')} PEACE populated "
            f"{meta.get('academic_year', '')} {meta.get('term', '')}.xlsx"
        ).strip()

        if mode == 'online':
            sid = request.form.get('sheet_id') or session.get('ss_peace_sid')
            if not sid or sid not in peace_links.load_links():
                raise ValueError('Select a saved PEACE Sheet before pushing online.')
            # Cell-level writes only (week / denom / scores) — no Import/Replace ownership needed
            result = peace_fetch.push_peace_plan_cells(sid, plan)
            session['ss_peace_applied'] = True
            flash(
                (result.get('message') or 'Assessment cells written to PEACE.')
                + ' Next: continue to Stage B (/results/) with the same PEACE sheet.',
                'success',
            )
            return redirect(url_for('score_sheet_export'))

        xlsx_bytes = _peace_blob_store[blob_key]
        workbook, sheet = peace_official.load_peace_workbook(xlsx_bytes, data_only=False)
        out = peace_official.apply_write_plan(workbook, sheet, plan)
        session['ss_peace_applied'] = True
        return send_file(
            io.BytesIO(out),
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=filename,
        )
    except Exception as e:
        flash(str(e), 'error')
        return redirect(url_for('score_sheet_export'))


@app.route('/score-sheet/done', methods=['POST'])
def score_sheet_done():
    key = session.get('ss_peace_xlsx_key')
    if key:
        _peace_blob_store.pop(key, None)
    ss.clear_ss_session(session)
    flash('Score sheet session cleared.', 'success')
    return redirect(url_for('score_sheet_upload'))


@app.route('/download/<key>')
def download(key):
    result = _dl_store.get(key)
    if not result:
        return 'Not found', 404
    content, filename = result
    if isinstance(content, bytes):
        buf = io.BytesIO(content)
    else:
        buf = io.BytesIO(content.encode('utf-8-sig'))
    return send_file(buf, mimetype='text/csv', as_attachment=True, download_name=filename)


# ── PDF Extractor ────────────────────────────────────────────────────────────
ALLOWED_FORMATS = {'markdown', 'json', 'html', 'text'}
FORMAT_EXT = {'markdown': '.md', 'json': '.json', 'html': '.html', 'text': '.txt'}

_extraction_store = {}


def _cleanup_extraction(key):
    entry = _extraction_store.pop(key, None)
    if entry and entry.get('tmp_dir'):
        shutil.rmtree(entry['tmp_dir'], ignore_errors=True)


@app.route('/pdf-extractor')
def pdf_extractor():
    return render_template('pdf_extractor.html')


@app.route('/extract-pdf', methods=['POST'])
def extract_pdf():
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    f = request.files['file']
    if f.filename == '' or not f.filename.lower().endswith('.pdf'):
        return jsonify({'error': 'Please upload a valid PDF file'}), 400

    out_format = request.form.get('format', 'markdown')
    if out_format not in ALLOWED_FORMATS:
        return jsonify({'error': f'Invalid format. Choose from: {", ".join(ALLOWED_FORMATS)}'}), 400

    tmp_dir = tempfile.mkdtemp()
    try:
        safe_name = os.path.basename(f.filename)
        pdf_path = os.path.join(tmp_dir, safe_name)
        f.save(pdf_path)

        out_dir = os.path.join(tmp_dir, 'output')
        os.makedirs(out_dir)

        opendataloader_pdf.convert(
            input_path=[pdf_path],
            output_dir=out_dir,
            format=out_format,
            image_output='external',
            quiet=True,
        )

        ext = FORMAT_EXT[out_format]
        output_files = glob.glob(os.path.join(out_dir, '**', f'*{ext}'), recursive=True)
        if not output_files:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return jsonify({'error': 'Extraction produced no output. Is Java 11+ installed?'}), 500

        main_file = output_files[0]
        with open(main_file, 'r', encoding='utf-8') as fh:
            content = fh.read()

        image_files = []
        image_dir_name = None
        for d in sorted(Path(out_dir).rglob('*')):
            if d.is_file() and d.suffix.lower() in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'):
                rel = str(d.relative_to(out_dir))
                image_files.append(rel)
                if image_dir_name is None:
                    image_dir_name = str(d.parent.relative_to(out_dir))

        extraction_key = str(uuid.uuid4())
        stem = os.path.splitext(safe_name)[0]
        dl_filename = f"{stem}{ext}"

        _extraction_store[extraction_key] = {
            'tmp_dir': tmp_dir,
            'out_dir': out_dir,
            'main_file': main_file,
            'content': content,
            'filename': dl_filename,
            'format': out_format,
            'images': image_files,
            'image_dir': image_dir_name,
        }

        _dl_store[extraction_key] = (content, dl_filename)

        preview_content = content
        if image_files:
            for img_rel in image_files:
                serve_url = f'/extraction-image/{extraction_key}/{img_rel}'
                preview_content = preview_content.replace(img_rel, serve_url)

        return jsonify({
            'success': True,
            'content': preview_content,
            'raw_content': content,
            'download_key': extraction_key,
            'format': out_format,
            'filename': dl_filename,
            'image_count': len(image_files),
            'images': image_files,
        })
    except Exception as e:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return jsonify({'error': f'Extraction failed: {str(e)}'}), 500


@app.route('/extraction-image/<key>/<path:img_path>')
def serve_extraction_image(key, img_path):
    entry = _extraction_store.get(key)
    if not entry:
        return 'Not found', 404
    safe_path = os.path.normpath(img_path)
    if safe_path.startswith('..') or os.path.isabs(safe_path):
        return 'Forbidden', 403
    full_path = os.path.join(entry['out_dir'], safe_path)
    if not os.path.isfile(full_path):
        return 'Not found', 404
    directory = os.path.dirname(full_path)
    filename = os.path.basename(full_path)
    return send_from_directory(directory, filename)


@app.route('/download-extraction-zip/<key>')
def download_extraction_zip(key):
    entry = _extraction_store.get(key)
    if not entry:
        return 'Not found', 404

    zip_buf = io.BytesIO()
    out_dir = entry['out_dir']
    with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(out_dir):
            for fname in files:
                abs_path = os.path.join(root, fname)
                arc_name = os.path.relpath(abs_path, out_dir)
                zf.write(abs_path, arc_name)

    zip_buf.seek(0)
    stem = os.path.splitext(entry['filename'])[0]
    return send_file(zip_buf, mimetype='application/zip',
                     as_attachment=True, download_name=f'{stem}_extraction.zip')


@app.route('/cleanup-extraction/<key>', methods=['POST'])
def cleanup_extraction(key):
    _cleanup_extraction(key)
    return jsonify({'ok': True})


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    # Playwright sync CDP (Stage B fetch / live ISMS) is not safe under Flask's
    # threaded request workers — matches the standalone GCIHS Module B server.
    app.run(
        host='127.0.0.1',
        port=port,
        debug=False,
        threaded=False,
        use_reloader=False,
    )
