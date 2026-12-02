import json
import logging
import os
import tempfile
from uuid import uuid4

from flask import jsonify, request

from session_timing import parse_recording_started_at
from video_service import InvalidCountingWindow, process_recording

logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(message)s", force=True)


logger = logging.getLogger(__name__)


def setup_video_route(app):
    @app.route('/process_video', methods=['POST'])
    def process_video():
        video_path = None
        diagnostics = None
        outcome = "processing_error"
        try:
            if os.environ.get("CAPTURE_DIAGNOSTICS", "").lower() in ("true", "1"):
                diagnostics = {"id": str(uuid4())}
            file = request.files.get('video')
            if not file:
                outcome = 'missing_video'
                return jsonify({'error': 'No video file received.'}), 400

            recording_started_at = parse_recording_started_at(
                request.form.get('recording_started_at')
            )

            if diagnostics is not None and recording_started_at is not None:
                diagnostics["recording_started_at_utc"] = recording_started_at.isoformat()

            with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as tmp:
                video_path = tmp.name
            file.save(video_path)
            if not os.path.exists(video_path) or os.path.getsize(video_path) == 0:
                raise Exception('Invalid video file.')

            measurement = process_recording(
                video_path,
                recording_started_at,
                request.form.get('counting_start_sec'),
                request.form.get('counting_end_sec'),
                include_vitals=request.form.get('include_vitals') != 'false',
                trim_peak_detection_tail=request.form.get('trim_peak_detection_tail') == 'true',
                **({'diagnostics': diagnostics} if diagnostics is not None else {}),
            )
            outcome = ("quality_rejected" if measurement["quality_label"] == "bad"
                       else "quality_accepted")
            return jsonify(measurement), 200
        except InvalidCountingWindow as exc:
            outcome = "timing_rejected"
            return jsonify({'error': str(exc)}), 400
        except Exception as e:
            logging.exception('Unhandled exception:')
            return jsonify({'server_error': True, 'error': str(e)}), 500
        finally:
            if diagnostics is not None:
                try:
                    logger.info("capture_diagnostics %s", json.dumps({
                        **diagnostics, "outcome": outcome,
                    }, allow_nan=False, separators=(",", ":")))
                except (ValueError, TypeError):
                    logger.warning("Could not serialize capture diagnostics")
            if video_path and os.path.exists(video_path):
                try:
                    os.remove(video_path)
                except OSError:
                    pass
