# Experiment database (Azure SQL)

The Flutter app never talks to SQL directly. All participant / trial / assessment /
session reads and writes go through HTTPS routes under `/data/*` on this App Service.

## Schema

Your live DB already has `Participants`, `Trials`, `Assessments`, `Sessions`.

**Required one-time fix** if bootstrap logs `Invalid column name 'ClientInstallId'`:
run [`sql/002_add_client_install_id.sql`](../sql/002_add_client_install_id.sql) in Azure Query editor.

Fresh databases can instead run [`sql/001_experiment_schema.sql`](../sql/001_experiment_schema.sql).

`Participants` must include **`ClientInstallId`** (unique) — the app identity key.

`Participants.Condition` (`real` | `control`) is stored on the server. Bootstrap assigns it randomly with equal probability when creating a participant. Existing assignments are retained. Progress exposes the corresponding `training_mode`.

Compatible live nuances (no code change needed):
- `Sessions.DurationSeconds` as `int` is fine
- `Assessments.Phase` as `nvarchar(10)` is fine

## App Service configuration

Set one of:

1. **Preferred:** `AZURE_SQL_CONNECTION_STRING`  
   Example ODBC string:

   ```
   Driver={ODBC Driver 18 for SQL Server};Server=tcp:YOUR_SERVER.database.windows.net,1433;Database=YOUR_DB;Uid=YOUR_USER;Pwd=YOUR_PASSWORD;Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;
   ```

2. Or discrete vars: `SQL_SERVER`, `SQL_DATABASE`, `SQL_USER`, `SQL_PASSWORD`  
   Optional: `SQL_DRIVER` (default `ODBC Driver 18 for SQL Server`).

The App Service Python runtime must have **ODBC Driver 18 for SQL Server** installed
(or use a custom startup / container that includes it). `pyodbc` is listed in
`requirements.txt`.

## API

| Method | Path | Body / query |
|--------|------|----------------|
| POST | `/data/bootstrap` | `{ "client_install_id": "<uuid>" }` |
| POST | `/data/research-admin/activate` | `{ client_install_id, password }` |
| GET | `/data/progress?client_install_id=<uuid>` | — |
| POST | `/data/assessments` | `{ client_install_id, trial_id, phase, heartbeat_score?, questionnaire_score?, relax_mean_hr_bpm?, relax_hrv_rmssd?, relax_ibi_cv?, relax_duration_seconds?, relax_peaks_count? }` |
| POST | `/data/sessions` | `{ client_install_id, trial_id, session_number, score, ... }` |
| PATCH | `/data/participants/me` | `{ client_install_id, first_name?, last_name?, phone?, name?, age? }` |
| POST | `/data/appreciations` | `{ client_install_id, trial_id, phase: before\|after, answers }` |
| PUT | `/data/session-schedule` | `{ client_install_id, trial_id, slots: [{ trail_step, scheduled_at_utc, local_wall_time, duration_minutes }] }` |

Prep migrations: [`sql/003_prep_profile_appreciations_schedules.sql`](../sql/003_prep_profile_appreciations_schedules.sql)
(adds `FirstName`/`LastName`/`Phone`, `Appreciations`, `SessionSchedules`).

Assessment relax vitals: [`sql/004_assessment_relax_vitals.sql`](../sql/004_assessment_relax_vitals.sql)
(adds `RelaxMeanHrBpm`, `RelaxHrvRmssd`, `RelaxIbiCv`, `RelaxDurationSeconds`, `RelaxPeaksCount`).

Session schedule times are stored as UTC plus Israel wall-clock (`Asia/Jerusalem`). Apply [migration 006](../sql/006_assessment_schedule_minutes.sql) before deploying support for five-minute PRE/POST schedules. Existing seven-minute schedules and older clients remain supported.

Current assessments submit aggregate scores and accepted recordings. The optional relax vitals remain available to older clients and previously stored values are preserved when omitted.

Progress JSON never includes `condition`. It includes neutral `training_mode`:

- `"ppg"` when Condition is `real` (finger PPG training sessions)
- `"audio"` when Condition is `control` (external beep-counting sessions)

Prep, PRE, and POST are identical for both arms; only training sessions (trail 2–9) differ.

Trail steps: `1` = PRE, `2–9` = sessions 1–8, `10` = POST.

## Research administrator data

Apply [migration 005](../sql/005_research_admin.sql) and configure `RESEARCH_ADMIN_PASSWORD` in Azure App Service before deploying this backend. Release the updated app after the backend. Activation returns `is_research_admin: true` after marking the participant in SQL. The flag applies to existing and future records linked to that participant and remains set after the app exits administrator mode.

Filter research exports with `Participants.IsResearchAdmin = 0`. Any QA records created before this feature require separate review. The administrator's training override lives in the app. A legacy `training_mode` value in a profile request is ignored.


## Recordings for completed stages

Apply [migration 007](../sql/007_stage_measurements.sql) before deploying the backend that accepts stage recordings. Both `POST /data/assessments` and `POST /data/sessions` accept an optional ordered `measurements` array. Each accepted recording contains its round index, kind, duration in seconds, FPS, signal start offset, normalized signal and real peaks. Peak times are seconds relative to the start of the trimmed signal. Optional peak-window bounds are seconds relative to the original video.

The existing stage upsert writes `MeasurementsJson` together with the scores and progress in one transaction. A new completed attempt replaces its stage snapshot. Audio-control clients send an empty array. Legacy clients omit the property and write a score-only snapshot. Incomplete stages do not call the save endpoints.

Updated clients request `include_vitals=false` on `/process_video`. That response retains the signal, peaks, timing and quality label. BPM is calculated in the app as needed for scoring, and neither BPM nor HRV is part of the measurement JSON. Legacy uploads still receive derived vitals. Model input features remain unchanged.


## Research questionnaire battery

Apply [migration 008](../sql/008_research_questionnaires.sql) before deploying questionnaire support. `GET /data/research-questionnaires` loads the current phase and draft. `PUT /data/research-questionnaires` saves the current answer snapshot, next section index, and a submit flag. Use the same installation identifier as the experiment APIs. Submitted answers are read-only, and retries return the existing submission. Only a submitted closing battery completes the trial after POST.

`ResearchQuestionnaires` has one row per `(TrialId, Phase)` with typed item columns. The trial links to `Participants.Id`. Join to `Participants.Phone` to locate a participant for an authorized export, and include only submitted rows with `Participants.IsResearchAdmin = 0` in the study analysis. Previous `Appreciations` rows remain separate. The versioned catalog defines the localized text, phase membership, stable item identifiers, answer values and conditional fields.
