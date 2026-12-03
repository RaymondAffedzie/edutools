# Staff runbook — Classroom → PEACE → ISMS

Localhost-only. Authorised staff. Do not share credentials, saved links, or browser profiles.

**One EduTools process** covers both stages. Do not start a second GCIHS server.

| Stage | Path | Suggested URL |
|---|---|---|
| Suite home | `/suite` | http://127.0.0.1:5000/suite |
| A — Classroom → PEACE | `/score-sheet` | http://127.0.0.1:5000/score-sheet |
| B — PEACE → ISMS | `/results/` | http://127.0.0.1:5000/results/ |

Shared PEACE links: `%LOCALAPPDATA%\GCIHS_Staff\my_peace_sheets.json` (Windows) or `~/.gcihs_staff/my_peace_sheets.json` (macOS/Linux). Override with `PEACE_SHEETS_REGISTRY`.

Debugging browser: one Chromium debugging browser on port `9222` (`PEACE_CDP_PORT`). For Stage B, use **Launch debugging browser** on `/results/` and sign into ISMS. Always launch it from Step 01 (not a normal Chrome window). If Fetch reports no Playwright-visible tabs, close that debugging window completely and Launch again.

---

## End-to-end process

### 0. Prep

1. Install EduTools (`pip install -r requirements.txt`; Playwright browsers as needed).
2. Start EduTools once (`python app.py` or your usual start script).
3. Open **Staff Suite**: http://127.0.0.1:5000/suite

### 1. Stage A — Classroom → PEACE

1. Open **Classroom → PEACE** (`/score-sheet`).
2. Upload Google Classroom Marks CSV.
3. Map PEACE component slots; resolve ISMS week conflicts only if you need offline weekly CSVs.
4. On Export, choose download and/or **Automate into existing PEACE**:
   - Save/select the PEACE Google Sheet (shared registry).
   - **Open in browser** once → sign into Google if needed.
   - **Fetch** (or upload Excel) → review preview/diff.
   - Type `POPULATE PEACE` → **Apply & download** and/or **Apply & push online**.
5. Verify PEACE: Assignment Tag (row 10), week (row 11), denom (row 12), scores for active My Students only.

### 2. Handoff (same app)

- Click **Continue to PEACE → ISMS** (or open Stage B from Suite).
- Use the **same** saved PEACE sheet.
- Do **not** upload Classroom CSVs into Stage B.

### 3. Stage B — PEACE → ISMS

1. On `/results/`, launch debugging browser → sign into ISMS Results Processing.
2. Select the **same** saved PEACE link → open/fetch (or manual Excel / official XLSX from Stage A).
3. Read-only **audit** one week; review logs.
4. Only when policy-approved: type `POPULATE AND SUBMIT` → live populate.

### 4. Recovery

| Symptom | Action |
|---|---|
| Extra Chrome windows | Close extras; Open once; reuse CDP |
| No student match | Check column C IDs; name fallback; fix PEACE roster |
| Wrong columns | Preview must show matching week+type+denom |
| CDP / sign-in | Open browser on Stage B; sign in; retry Fetch — or upload Excel |

---

## Safety reminders

- Preview/diff before PEACE writes; audit before ISMS.
- Protect inactive / non–My Students rows.
- Stage A never submits to ISMS.
- Stage B never reads Classroom CSVs.
