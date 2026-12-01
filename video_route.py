import logging
import os
import tempfile

from flask import jsonify, request

from session_timing import parse_recording_started_at
from video_service import InvalidCountingWindow, process_recording

logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(message)s", force=True)


def setup_video_route(app):
    @app.route('/process_video', methods=['POST'])
    def process_video():
        video_path = None
        try:
            file = request.files.get('video')
            if not file:
                return jsonify({'error': 'No video file received.'}), 400

            recording_started_at = parse_recording_started_at(
                request.form.get('recording_started_at')
            )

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
            )
            return jsonify(measurement), 200
        except InvalidCountingWindow as exc:
            return jsonify({'error': str(exc)}), 400
        except Exception as e:
            logging.exception('Unhandled exception:')
            return jsonify({'server_error': True, 'error': str(e)}), 500
        finally:
            if video_path and os.path.exists(video_path):
                try:
                    os.remove(video_path)
                except OSError:
                    pass
