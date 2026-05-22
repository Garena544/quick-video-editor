"""Translation workflow helpers for clip subtitles."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .subtitles import Cue, format_timestamp, load_subtitles, parse_timestamp


PET_TRANSLATION_URL = "https://pet.run.ingarena.net/srt-translation"

LANGUAGES = {
    "en": "English",
    "ja": "日本語",
    "ko": "한국어",
    "th": "ไทย",
    "id": "Bahasa Indonesia",
    "vi": "Tiếng Việt",
    "es": "Español",
}

CJK_LANGUAGE_CODES = {"ja", "ko", "zh", "zh-cn", "zh-tw"}


def supported_languages() -> list[dict[str, str]]:
    return [{"code": code, "label": label} for code, label in LANGUAGES.items()]


def build_translation_pack(
    *,
    cues: list[Cue],
    clips: list[dict[str, Any]],
    languages: list[str],
    output_dir: Path,
    source_subtitles: Path,
) -> dict[str, Any]:
    """Create per-language source SRT files for selected clips."""

    selected_languages = normalize_languages(languages)
    selected_clips = [clip for clip in clips if clip.get("enabled", True)]
    if not selected_clips:
        raise ValueError("请先选择至少一个片段。")

    pack_dir = output_dir / "translations"
    source_dir = pack_dir / "source"
    source_dir.mkdir(parents=True, exist_ok=True)

    source_files: list[dict[str, str]] = []
    for index, clip in enumerate(selected_clips, start=1):
        clip_id = safe_slug(str(clip.get("id") or f"clip_{index:03d}"))
        sliced = slice_clip_cues(cues, clip)
        if not sliced:
            continue
        path = source_dir / f"{clip_id}.source.srt"
        write_srt(sliced, path)
        source_files.append(
            {
                "clip_id": clip_id,
                "title": str(clip.get("title") or ""),
                "path": str(path),
            }
        )

    if not source_files:
        raise ValueError("没有可用于翻译的片段字幕。")

    tasks = []
    for language in selected_languages:
        language_dir = pack_dir / language
        language_dir.mkdir(parents=True, exist_ok=True)
        language_files = []
        for source_file in source_files:
            source_path = Path(source_file["path"])
            target_path = language_dir / f"{source_path.stem}.{language}.srt"
            shutil.copyfile(source_path, target_path)
            language_files.append(str(target_path))
        task = {
            "language": language,
            "label": LANGUAGES[language],
            "pet_url": PET_TRANSLATION_URL,
            "folder": str(language_dir),
            "source_files": language_files,
        }
        tasks.append(task)
        write_language_task(language_dir / "translation_task.md", task)

    manifest = {
        "source_subtitles": str(source_subtitles),
        "languages": [{"code": code, "label": LANGUAGES[code]} for code in selected_languages],
        "source_files": source_files,
        "tasks": tasks,
    }
    manifest_path = pack_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    manifest["pack_dir"] = str(pack_dir)
    return manifest


def optimize_subtitle_file(path: Path, output_dir: Path, language: str) -> dict[str, str]:
    language_code = normalize_languages([language])[0]
    cues = load_subtitles(path)
    optimized = [
        Cue(start=cue.start, end=cue.end, text=optimize_subtitle_text(cue.text, language_code))
        for cue in cues
    ]
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = unique_output_path(output_dir / f"{path.stem}.optimized.{language_code}.srt")
    write_srt(optimized, output_path, language=language_code)
    return {
        "input_path": str(path),
        "output_path": str(output_path),
        "language": language_code,
        "label": LANGUAGES[language_code],
    }


def slice_clip_cues(cues: list[Cue], clip: dict[str, Any]) -> list[Cue]:
    clip_start = parse_timestamp(str(clip.get("start") or "00:00:00.000"))
    clip_end = parse_timestamp(str(clip.get("end") or "00:00:00.000"))
    rows: list[Cue] = []
    for cue in cues:
        start = max(cue.start, clip_start)
        end = min(cue.end, clip_end)
        if start >= end:
            continue
        rows.append(Cue(start=start - clip_start, end=end - clip_start, text=cue.text))
    return rows


def write_srt(cues: list[Cue], path: Path, language: str = "zh-cn") -> None:
    lines: list[str] = []
    for index, cue in enumerate(cues, start=1):
        text = optimize_subtitle_text(cue.text, language)
        lines.extend(
            [
                str(index),
                f"{format_timestamp(cue.start, separator=',')} --> {format_timestamp(cue.end, separator=',')}",
                *wrap_subtitle_text(text, line_limit(language)),
                "",
            ]
        )
    path.write_text("\n".join(lines), encoding="utf-8")


def optimize_subtitle_text(value: str, language: str) -> str:
    text = re.sub(r"\s+", " ", str(value)).strip()
    text = re.sub(r"\s+([,.!?;:%])", r"\1", text)
    text = re.sub(r"([({\[])\s+", r"\1", text)
    text = re.sub(r"\s+([)}\]])", r"\1", text)
    if language.lower() in CJK_LANGUAGE_CODES:
        text = re.sub(r"(?<=[\u3040-\u30ff\u3400-\u9fff])\s+(?=[\u3040-\u30ff\u3400-\u9fff])", "", text)
        text = re.sub(r"\s*([，。！？；：、])\s*", r"\1", text)
    return text.strip()


def wrap_subtitle_text(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    if " " not in text:
        return [text[index : index + limit] for index in range(0, len(text), limit)]

    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}".strip()
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            lines.append(current)
        current = word
    if current:
        lines.append(current)
    return lines


def line_limit(language: str) -> int:
    code = language.lower()
    if code in CJK_LANGUAGE_CODES:
        return 20
    if code == "th":
        return 34
    return 42


def normalize_languages(languages: list[str]) -> list[str]:
    normalized = []
    for language in languages:
        code = str(language).strip().lower()
        if not code:
            continue
        if code not in LANGUAGES:
            raise ValueError(f"不支持的字幕语言：{language}")
        if code not in normalized:
            normalized.append(code)
    if not normalized:
        raise ValueError("请至少选择一种目标语言。")
    return normalized


def write_language_task(path: Path, task: dict[str, Any]) -> None:
    lines = [
        f"# {task['label']} 字幕翻译任务",
        "",
        f"PET: {task['pet_url']}",
        "",
        "## Source SRT",
        "",
    ]
    for source_file in task.get("source_files", []):
        lines.append(f"- {source_file}")
    lines.extend(
        [
            "",
            "## Optimize",
            "",
            "翻译后把 SRT 路径填回工作台的字幕优化区域，生成优化版字幕。",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def unique_output_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(2, 10_000):
        candidate = path.with_name(f"{path.stem}-{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise ValueError(f"Could not create a unique path for {path}")


def safe_slug(value: str) -> str:
    slug = re.sub(r"[^\w.-]+", "_", value, flags=re.UNICODE).strip("._")
    return slug or "clip"
