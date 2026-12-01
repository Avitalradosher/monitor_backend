"""Experiment domain services: participants, trials, assessments, sessions."""

from __future__ import annotations

import json
import logging
from secrets import choice
from datetime import datetime, timezone
from typing import Any

from db import get_connection, row_to_dict
from stage_measurements import serialize_measurements

logger = logging.getLogger(__name__)

STATUSES = {
    "not_started",
    "pre_assessment",
    "training",
    "post_assessment",
    "completed",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _next_participant_code(cursor) -> str:
    cursor.execute(
        """
        SELECT TOP 1 ParticipantCode
        FROM Participants
        ORDER BY Id DESC
        """
    )
    row = cursor.fetchone()
    if not row or not row[0]:
        return "P001"
    raw = str(row[0]).strip().upper()
    digits = "".join(ch for ch in raw if ch.isdigit())
    n = int(digits) + 1 if digits else 1
    return f"P{n:03d}"


def _compute_trail_step(
    has_pre: bool,
    has_post: bool,
    completed_sessions: list[int],
) -> int:
    if not has_pre:
        return 1
    for session_number in range(1, 9):
        if session_number not in completed_sessions:
            # trail steps 2..9 map to sessions 1..8
            return session_number + 1
    if not has_post:
        return 10
    return 10  # completed; client uses status


def _training_mode_from_condition(condition: str | None) -> str:
    """Neutral client field: never expose real/control wording."""
    if (condition or "").strip().lower() == "control":
        return "audio"
    return "ppg"


def _progress_payload(
    *,
    participant_code: str,
    trial_id: int,
    status: str,
    current_session: int,
    has_pre: bool,
    has_post: bool,
    completed_sessions: list[int],
    condition: str | None = None,
    has_before_questionnaire: bool = False,
) -> dict[str, Any]:
    trail_step = _compute_trail_step(has_pre, has_post, completed_sessions)
    return {
        "participant_code": participant_code,
        "trial_id": trial_id,
        "status": status,
        "current_session": current_session,
        "trail_step": trail_step,
        "completed_session_numbers": sorted(completed_sessions),
        "has_pre_assessment": has_pre,
        "has_post_assessment": has_post,
        "has_before_questionnaire": has_before_questionnaire,
        "needs_after_questionnaire": has_post and status != "completed",
        "training_mode": _training_mode_from_condition(condition),
        # Condition intentionally omitted
    }


def _load_progress(cursor, participant_id: int) -> dict[str, Any] | None:
    cursor.execute(
        """
        SELECT Id, ParticipantCode, Condition
        FROM Participants
        WHERE Id = ?
        """,
        participant_id,
    )
    participant = row_to_dict(cursor, cursor.fetchone())
    if not participant:
        return None

    cursor.execute(
        """
        SELECT TOP 1 Id, Status, CurrentSession
        FROM Trials
        WHERE ParticipantId = ?
        ORDER BY Id DESC
        """,
        participant_id,
    )
    trial = row_to_dict(cursor, cursor.fetchone())
    if not trial:
        return None

    trial_id = int(trial["Id"])
    cursor.execute(
        """
        SELECT Phase FROM Assessments WHERE TrialId = ?
        """,
        trial_id,
    )
    phases = {str(r[0]).lower() for r in cursor.fetchall()}

    cursor.execute(
        """
        SELECT SessionNumber FROM Sessions WHERE TrialId = ?
        """,
        trial_id,
    )
    completed = [int(r[0]) for r in cursor.fetchall()]

    cursor.execute(
        """SELECT 1 FROM dbo.ResearchQuestionnaires
           WHERE TrialId = ? AND Phase = N'before' AND SubmittedAt IS NOT NULL""",
        trial_id,
    )
    has_before_questionnaire = cursor.fetchone() is not None

    return _progress_payload(
        participant_code=str(participant["ParticipantCode"]),
        trial_id=trial_id,
        status=str(trial["Status"]),
        current_session=int(trial["CurrentSession"] or 0),
        has_pre="pre" in phases,
        has_post="post" in phases,
        completed_sessions=completed,
        has_before_questionnaire=has_before_questionnaire,
        condition=str(participant.get("Condition") or ""),
    )


def _find_participant_id(cursor, client_install_id: str) -> int | None:
    cursor.execute(
        "SELECT Id FROM Participants WHERE ClientInstallId = ?",
        client_install_id,
    )
    row = cursor.fetchone()
    return int(row[0]) if row else None


def bootstrap_participant(client_install_id: str) -> dict[str, Any]:
    client_install_id = (client_install_id or "").strip()
    if not client_install_id:
        raise ValueError("client_install_id is required")

    with get_connection() as conn:
        cursor = conn.cursor()
        participant_id = _find_participant_id(cursor, client_install_id)
        if participant_id is not None:
            progress = _load_progress(cursor, participant_id)
            if progress:
                return progress
            # Participant exists but no trial — create one
        else:
            code = _next_participant_code(cursor)
            condition = choice(("real", "control"))
            cursor.execute(
                """
                INSERT INTO Participants (ClientInstallId, ParticipantCode, Condition)
                OUTPUT INSERTED.Id
                VALUES (?, ?, ?)
                """,
                client_install_id,
                code,
                condition,
            )
            participant_id = int(cursor.fetchone()[0])

        cursor.execute(
            """
            INSERT INTO Trials (ParticipantId, Status, CurrentSession, StartedAt)
            OUTPUT INSERTED.Id
            VALUES (?, ?, 0, ?)
            """,
            participant_id,
            "pre_assessment",
            _utcnow(),
        )
        trial_id = int(cursor.fetchone()[0])
        cursor.execute(
            "SELECT ParticipantCode, Condition FROM Participants WHERE Id = ?",
            participant_id,
        )
        row = cursor.fetchone()
        code = str(row[0])
        condition = str(row[1] or "")
        return _progress_payload(
            participant_code=code,
            trial_id=trial_id,
            status="pre_assessment",
            current_session=0,
            has_pre=False,
            has_post=False,
            completed_sessions=[],
            condition=condition,
        )


def get_progress(client_install_id: str) -> dict[str, Any] | None:
    client_install_id = (client_install_id or "").strip()
    if not client_install_id:
        raise ValueError("client_install_id is required")

    with get_connection() as conn:
        cursor = conn.cursor()
        participant_id = _find_participant_id(cursor, client_install_id)
        if participant_id is None:
            return None
        return _load_progress(cursor, participant_id)


def mark_research_admin(client_install_id: str) -> None:
    if not isinstance(client_install_id, str) or not client_install_id.strip():
        raise ValueError("client_install_id is required")

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            UPDATE Participants
            SET IsResearchAdmin = 1
            OUTPUT INSERTED.Id
            WHERE ClientInstallId = ?
            """,
            client_install_id.strip(),
        )
        if cursor.fetchone() is None:
            raise LookupError("participant not found")


def update_participant_profile(
    client_install_id: str,
    *,
    name: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
    phone: str | None = None,
    age: int | None = None,
) -> dict[str, Any]:
    client_install_id = (client_install_id or "").strip()
    if not client_install_id:
        raise ValueError("client_install_id is required")

    with get_connection() as conn:
        cursor = conn.cursor()
        participant_id = _find_participant_id(cursor, client_install_id)
        if participant_id is None:
            raise LookupError("participant not found")

        fn = first_name.strip() if isinstance(first_name, str) else None
        ln = last_name.strip() if isinstance(last_name, str) else None
        if first_name is not None:
            cursor.execute(
                "UPDATE Participants SET FirstName = ? WHERE Id = ?",
                fn or None,
                participant_id,
            )
        if last_name is not None:
            cursor.execute(
                "UPDATE Participants SET LastName = ? WHERE Id = ?",
                ln or None,
                participant_id,
            )
        if phone is not None:
            cursor.execute(
                "UPDATE Participants SET Phone = ? WHERE Id = ?",
                phone.strip() or None,
                participant_id,
            )

        # Keep legacy Name in sync when first/last provided, else honor name.
        if first_name is not None or last_name is not None:
            cursor.execute(
                "SELECT FirstName, LastName FROM Participants WHERE Id = ?",
                participant_id,
            )
            names = cursor.fetchone()
            combined = " ".join(
                part for part in [(names[0] or "").strip(), (names[1] or "").strip()] if part
            )
            cursor.execute(
                "UPDATE Participants SET Name = ? WHERE Id = ?",
                combined or None,
                participant_id,
            )
        elif name is not None:
            cursor.execute(
                "UPDATE Participants SET Name = ? WHERE Id = ?",
                name.strip() or None,
                participant_id,
            )

        if age is not None:
            cursor.execute(
                "UPDATE Participants SET Age = ? WHERE Id = ?",
                age,
                participant_id,
            )
        progress = _load_progress(cursor, participant_id)
        if not progress:
            raise LookupError("trial not found")
        return progress


def save_appreciation(
    *,
    client_install_id: str,
    trial_id: int,
    phase: str,
    answers: list[Any] | dict[str, Any],
) -> dict[str, Any]:
    phase = (phase or "").strip().lower()
    if phase not in {"before", "after"}:
        raise ValueError("phase must be 'before' or 'after'")
    answers_json = json.dumps(answers, ensure_ascii=False)

    with get_connection() as conn:
        cursor = conn.cursor()
        participant_id = _assert_trial_owned(cursor, client_install_id, trial_id)
        now = _utcnow()
        cursor.execute(
            """
            MERGE Appreciations AS target
            USING (SELECT ? AS TrialId, ? AS Phase) AS source
            ON target.TrialId = source.TrialId AND target.Phase = source.Phase
            WHEN MATCHED THEN
                UPDATE SET AnswersJson = ?, UpdatedAt = ?
            WHEN NOT MATCHED THEN
                INSERT (TrialId, Phase, AnswersJson, CreatedAt, UpdatedAt)
                VALUES (?, ?, ?, ?, ?);
            """,
            trial_id,
            phase,
            answers_json,
            now,
            trial_id,
            phase,
            answers_json,
            now,
            now,
        )
        progress = _load_progress(cursor, participant_id)
        if not progress:
            raise LookupError("trial not found")
        return progress


def replace_session_schedule(
    *,
    client_install_id: str,
    trial_id: int,
    slots: list[dict[str, Any]],
) -> dict[str, Any]:
    if len(slots) != 10:
        raise ValueError("exactly 10 schedule slots are required")

    normalized: list[tuple[int, datetime, str, int, str]] = []
    seen_steps: set[int] = set()
    for raw in slots:
        trail_step = int(raw["trail_step"])
        if trail_step < 1 or trail_step > 10:
            raise ValueError("trail_step must be 1..10")
        if trail_step in seen_steps:
            raise ValueError(f"duplicate trail_step {trail_step}")
        seen_steps.add(trail_step)

        is_assessment = trail_step in (1, 10)
        duration = int(raw.get("duration_minutes") or (5 if is_assessment else 2))
        if is_assessment and duration not in (5, 7):
            raise ValueError("trail steps 1 and 10 must be 5 minutes (7 for legacy clients)")
        if not is_assessment and duration != 2:
            raise ValueError("trail steps 2-9 must be 2 minutes")

        local_wall = str(raw.get("local_wall_time") or "").strip()
        if not local_wall:
            raise ValueError("local_wall_time is required (YYYY-MM-DDTHH:mm)")
        tz_id = str(raw.get("timezone_id") or "Asia/Jerusalem").strip() or "Asia/Jerusalem"

        scheduled_raw = raw.get("scheduled_at_utc")
        if isinstance(scheduled_raw, datetime):
            scheduled_at = scheduled_raw.replace(tzinfo=None) if scheduled_raw.tzinfo else scheduled_raw
        else:
            text = str(scheduled_raw or "").strip().replace("Z", "+00:00")
            try:
                dt = datetime.fromisoformat(text)
            except ValueError as exc:
                raise ValueError(f"invalid scheduled_at_utc: {scheduled_raw}") from exc
            scheduled_at = dt.replace(tzinfo=None) if dt.tzinfo else dt

        normalized.append((trail_step, scheduled_at, local_wall, duration, tz_id))

    if seen_steps != set(range(1, 11)):
        raise ValueError("schedule must include trail steps 1 through 10")

    with get_connection() as conn:
        cursor = conn.cursor()
        participant_id = _assert_trial_owned(cursor, client_install_id, trial_id)
        cursor.execute("DELETE FROM SessionSchedules WHERE TrialId = ?", trial_id)
        for trail_step, scheduled_at, local_wall, duration, tz_id in normalized:
            cursor.execute(
                """
                INSERT INTO SessionSchedules
                    (TrialId, TrailStep, ScheduledAtUtc, LocalWallTime, DurationMinutes, TimeZoneId)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                trial_id,
                trail_step,
                scheduled_at,
                local_wall,
                duration,
                tz_id,
            )
        progress = _load_progress(cursor, participant_id)
        if not progress:
            raise LookupError("trial not found")
        return progress


def save_assessment(
    *,
    client_install_id: str,
    trial_id: int,
    phase: str,
    heartbeat_score: float | None,
    questionnaire_score: float | None,
    measurements: list | None = None,
    require_baseline: bool = False,
    relax_mean_hr_bpm: float | None = None,
    relax_hrv_rmssd: float | None = None,
    relax_ibi_cv: float | None = None,
    relax_duration_seconds: float | None = None,
    relax_peaks_count: int | None = None,
) -> dict[str, Any]:
    phase = (phase or "").strip().lower()
    if phase not in {"pre", "post"}:
        raise ValueError("phase must be 'pre' or 'post'")

    measurements_json = serialize_measurements(
        measurements, kinds=("count", "match"), max_index=9,
    )

    with get_connection() as conn:
        cursor = conn.cursor()
        participant_id = _assert_trial_owned(cursor, client_install_id, trial_id)

        if phase == "pre" and require_baseline:
            cursor.execute(
                """SELECT 1 FROM dbo.Participants
                   WHERE Id = ? AND (IsResearchAdmin = 1
                       OR EXISTS (SELECT 1 FROM dbo.Assessments
                                  WHERE TrialId = ? AND Phase = N'pre')
                       OR EXISTS (SELECT 1 FROM dbo.ResearchQuestionnaires
                                  WHERE TrialId = ? AND Phase = N'before'
                                    AND SubmittedAt IS NOT NULL))""",
                participant_id, trial_id, trial_id,
            )
            if cursor.fetchone() is None:
                raise ValueError("complete the baseline questionnaire first")

        cursor.execute(
            """
            MERGE Assessments WITH (HOLDLOCK) AS target
            USING (SELECT ? AS TrialId, ? AS Phase) AS source
            ON target.TrialId = source.TrialId AND target.Phase = source.Phase
            WHEN MATCHED THEN
                UPDATE SET
                    HeartbeatScore = ?,
                    QuestionnaireScore = ?,
                    MeasurementsJson = ?,
                    RelaxMeanHrBpm = COALESCE(?, target.RelaxMeanHrBpm),
                    RelaxHrvRmssd = COALESCE(?, target.RelaxHrvRmssd),
                    RelaxIbiCv = COALESCE(?, target.RelaxIbiCv),
                    RelaxDurationSeconds = COALESCE(?, target.RelaxDurationSeconds),
                    RelaxPeaksCount = COALESCE(?, target.RelaxPeaksCount)
            WHEN NOT MATCHED THEN
                INSERT (
                    TrialId, Phase, HeartbeatScore, QuestionnaireScore, MeasurementsJson,
                    RelaxMeanHrBpm, RelaxHrvRmssd, RelaxIbiCv,
                    RelaxDurationSeconds, RelaxPeaksCount
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            trial_id,
            phase,
            heartbeat_score,
            questionnaire_score,
            measurements_json,
            relax_mean_hr_bpm,
            relax_hrv_rmssd,
            relax_ibi_cv,
            relax_duration_seconds,
            relax_peaks_count,
            trial_id,
            phase,
            heartbeat_score,
            questionnaire_score,
            measurements_json,
            relax_mean_hr_bpm,
            relax_hrv_rmssd,
            relax_ibi_cv,
            relax_duration_seconds,
            relax_peaks_count,
        )

        if phase == "pre":
            cursor.execute(
                """
                UPDATE Trials
                SET Status = N'training'
                WHERE Id = ? AND Status IN (N'not_started', N'pre_assessment')
                """,
                trial_id,
            )
        else:
            cursor.execute(
                """
                UPDATE Trials
                SET Status = N'post_assessment'
                WHERE Id = ? AND Status <> N'completed'
                """,
                trial_id,
            )

        progress = _load_progress(cursor, participant_id)
        if not progress:
            raise LookupError("trial not found")
        return progress


def save_session(
    *,
    client_install_id: str,
    trial_id: int,
    session_number: int,
    score: float | None,
    measurements: list | None = None,
    accuracy: float | None = None,
    avg_heart_rate: float | None = None,
    duration_seconds: float | None = None,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
) -> dict[str, Any]:
    if session_number < 1 or session_number > 8:
        raise ValueError("session_number must be 1..8")

    measurements_json = serialize_measurements(
        measurements, kinds=("training",), max_index=2,
    )
    completed_at = completed_at or _utcnow()

    with get_connection() as conn:
        cursor = conn.cursor()
        participant_id = _assert_trial_owned(cursor, client_install_id, trial_id)

        cursor.execute(
            """
            MERGE Sessions WITH (HOLDLOCK) AS target
            USING (SELECT ? AS TrialId, ? AS SessionNumber) AS source
            ON target.TrialId = source.TrialId AND target.SessionNumber = source.SessionNumber
            WHEN MATCHED THEN
                UPDATE SET
                    Score = ?, Accuracy = ?, AvgHeartRate = COALESCE(?, target.AvgHeartRate),
                    DurationSeconds = ?, MeasurementsJson = ?,
                    StartedAt = COALESCE(?, StartedAt), CompletedAt = ?
            WHEN NOT MATCHED THEN
                INSERT (
                    TrialId, SessionNumber, Score, Accuracy, AvgHeartRate,
                    DurationSeconds, MeasurementsJson, StartedAt, CompletedAt
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            trial_id,
            session_number,
            score,
            accuracy,
            avg_heart_rate,
            duration_seconds,
            measurements_json,
            started_at,
            completed_at,
            trial_id,
            session_number,
            score,
            accuracy,
            avg_heart_rate,
            duration_seconds,
            measurements_json,
            started_at,
            completed_at,
        )

        next_status = "post_assessment" if session_number >= 8 else "training"
        cursor.execute(
            """
            UPDATE Trials
            SET CurrentSession = CASE
                    WHEN ? > CurrentSession THEN ?
                    ELSE CurrentSession
                END,
                Status = CASE
                    WHEN Status = N'completed' THEN Status
                    ELSE ?
                END
            WHERE Id = ?
            """,
            session_number,
            session_number,
            next_status,
            trial_id,
        )

        progress = _load_progress(cursor, participant_id)
        if not progress:
            raise LookupError("trial not found")
        return progress


def _assert_trial_owned(cursor, client_install_id: str, trial_id: int) -> int:
    client_install_id = (client_install_id or "").strip()
    if not client_install_id:
        raise ValueError("client_install_id is required")

    cursor.execute(
        """
        SELECT p.Id
        FROM Participants p
        INNER JOIN Trials t ON t.ParticipantId = p.Id
        WHERE p.ClientInstallId = ? AND t.Id = ?
        """,
        client_install_id,
        trial_id,
    )
    row = cursor.fetchone()
    if not row:
        raise LookupError("trial not found for this participant")
    return int(row[0])
