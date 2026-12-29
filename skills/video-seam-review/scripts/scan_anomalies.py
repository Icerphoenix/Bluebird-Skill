"""Scan all displayed frames, including both sides of inserted shots, and audio timestamps."""
import sys

from analyze_motion import parser, inspect_clip
from anomalies import detect
from audio_qc import audio_summary
from media import emit, cv


def main():
    cli = parser(full=True)
    cli.description = __doc__
    cli.add_argument("--video-only", action="store_true", help="Skip the first-audio-track check")
    args = cli.parse_args()
    data, info = inspect_clip(args, full=True)
    data["events"] = detect(data)
    if not args.video_only:
        data["audio"] = audio_summary(info, data["cuts"])
    emit(data, args.output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, cv.error) as e:
        sys.exit(f"scan_anomalies: {e}")
