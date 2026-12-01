"""Versioned research questionnaire catalog and transactional submissions."""
from datetime import datetime, timezone
import json
from pathlib import Path

from db import get_connection, row_to_dict

CATALOG = json.loads(Path(__file__).with_name("questionnaire_catalog.json").read_text(encoding="utf-8"))
VERSION = CATALOG["version"]
JSON_TYPES = {"multi", "body"}


def sections_for(phase):
    if phase not in ("before", "after"):
        raise ValueError("invalid questionnaire phase")
    return [section for section in CATALOG["sections"]
            if phase == "before" or not section["opening_only"]]


def _fields(sections):
    return [field for section in sections for field in section["fields"]
            if field["type"] not in ("heading", "metadata")]


def _matches(rule, answers):
    actual = answers.get(rule["field"])
    if isinstance(actual, list):
        return any(value in actual for value in rule["values"])
    return actual in rule["values"]


def _point(point):
    return (isinstance(point, list) and len(point) == 2
            and all(type(v) in (int, float) and 0 <= v <= 1 for v in point))


def _valid(field, value):
    kind = field["type"]
    if kind == "text":
        return isinstance(value, str) and 0 < len(value.strip()) <= 1000
    if kind == "integer":
        return type(value) is int and 0 <= value <= 2147483647
    if kind == "scale":
        return type(value) is int and field["min"] <= value <= field["max"]
    if kind == "choice":
        return type(value) is int and 0 <= value < len(field["options"])
    if kind == "multi":
        return (isinstance(value, list) and bool(value)
                and all(type(v) is int and 0 <= v < len(field["options"]) for v in value)
                and len(set(value)) == len(value)
                and (field.get("exclusive") not in value or len(value) == 1))
    if kind == "body":
        if not isinstance(value, dict) or set(value) - {"areas", "worst"}:
            return False
        areas, worst = value.get("areas"), value.get("worst")
        return (isinstance(areas, list) and 0 < len(areas) <= 100
                and all(_point(p) for p in areas)
                and (worst is None or (_point(worst) and worst in areas)))
    return False


def validate_answers(phase, answers, section_index, *, submit):
    sections = sections_for(phase)
    if type(section_index) is not int or not 0 <= section_index < len(sections):
        raise ValueError("invalid section index")
    if not isinstance(answers, dict):
        raise ValueError("invalid answers")
    fields = _fields(sections)
    if answers.keys() - {field["key"] for field in fields}:
        raise ValueError("unknown questionnaire field")

    validated = {}
    for field in fields:
        key = field["key"]
        if "when" in field and not _matches(field["when"], validated):
            continue
        required = not field.get("optional") or (
            "required_when" in field and _matches(field["required_when"], validated)
        )
        value = answers.get(key)
        if value is None or (field["type"] == "text" and isinstance(value, str) and not value.strip()):
            if submit and required:
                raise ValueError(f"missing answer: {key}")
            continue
        if not _valid(field, value):
            raise ValueError(f"invalid answer: {key}")
        if submit and field["type"] == "body" and value.get("worst") is None:
            raise ValueError(f"missing most painful point: {key}")
        validated[key] = value
    return fields, validated


def _owned_trial(cursor, client_id, trial_id):
    if not client_id:
        raise ValueError("client_install_id is required")
    cursor.execute(
        """
        SELECT t.Status, p.ParticipantCode, p.IsResearchAdmin
        FROM dbo.Trials AS t WITH (UPDLOCK, HOLDLOCK)
        JOIN dbo.Participants AS p ON p.Id = t.ParticipantId
        WHERE t.Id = ? AND p.ClientInstallId = ?
        """,
        trial_id, client_id,
    )
    trial = row_to_dict(cursor, cursor.fetchone())
    if not trial:
        raise LookupError("trial not found for this participant")
    return trial


def _read_row(cursor, trial_id, phase, fields):
    columns = ", ".join(field["key"] for field in fields)
    cursor.execute(
        f"""SELECT QuestionnaireVersion, SectionIndex, UpdatedAt, SubmittedAt, {columns}
            FROM dbo.ResearchQuestionnaires WHERE TrialId = ? AND Phase = ?""",
        trial_id, phase,
    )
    return row_to_dict(cursor, cursor.fetchone())


def _has_assessment(cursor, trial_id, phase):
    cursor.execute(
        "SELECT 1 FROM dbo.Assessments WHERE TrialId = ? AND Phase = ?", trial_id, phase,
    )
    return cursor.fetchone() is not None


def _payload(trial, sections, fields, row, *, available=True):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    answers = {}
    for field in fields:
        key = field["key"]
        value = row.get(key)
        if value is not None:
            answers[key] = json.loads(value) if field["type"] in JSON_TYPES else value
    return {
        "version": row.get("QuestionnaireVersion", VERSION),
        "participant_code": trial["ParticipantCode"],
        "recorded_at": (row.get("SubmittedAt") or now).isoformat() + "Z",
        "section_index": row.get("SectionIndex", 0),
        "submitted": row.get("SubmittedAt") is not None,
        "available": available,
        "sections": sections,
        "answers": answers,
    }


def open_questionnaire(client_id, trial_id, phase, *, preview=False):
    sections = sections_for(phase)
    fields = _fields(sections)
    with get_connection() as conn:
        cursor = conn.cursor()
        trial = _owned_trial(cursor, client_id, trial_id)
        if preview:
            if not trial["IsResearchAdmin"]:
                raise LookupError("research questionnaire preview unavailable")
            return _payload(trial, sections, fields, {})
        row = _read_row(cursor, trial_id, phase, fields)
        available = bool(row.get("SubmittedAt"))
        if not available:
            if phase == "before":
                available = bool(trial["IsResearchAdmin"]) or not _has_assessment(cursor, trial_id, "pre")
            else:
                available = (trial["Status"] != "completed" or bool(trial["IsResearchAdmin"])) and _has_assessment(cursor, trial_id, "post")
        return _payload(trial, sections, fields, row, available=available)


def save_questionnaire(client_id, trial_id, phase, version, section_index, answers, submit):
    if type(submit) is not bool or type(version) is not int or version != VERSION:
        raise ValueError("invalid questionnaire version or submit flag")
    sections = sections_for(phase)
    fields, validated = validate_answers(phase, answers, section_index, submit=submit)
    with get_connection() as conn:
        cursor = conn.cursor()
        trial = _owned_trial(cursor, client_id, trial_id)
        row = _read_row(cursor, trial_id, phase, fields)
        if row.get("SubmittedAt") is not None:
            return _payload(trial, sections, fields, row)
        if phase == "before" and not trial["IsResearchAdmin"] and _has_assessment(cursor, trial_id, "pre"):
            raise ValueError("baseline questionnaire is closed")
        if phase == "after" and (
            (trial["Status"] == "completed" and not trial["IsResearchAdmin"])
            or not _has_assessment(cursor, trial_id, "post")
        ):
            raise ValueError("finish the post assessment before the questionnaire")

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        data = {"QuestionnaireVersion": VERSION, "SectionIndex": section_index,
                "UpdatedAt": now, "SubmittedAt": now if submit else None}
        data.update({field["key"]: validated.get(field["key"]) for field in fields})
        values = [json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict))
                  else value for value in data.values()]
        if row:
            assignments = ", ".join(f"{key} = ?" for key in data)
            cursor.execute(
                f"UPDATE dbo.ResearchQuestionnaires SET {assignments} WHERE TrialId = ? AND Phase = ?",
                *values, trial_id, phase,
            )
        else:
            columns, markers = ", ".join(data), ", ".join("?" for _ in data)
            cursor.execute(
                f"INSERT INTO dbo.ResearchQuestionnaires (TrialId, Phase, {columns}) VALUES (?, ?, {markers})",
                trial_id, phase, *values,
            )
        if phase == "after" and submit:
            cursor.execute(
                "UPDATE dbo.Trials SET Status = N'completed', CompletedAt = COALESCE(CompletedAt, ?) WHERE Id = ?",
                now, trial_id,
            )
        stored = dict(zip(data, values))
        return _payload(trial, sections, fields, stored)
