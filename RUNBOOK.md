# Staff runbook — Classroom → PEACE → ISMS

Localhost-only. Authorised staff. Do not share credentials, saved links, or browser profiles.

## Ports (when both modules run)

| Module | App | Suggested URL |
|---|---|---|
| A | EduTools Score Sheet | http://127.0.0.1:5000 |
| B | GCIHS Results Automation | http://127.0.0.1:5001 (`PORT=5001`) |

Shared PEACE links: `%LOCALAPPDATA%\GCIHS_Staff\my_peace_sheets.json` (Windows) or `~/.gcihs_staff/my_peace_sheets.json` (macOS/Linux). Override with `PEACE_SHEETS_REGISTRY`.

Debugging browser: one Chromium profile on port `9222` (`PEACE_CDP_PORT`).

---

## End-to-end process

### 0. Prep

1. Install/start each app with its setup scripts (or venv + `pip install -r requirements.txt`).
2. Open the **Staff Suite** page: http://127.0.0.1:5000/suite
3. Confirm CDP and saved-link status on that page.

### 1. Module A — Classroom → PEACE

1. Open **Classroom → PEACE** (`/score-sheet`).
2. Upload Google Classroom Marks CSV.
3. Map PEACE component slots; resolve ISMS week conflicts only if you need offline weekly CSVs.
4. On Export, choose:
   - **Download** simplified CSV and/or **official PEACE XLSX**, and/or
   - **Automate into existing PEACE**:
     1. Save/select the PEACE Google Sheet (shared registry).
     2. **Open in browser** once → sign into Google if needed.
     3. **Fetch** (or upload Excel) → review preview/diff.
     4. Type `POPULATE PEACE` → **Apply & download** and/or **Apply & push online**.
5. Verify PEACE: Assignment Tag (row 10), week (row 11), denom (row 12), scores for active My Students only.

### 2. Handoff

- Use the **same** PEACE sheet (same saved link).
- Do **not** upload Classroom CSVs into Module B.
- Optional: use official XLSX from Module A as Module B manual upload.

### 3. Module B — PEACE → ISMS

1. Start GCIHS on port 5001 if EduTools is on 5000:  
   `set PORT=5001` (Windows) / `PORT=5001 ./START_APPLICATION.sh`
2. Open Module B from the suite page (or http://127.0.0.1:5001).
3. Launch debugging browser → sign into ISMS Results Processing.
4. Select the **same** saved PEACE link → open/fetch (or manual Excel).
5. Read-only **audit** one week; review logs.
6. Only when policy-approved: type `POPULATE AND SUBMIT` → live populate.

### 4. Recovery

| Symptom | Action |
|---|---|
| Extra Chrome windows | Close extras; Open once; Fetch/push reuse CDP |
| No student match | Check column C IDs (`12207-074@…`); name fallback; fix PEACE roster |
| Wrong columns | Preview must show matching week+type+denom or a free column |
| CDP / sign-in | Open in browser; sign in; retry Fetch — or upload Excel |
| Port in use | Run Module B with `PORT=5001` |

---

## Safety reminders

- Preview/diff before PEACE writes; audit before ISMS.
- Protect inactive / non–My Students rows.
- Automate PEACE never submits to ISMS.
- ISMS never reads Classroom CSVs directly.
