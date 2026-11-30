# Dual-Module Classroom / PEACE / ISMS Suite

Staff workflow is two deliberate modules — not one Classroom→ISMS button.

```
Classroom Marks CSV
        │
        ▼
┌───────────────────────────────┐
│ Module A — EduTools Score Sheet│
│ Classroom → map → PEACE        │
│  • Download generated PEACE    │
│  • Automate into existing sheet│
└───────────────┬───────────────┘
                │ (same PEACE Google Sheet)
                ▼
┌───────────────────────────────┐
│ Module B — GCIHS Results Staff │
│ PEACE → audit → live ISMS      │
└───────────────────────────────┘
```

## Module A (this repo)

Route: `/score-sheet`

1. Upload Google Classroom Marks CSV  
2. Map PEACE component slots; resolve ISMS week conflicts if you also want offline weekly CSVs  
3. Choose an outcome:
   - **Download generated PEACE** — simplified CSV (and optional ISMS weekly CSVs as side artifacts)
   - **Automate into existing PEACE** — register/select the official PEACE Google Sheet link, upload or CDP-fetch the Excel export, preview cell writes (student ID match, HW/CW/CT/PW/progressive columns with WeekN + denominator), confirm `POPULATE PEACE`, download populated `.xlsx` for Import/Replace in Google Sheets

Automate mode never submits to ISMS. Only `My Students=true` + `Status=active` rows are targets.

### Browser / CDP expectations (Automate)

- Optional Chromium debugging browser on port `9222` (`PEACE_CDP_PORT`) for File → Download → Microsoft Excel fetch  
- Profile folder: `edutools_peace_debug_profile/` (local; gitignored)  
- Saved links: `my_peace_sheets.json` (same idea as Module B)  
- If CDP is unavailable, upload a manual `.xlsx` export of the official scoresheet  

## Module B (separate app)

Repo: [GCIHS_Results_Automation_Staff](https://github.com/RaymondAffedzie/GCIHS_Results_Automation_Staff)

1. Launch debugging browser → sign into ISMS  
2. Register / open / fetch the **same** PEACE sheet (or manual Excel upload)  
3. Read-only audit → live `POPULATE AND SUBMIT`

No Classroom file enters Module B. After Module A automate, refresh/fetch the sheet in Module B.

## Shared conventions

| Concern | Approach |
|---|---|
| Official PEACE layout | Header row 13; students from row 14; assessments K–FV; kinds HW/CW/CT/PW/P-* |
| Student match | Student ID = email local-part |
| Safety | Preview/diff before PEACE writes; audit before ISMS; protect inactive/unassigned |
| Hosting | Localhost-only staff apps |

## Out of scope

Classroom API OAuth, cloud hosting, merging Module B into EduTools in the first build, and auto-running ISMS immediately after Classroom mapping.
