# EduTools

A Flask-based web application providing productivity tools for educators.

Built by **iRBbA Devs**.

---

## Modules

| Module | Route | Description |
|---|---|---|
| **Group Generator** | `/group-generator` | Upload a student CSV and generate gender-balanced groups. |
| **Student Picker** | `/student-picker` | Randomly select students from a loaded list. |
| **Classroom Score Sheet** | `/score-sheet` | **Module A** — Classroom → PEACE: map slots, then **download** a generated PEACE file or **automate** scores into an existing official PEACE Google Sheet (preview/diff). Optional offline ISMS weekly CSVs. |
| **PDF Extractor** | `/pdf-extractor` | Convert uploaded PDF files to Markdown, HTML, JSON, or plain text. |

Legacy URLs `/assessment-generator` and `/peace-sheet` redirect to `/score-sheet`.

**Module B** (PEACE → ISMS) lives in the separate [GCIHS Results Automation Staff](https://github.com/RaymondAffedzie/GCIHS_Results_Automation_Staff) app. See [SUITE.md](SUITE.md) for the two-module workflow and shared PEACE link / browser expectations.

### Score Sheet (Module A)

After one Classroom CSV upload, a single mapping session keeps PEACE slots and optional ISMS conflict resolution distinct:

- **PEACE:** assign each assessment to a component slot (Homework 1–10, Classwork, Class Test, Project, progressive MCQ/Essay/Mixed/Oral).
- **ISMS conflicts (optional):** when multiple assessments share the same week and type, resolve with **Sum** or **Reassign** for offline weekly CSV export only — PEACE slots are unchanged.

Export step offers:

1. **Download PEACE CSV** — simplified layout (plus optional ISMS weekly ZIP artifacts).  
2. **Download official PEACE XLSX** — Module-B-readable full scoresheet (no Google required).  
3. **Automate into existing PEACE** — register the sheet link, upload or CDP-fetch Excel, preview matched cell writes, confirm `POPULATE PEACE`, then **download** and/or **push online** (types week/denom/score cells only; works with score-area edit access). Never submits to ISMS.

---

## Requirements

- Python 3.10 or higher
- Java 11 or higher *(required by the PDF Extractor module)*

---

## Installation

```bash
# 1. Clone the repository
git clone https://github.com/RaymondAffedzie/edutools.git
cd edutools

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate      # macOS / Linux
.venv\Scripts\activate         # Windows

# 3. Install Python dependencies
pip install -r requirements.txt
```

---

## Running the App

```bash
# Development server (auto-reload enabled)
flask --app app run --debug

# Or directly
python app.py
```

The app will be available at `http://127.0.0.1:5000`.

### Environment Variables

| Variable | Default | Description |
|---|---|---|
| `SECRET_KEY` | `edutools-dev-secret-2026` | Flask session secret key. **Change this in production.** |
| `PORT` | `5000` | HTTP port when running via `python app.py`. |
| `PEACE_CDP_PORT` | `9222` | Chromium remote-debugging port for optional PEACE Excel fetch. |
| `CHROME_PATH` / `EDGE_PATH` / `BRAVE_PATH` | (auto) | Optional browser executable overrides for CDP fetch. |

> **Security note:** Always set a strong, random `SECRET_KEY` environment variable before deploying to production. Never use the default key in a live environment.

---

## CSV Format Reference

### Group Generator

The input CSV must have four columns in this order (no header required):

```
StudentID, Surname, FirstNames, Sex
```

- `Sex` must be `M` or `F`.

A template file is provided at `templates/Group Generation Template.csv`.

### Classroom Score Sheet

Google Classroom Marks export (supported layout):

| Row | Content |
|---|---|
| 1 | Subject / class title (e.g. `ICT (WW) - 11H1`) |
| 2 | Assessment codes from column E; column A may hold `YEAR 11H1-2026/27` |
| 3 | Max points from column E |
| 4 | Blank |
| 5 | Class average |
| 6+ | Students: A surname, B other names, C email/ID, D average %, E+ scores |

Assessment codes must follow:

```
TERM.WEEK.LESSON.YY/YY - AssessmentType Name
```

Example: `1.3.2.26/27 - Homework 1`

A legacy named-header sheet (`Surname`, `First Name`, `Email Address` on row 1) is still accepted.

---

## Project Structure

```
app.py                  # Main Flask application
score_sheet.py          # Shared Classroom parser + PEACE/ISMS exporters
peace_official.py       # Official PEACE layout plan/apply (Module B–compatible)
peace_links.py          # Saved PEACE Google Sheet registry (shared suite path)
peace_registry.py       # Shared Stage A/B PEACE-link registry helpers
peace_fetch.py          # Optional CDP Excel download of a registered sheet
results_automation.py   # Stage B blueprint (/results/) — PEACE → ISMS
browser_manager.py      # Debugging browser / CDP for Stage B
peace_connector.py      # Official PEACE analyze for Stage B
peace_sync.py           # Live / audit ISMS populate from PEACE
automation_engine.py    # Legacy workbook → ISMS path
SUITE.md                # Dual-stage Classroom / PEACE / ISMS workflow
RUNBOOK.md              # End-to-end staff runbook
START_SUITE.sh/.cmd     # Start unified EduTools (Stage A + Stage B)
requirements.txt        # Python dependencies
static/
  css/
    style.css           # Global stylesheet
  results/              # Stage B dashboard CSS/JS
templates/
  index.html            # Landing page
  suite.html            # Staff Suite home (Stage A + Stage B)
  results/index.html    # Stage B PEACE → ISMS UI
  group_generator.html  # Group Generator UI
  student_picker.html   # Student Picker UI
  score_sheet_upload.html
  score_sheet_mapping.html
  score_sheet_export.html
  pdf_extractor.html    # PDF Extractor UI
flask_session/          # Server-side session storage (auto-created)
```

---

## Third-Party Licenses

This project uses the following open-source libraries. See [NOTICE](NOTICE) for full attribution details.

| Package | Version | License |
|---|---|---|
| Flask | ≥ 3.1.3 | BSD-3-Clause |
| Flask-Session | ≥ 0.8.0 | BSD-3-Clause |
| Werkzeug | ≥ 3.1 | BSD-3-Clause |
| Jinja2 | ≥ 3.1 | BSD-3-Clause |
| MarkupSafe | ≥ 3.0 | BSD-3-Clause |
| itsdangerous | ≥ 2.2 | BSD-3-Clause |
| click | ≥ 8.3 | BSD-3-Clause |
| pandas | ≥ 2.0 | BSD-3-Clause |
| opendataloader-pdf | ≥ 2.2.1 | Apache-2.0 |
| gunicorn | ≥ 22.0 | MIT |
| openpyxl | ≥ 3.1 | MIT |
| playwright | ≥ 1.45 | Apache-2.0 |

The `opendataloader-pdf` package is licensed under the Apache License 2.0. A copy of that license and the required attribution notice are included in the [NOTICE](NOTICE) file as required by the Apache License, Section 4(d).

---

## License

This project is licensed under the **MIT License**. See [LICENSE](LICENSE) for the full text.
