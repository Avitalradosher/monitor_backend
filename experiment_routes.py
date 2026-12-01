"""HTTP routes for experiment participant / trial / assessment / session APIs."""

from __future__ import annotations

import hmac
import logging
import os
from datetime import datetime
from functools import wraps

from flask import Blueprint, jsonify, request

from db import is_db_configured
from experiment_service import (
    bootstrap_participant,
    get_progress,
    mark_research_admin,
    replace_session_schedule,
    save_appreciation,
    save_assessment,
    save_session,
    update_participant_profile,
)

from research_questionnaires import open_questionnaire, save_questionnaire

logger = logging.getLogger(__name__)

experiment_bp = Blueprint("experiment", __name__)


def _parse_iso_datetime(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError as exc:
        raise ValueError(f"invalid datetime: {value}") from exc


def _client_install_id_from_request(data) -> str:
    return (
        data.get("client_install_id")
        or request.args.get("client_install_id")
        or request.headers.get("X-Client-Install-Id")
        or ""
    ).strip()


@experiment_bp.before_request
def _require_database():
    if not is_db_configured():
        return jsonify({"error": "database_not_configured"}), 503


def _write_endpoint(failure_code, *, missing_fields=None):
    """Read the request and preserve the error contract for write endpoints."""
    def decorate(handler):
        @wraps(handler)
        def view():
            data = request.get_json(silent=True) or {}
            try:
                client_id = _client_install_id_from_request(data)
                return jsonify(handler(data, client_id)), 200
            except (ValueError, TypeError) as exc:
                return jsonify({"error": str(exc)}), 400
            except LookupError as exc:
                if missing_fields is not None and isinstance(exc, KeyError):
                    return jsonify({"error": missing_fields}), 400
                return jsonify({"error": str(exc)}), 404
            except Exception:
                logger.exception("%s failed", handler.__name__)
                return jsonify({"error": failure_code}), 500
        return view
    return decorate


@experiment_bp.route("/bootstrap", methods=["POST"])
def bootstrap():
    try:
        client_id = _client_install_id_from_request(request.get_json(silent=True) or {})
        progress = bootstrap_participant(client_id)
        return jsonify(progress), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        logger.exception("bootstrap failed")
        return jsonify({"error": "bootstrap_failed"}), 500


@experiment_bp.route("/research-admin/activate", methods=["POST"])
def activate_research_admin():
    expected = os.environ.get("RESEARCH_ADMIN_PASSWORD")
    if not expected:
        return jsonify({"error": "research_admin_unavailable"}), 503

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "invalid_request"}), 400
    password = data.get("password")
    if not isinstance(password, str) or not hmac.compare_digest(
        password.encode("utf-8"), expected.encode("utf-8")
    ):
        return jsonify({"error": "invalid_password"}), 401

    try:
        mark_research_admin(data.get("client_install_id"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError:
        return jsonify({"error": "participant_not_found"}), 404
    except Exception:
        logger.exception("Research admin activation failed")
        return jsonify({"error": "activation_failed"}), 500
    return jsonify({"is_research_admin": True}), 200


@experiment_bp.route("/progress", methods=["GET"])
def progress():
    try:
        client_id = _client_install_id_from_request(request.get_json(silent=True) or {})
        result = get_progress(client_id)
        if result is None:
            return jsonify({"error": "not_found"}), 404
        return jsonify(result), 200
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        logger.exception("progress failed")
        return jsonify({"error": "progress_failed"}), 500


@experiment_bp.route("/assessments", methods=["POST"])
@_write_endpoint("assessment_failed", missing_fields="trial_id and phase are required")
def assessments(data, client_id):
    trial_id = int(data["trial_id"])
    phase = data.get("phase")
    heartbeat = data.get("heartbeat_score")
    questionnaire = data.get("questionnaire_score")
    return save_assessment(
        client_install_id=client_id,
        trial_id=trial_id,
        phase=phase,
        heartbeat_score=float(heartbeat) if heartbeat is not None else None,
        questionnaire_score=float(questionnaire) if questionnaire is not None else None,
        measurements=data.get("measurements"),
        require_baseline=data.get("require_baseline") is True,
        relax_mean_hr_bpm=(
            float(data["relax_mean_hr_bpm"])
            if data.get("relax_mean_hr_bpm") is not None
            else None
        ),
        relax_hrv_rmssd=(
            float(data["relax_hrv_rmssd"])
            if data.get("relax_hrv_rmssd") is not None
            else None
        ),
        relax_ibi_cv=(
            float(data["relax_ibi_cv"])
            if data.get("relax_ibi_cv") is not None
            else None
        ),
        relax_duration_seconds=(
            float(data["relax_duration_seconds"])
            if data.get("relax_duration_seconds") is not None
            else None
        ),
        relax_peaks_count=(
            int(data["relax_peaks_count"])
            if data.get("relax_peaks_count") is not None
            else None
        ),
    )


@experiment_bp.route("/sessions", methods=["POST"])
@_write_endpoint("session_failed", missing_fields="trial_id and session_number are required")
def sessions(data, client_id):
    trial_id = int(data["trial_id"])
    session_number = int(data["session_number"])
    score = data.get("score")
    return save_session(
        client_install_id=client_id,
        trial_id=trial_id,
        session_number=session_number,
        score=float(score) if score is not None else None,
        measurements=data.get("measurements"),
        accuracy=float(data["accuracy"]) if data.get("accuracy") is not None else None,
        avg_heart_rate=(
            float(data["avg_heart_rate"])
            if data.get("avg_heart_rate") is not None
            else None
        ),
        duration_seconds=(
            float(data["duration_seconds"])
            if data.get("duration_seconds") is not None
            else None
        ),
        started_at=_parse_iso_datetime(data.get("started_at")),
        completed_at=_parse_iso_datetime(data.get("completed_at")),
    )


@experiment_bp.route("/participants/me", methods=["PATCH"])
@_write_endpoint("participant_update_failed")
def patch_participant(data, client_id):
    age = data.get("age")
    return update_participant_profile(
        client_id,
        name=data.get("name"),
        first_name=data.get("first_name"),
        last_name=data.get("last_name"),
        phone=data.get("phone"),
        age=int(age) if age is not None else None,
    )


@experiment_bp.route("/appreciations", methods=["POST"])
@_write_endpoint("appreciation_failed", missing_fields="trial_id and phase are required")
def appreciations(data, client_id):
    trial_id = int(data["trial_id"])
    phase = data.get("phase")
    answers = data.get("answers")
    if answers is None:
        raise ValueError("answers is required")
    return save_appreciation(
        client_install_id=client_id,
        trial_id=trial_id,
        phase=phase,
        answers=answers,
    )


@experiment_bp.route("/session-schedule", methods=["PUT"])
@_write_endpoint("session_schedule_failed", missing_fields="trial_id and slots are required")
def session_schedule(data, client_id):
    trial_id = int(data["trial_id"])
    slots = data.get("slots")
    if not isinstance(slots, list):
        raise ValueError("slots must be a list of 10 items")
    return replace_session_schedule(
        client_install_id=client_id,
        trial_id=trial_id,
        slots=slots,
    )


@experiment_bp.after_request
def _research_questionnaire_cache_policy(response):
    if request.endpoint in {
        "experiment.get_research_questionnaire", "experiment.put_research_questionnaire"
    }:
        response.headers["Cache-Control"] = "no-store"
    return response


@experiment_bp.route("/research-questionnaires", methods=["GET"])
def get_research_questionnaire():
    try:
        return jsonify(open_questionnaire(
            _client_install_id_from_request({}),
            int(request.args.get("trial_id", "")),
            request.args.get("phase"),
            preview=request.args.get("preview") == "true",
        ))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except LookupError as exc:
        return jsonify({"error": str(exc)}), 404
    except Exception:
        logger.exception("research questionnaire load failed")
        return jsonify({"error": "research_questionnaire_load_failed"}), 500


@experiment_bp.route("/research-questionnaires", methods=["PUT"])
@_write_endpoint("research_questionnaire_save_failed", missing_fields="missing_questionnaire_fields")
def put_research_questionnaire(data, client_id):
    return save_questionnaire(
        client_id, int(data["trial_id"]), data["phase"], data["version"],
        data["section_index"], data["answers"], data["submit"],
    )
