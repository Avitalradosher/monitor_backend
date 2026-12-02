import cv2
import numpy as np

from capture_diagnostics import finite, frame_timing, illumination_windows


def _read_metadata(cap):
    fps = float(cap.get(cv2.CAP_PROP_FPS))
    frame_count = float(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if frame_count <= 0:
        raise Exception("Could not read video frame count.")
    if fps <= 0 or fps > 240:
        duration = 0.0
    else:
        duration = frame_count / fps
    return {
        "fps": fps,
        "frame_count": frame_count,
        "duration": duration,
        "width": width,
        "height": height,
    }


def _resolve_effective_fps(reported_fps, frame_count, duration_sec):
    """Sample rate for the intensity signal derived from the incoming video."""
    if duration_sec > 0 and frame_count > 1:
        return (frame_count - 1) / duration_sec
    if 0 < reported_fps <= 240:
        return reported_fps
    if duration_sec > 0:
        return frame_count / duration_sec
    return 30.0


def process_video_frames(input_path, target_duration=None, *, diagnostics=None):
    """Reads a video at native frame rate; returns fps, intensities, duration, width, height."""
    cap = cv2.VideoCapture(input_path)
    try:
        if not cap.isOpened():
            raise Exception("Failed to open video file.")

        meta = _read_metadata(cap)
        reported_fps = meta["fps"]
        frame_width, frame_height = meta["width"], meta["height"]
        if target_duration is None or target_duration <= 0:
            target_duration = meta["duration"]
        target_duration = max(float(target_duration), 0.5)

        center_x, center_y = frame_width // 2, frame_height // 2
        radius = min(center_x, center_y) // 2
        y, x = np.ogrid[:frame_height, :frame_width]
        mask = (x - center_x) ** 2 + (y - center_y) ** 2 <= radius ** 2

        intensities = []
        timestamps_ms = [] if diagnostics is not None else None
        red_near_ceiling = [] if diagnostics is not None else None
        while cap.isOpened():
            ret, frame = cap.read()
            if not ret:
                break
            if timestamps_ms is not None:
                timestamps_ms.append(cap.get(cv2.CAP_PROP_POS_MSEC))
            red_channel = frame[:, :, 2]  # OpenCV frames are BGR.
            red_pixels = red_channel[mask]
            intensities.append(-np.mean(red_pixels))
            if red_near_ceiling is not None:
                red_near_ceiling.append(np.mean(red_pixels >= 250))
    finally:
        cap.release()

    if not intensities:
        raise Exception("No frames found in video.")

    effective_fps = _resolve_effective_fps(reported_fps, len(intensities), target_duration)
    effective_fps = round(float(effective_fps), 2)
    if diagnostics is not None:
        timing = frame_timing(timestamps_ms)
        diagnostics.update(
            reported_fps=finite(reported_fps),
            effective_fps=finite(effective_fps),
            metadata_frames=finite(meta["frame_count"]),
            decoded_frames=len(intensities),
            width=frame_width,
            height=frame_height,
            metadata_duration_sec=finite(meta["duration"]),
            validation_duration_sec=finite(target_duration),
            red_mean=finite(-np.mean(intensities)),
            red_std=finite(np.std(intensities)),
            red_near_ceiling_threshold=250,
            illumination_timebase="frame_timestamps" if timing["timestamps_usable"] else "effective_fps",
            illumination_windows=illumination_windows(
                -np.asarray(intensities), red_near_ceiling, timestamps_ms, effective_fps,
                timestamps_usable=timing["timestamps_usable"],
            ),
            **timing,
        )
    return effective_fps, intensities, target_duration, frame_width, frame_height
