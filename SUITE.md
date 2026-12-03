# Dual-Module Classroom / PEACE / ISMS Suite

Staff workflow is two deliberate modules — not one Classroom→ISMS button.

**Staff entry:** [/suite](/suite) · **Runbook:** [RUNBOOK.md](RUNBOOK.md)

```
Classroom Marks CSV
        │
        ▼
┌───────────────────────────────────┐
│ Module A — EduTools Score Sheet   │
│ Classroom → map → PEACE           │
│  • Download simplified CSV        │
│  • Download official PEACE XLSX   │
│  • Automate existing PEACE sheet  │
│      preview → download and/or    │
│      push assessment cells online │
└─────────────────┬─────────────────┘
                  │ (same PEACE Google Sheet / official file)
                  ▼
┌───────────────────────────────────┐
│ Module B — GCIHS Results Staff    │
│ PEACE → audit → live ISMS         │
└───────────────────────────────────┘
```

## Module A (this repo)

Route: `/score-sheet`

1. Upload Google Classroom Marks CSV  
2. Map PEACE component slots; resolve ISMS week conflicts if you also want offline weekly CSVs  
3. Choose an outcome:
   - **Download PEACE CSV** — simplified slot layout (archive / manual)
   - **Download official PEACE XLSX** — full scoresheet layout Module B can ingest via manual upload **without Google**
   - **Automate into existing PEACE** — register/select the official Google Sheet link, upload or CDP-fetch Excel, preview cell writes, confirm `POPULATE PEACE`, then:
     - **Apply & download xlsx**, and/or  
     - **Apply & push online** (assignment tag / week / denom / score cells)

Automate mode never submits to ISMS. Only `My Students=true` + `Status=active` rows are targets.

### Matching

- Primary: Student ID from Classroom column C (e.g. `12207-074@gcihs.edu.gh` → `12207-074`)  
- Fallback: surname + first name when IDs differ  
- Column assign: type + week + denominator (never overwrite a different denom)  
- Warnings when Class / Term / Academic year disagree with the live PEACE sheet  

### Browser / CDP expectations (Automate)

- One Chromium debugging browser on port `9222` (`PEACE_CDP_PORT`)  
- **Open in browser** once; **Fetch** / **Push online** reuse that window  
- Profile folder: `edutools_peace_debug_profile/` (local; gitignored)  
- If CDP is unavailable: upload Excel for preview, use **Download** apply path  

## Module B (separate app)

Repo: [GCIHS_Results_Automation_Staff](https://github.com/RaymondAffedzie/GCIHS_Results_Automation_Staff)

Suggested URL when Module A uses `:5000`: http://127.0.0.1:5001 (`PORT=5001`)

1. Launch debugging browser → sign into ISMS  
2. Register / open / fetch the **same** PEACE sheet (or upload the official XLSX from Module A)  
3. Read-only audit → live `POPULATE AND SUBMIT`

No Classroom file enters Module B.

## Shared PEACE-link registry (Phase 3)

Both modules use one file:

| Platform | Default path |
|---|---|
| Windows | `%LOCALAPPDATA%\GCIHS_Staff\my_peace_sheets.json` |
| macOS / Linux | `~/.gcihs_staff/my_peace_sheets.json` |

Override: `PEACE_SHEETS_REGISTRY=/full/path/my_peace_sheets.json`

Legacy per-app `my_peace_sheets.json` is migrated into the shared file on first load.

## Shared conventions

| Concern | Approach |
|---|---|
| Official PEACE layout | Header row 13; students from row 14; assessments K–FV; kinds HW/CW/CT/PW/P-* ; Assignment Tag row 10 |
| Student match | Column-C ID extract + name fallback |
| Safety | Preview/diff before PEACE writes; audit before ISMS; protect inactive/unassigned |
| Hosting | Localhost-only staff apps |
| Entry | `/suite` launcher lists Module A + Module B; `START_SUITE.sh` / `START_SUITE.cmd` |

## Phase status

| Phase | Status |
|---|---|
| 1 Module A download + automate (preview → download) | Done |
| 2 Format bridge (official XLSX + live cell writes + matching polish) | Done |
| 3 Suite polish (single launcher, shared registry, runbook) | Done |

## Out of scope

Classroom API OAuth, cloud hosting, merging Module B into EduTools in the first build, and auto-running ISMS immediately after Classroom mapping.
