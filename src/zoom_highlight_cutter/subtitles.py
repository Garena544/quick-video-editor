"""Subtitle parsing utilities for SRT and WebVTT files."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


TIMESTAMP_RE = re.compile(
    r"(?P<hours>\d{1,2}:)?(?P<minutes>\d{1,2}):(?P<seconds>\d{1,2})(?P<millis>[\.,]\d{1,3})?"
)
TAG_RE = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str


def parse_timestamp(value: str) -> float:
    text = value.strip()
    match = TIMESTAMP_RE.search(text)
    if not match:
        raise ValueError(f"Invalid timestamp: {value}")

    hours_raw = match.group("hours")
    hours = int(hours_raw[:-1]) if hours_raw else 0
    minutes = int(match.group("minutes"))
    seconds = int(match.group("seconds"))
    millis_raw = match.group("millis") or ".0"
    millis = float("0" + millis_raw.replace(",", "."))
    return hours * 3600 + minutes * 60 + seconds + millis


def format_timestamp(seconds: float, separator: str = ".") -> str:
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def clean_text(lines: list[str]) -> str:
    joined = " ".join(line.strip() for line in lines if line.strip())
    without_tags = TAG_RE.sub("", joined)
    return re.sub(r"\s+", " ", without_tags).strip()


def load_subtitles(path: Path) -> list[Cue]:
    raw = path.read_text(encoding="utf-8-sig")
    cues = parse_subtitles(raw)
    if not cues:
        raise ValueError(f"No subtitle cues found in {path}")
    return cues


def parse_subtitles(raw: str) -> list[Cue]:
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    blocks = re.split(r"\n\s*\n", normalized)
    cues: list[Cue] = []

    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines or lines[0].upper().startswith("WEBVTT"):
            continue

        time_line_index = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if time_line_index is None:
            continue

        time_line = lines[time_line_index]
        start_raw, end_raw = [part.strip().split()[0] for part in time_line.split("-->", maxsplit=1)]
        text_lines = lines[time_line_index + 1 :]
        text = clean_text(text_lines)
        if not text:
            continue

        start = parse_timestamp(start_raw)
        end = parse_timestamp(end_raw)
        if end <= start:
            continue

        cues.append(Cue(start=start, end=end, text=text))

    return cues


def apply_offset(cues: list[Cue], offset_seconds: float) -> list[Cue]:
    if not offset_seconds:
        return cues
    shifted: list[Cue] = []
    for cue in cues:
        shifted.append(
            Cue(
                start=max(0.0, cue.start + offset_seconds),
                end=max(0.0, cue.end + offset_seconds),
                text=cue.text,
            )
        )
    return shifted


def write_transcript_markdown(cues: list[Cue], path: Path) -> None:
    lines = [
        "# Timestamped Transcript",
        "",
        "把这份文本交给 Claude/Codex 时，可以要求它挑选最适合剪辑的片段，并输出 start/end/title/reason。",
        "",
    ]
    for cue in cues:
        lines.append(f"- [{format_timestamp(cue.start)} - {format_timestamp(cue.end)}] {cue.text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
