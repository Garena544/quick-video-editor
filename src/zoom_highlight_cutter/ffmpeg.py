"""ffmpeg wrappers used by the CLI."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .subtitles import format_timestamp


def cut_clip(
    video_path: Path,
    output_path: Path,
    start_seconds: float,
    end_seconds: float,
    stream_copy: bool = False,
    burn_subtitles: Path | None = None,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    duration = max(0.5, end_seconds - start_seconds)

    args = [
        "ffmpeg",
        "-hide_banner",
        "-y",
        "-ss",
        format_timestamp(start_seconds),
        "-i",
        str(video_path),
        "-t",
        f"{duration:.3f}",
    ]

    if burn_subtitles:
        args.extend(["-vf", f"subtitles={escape_subtitle_path(burn_subtitles)}"])

    if stream_copy and not burn_subtitles:
        args.extend(["-c", "copy"])
    else:
        args.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "160k"])

    args.append(str(output_path))
    subprocess.run(args, check=True)


def escape_subtitle_path(path: Path) -> str:
    text = str(path.resolve())
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
