"""Process a saved pulse recording and build the measurement payload."""

from capture_diagnostics import finite
from video_edit import process_video_frames
from filter_and_peaks import (
    denoise_ppg,
    find_peaks,
    compute_quality_metrics,
    build_fake_peaks,
    peaks_local_to_video,
    peaks_video_to_local,
    stable_signal_duration_sec,
    SIGNAL_START_OFFSET_SEC,
)
from session_timing import build_peak_window_metadata
from ppg_quality.classifier import classify_signal_windows


PEAK_DETECTION_TAIL_TRIM_SEC = 0.5


class InvalidCountingWindow(ValueError):
    """The supplied counting offsets do not fit the recording."""


def process_recording(
    video_path, recording_started_at, counting_start_sec, counting_end_sec, *,
    include_vitals=True, trim_peak_detection_tail=False, diagnostics=None,
):
    options = {"diagnostics": diagnostics} if diagnostics is not None else {}
    fps, intensities, processed_duration, width, height = process_video_frames(video_path, **options)
    if not intensities:
        raise Exception('No frames were processed.')

    duration = float(processed_duration)
    if diagnostics is not None:
        start, end = finite(counting_start_sec), finite(counting_end_sec)
        diagnostics.update(
            requested_start_sec=start,
            requested_end_sec=end,
            signal_start_sec=SIGNAL_START_OFFSET_SEC,
            start_margin_sec=finite(start - SIGNAL_START_OFFSET_SEC) if start is not None else None,
            end_margin_sec=finite(duration - end) if end is not None else None,
        )
    try:
        peak_window = build_peak_window_metadata(
            duration, recording_started_at,
            counting_start_sec,
            counting_end_sec,
        )
    except ValueError as exc:
        raise InvalidCountingWindow(str(exc)) from exc
    window_lo = peak_window['peak_window_start_sec']
    window_hi = peak_window['peak_window_end_sec']

    clean_signal, _filtered_signal = denoise_ppg(intensities, fps)
    stable_duration = stable_signal_duration_sec(clean_signal, fps)
    has_cues = counting_start_sec is not None
    window_lo_local = window_lo - SIGNAL_START_OFFSET_SEC
    window_hi_local = window_hi - SIGNAL_START_OFFSET_SEC
    first = int(round(window_lo_local * fps))
    last = int(round(window_hi_local * fps))

    peak_signal = clean_signal
    tail_trim_samples = 0
    if trim_peak_detection_tail and has_cues:
        # Keep the entire measurement when the camera captured a shorter tail.
        tail_trim_samples = min(
            int(round(PEAK_DETECTION_TAIL_TRIM_SEC * fps)),
            max(0, len(clean_signal) - last),
        )
        peak_signal = clean_signal[:len(clean_signal) - tail_trim_samples]

    peaks_local = find_peaks(peak_signal, fps)
    peaks_video = peaks_local_to_video(peaks_local)
    real_peaks_video = [p for p in peaks_video if window_lo <= p <= window_hi]
    real_peaks = peaks_video_to_local(real_peaks_video)

    pulse_metrics = compute_quality_metrics(
        real_peaks_video,
        duration,
        fps,
        width,
        height,
        stable_duration_sec=stable_duration,
        include_vitals=include_vitals,
    )

    fake_peaks = build_fake_peaks(real_peaks, window_lo_local, window_hi_local)
    signal = [float(x) for x in clean_signal]

    # New clients classify the interval the participant actually counted.
    # Keep the returned signal on its existing trimmed-video timeline.
    if has_cues:
        pulse_metrics['duration_sec'] = round(window_hi - window_lo, 3)
        if diagnostics is not None:
            diagnostics.update(
                processed_samples=len(clean_signal),
                samples_before_window=first,
                samples_after_window=len(clean_signal) - last,
                peak_detection_tail_trim_samples=tail_trim_samples,
                peak_detection_samples_after_window=len(peak_signal) - last,
            )
        ml_signal = clean_signal[max(0, first):min(len(clean_signal), last)]
        ml_peaks = [p - window_lo_local for p in real_peaks]
        ml_duration = window_hi - window_lo
    else:
        ml_signal, ml_peaks, ml_duration = clean_signal, real_peaks, stable_duration
    ml_quality = classify_signal_windows(
        signal=ml_signal,
        peaks_local=ml_peaks,
        fs=fps,
        duration_sec=ml_duration,
    )

    if diagnostics is not None:
        diagnostics.update(
            quality_label=ml_quality["quality_label"],
            peaks_count=len(real_peaks),
            quality_prob_good=ml_quality["quality_prob_good"],
            quality_bad_windows=ml_quality["quality_bad_windows"],
            quality_allowed_bad_windows=ml_quality["quality_allowed_bad_windows"],
            quality_windows=ml_quality["quality_windows"],
        )

    return {
        'signal': signal,
        'signal_start_sec': SIGNAL_START_OFFSET_SEC,
        'signal_end_sec': round(SIGNAL_START_OFFSET_SEC + stable_duration, 3),
        'real_peaks': real_peaks,
        'fake_peaks': fake_peaks,
        'peak_window_start_sec': peak_window['peak_window_start_sec'],
        'peak_window_end_sec': peak_window['peak_window_end_sec'],
        **(
            {
                'peak_window_start_utc': peak_window['peak_window_start_utc'],
                'peak_window_end_utc': peak_window['peak_window_end_utc'],
            }
            if 'peak_window_start_utc' in peak_window
            else {}
        ),
        'quality': pulse_metrics,
        'quality_label': ml_quality['quality_label'],
        'quality_prob_good': ml_quality['quality_prob_good'],
        'quality_prob_bad': ml_quality['quality_prob_bad'],
        'quality_windows': ml_quality['quality_windows'],
        'quality_window_origin_sec': window_lo if has_cues else SIGNAL_START_OFFSET_SEC,
        'quality_bad_windows': ml_quality['quality_bad_windows'],
        'quality_allowed_bad_windows': ml_quality['quality_allowed_bad_windows'],
    }
