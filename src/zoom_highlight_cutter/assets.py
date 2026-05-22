"""Final asset manifest helpers for the web workflow."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def build_asset_manifest(
    *,
    video_path: str,
    subtitles_path: str,
    plan: dict[str, Any],
    clip_outputs: list[dict[str, Any]] | None = None,
    translation_pack: dict[str, Any] | None = None,
    optimized_subtitles: dict[str, Any] | None = None,
) -> dict[str, Any]:
    selected = [clip for clip in plan.get("clips", []) if clip.get("enabled", True)]
    outputs = clip_outputs or []
    output_by_id = {str(item.get("id") or ""): item for item in outputs}
    total_seconds = sum(float(clip.get("duration_seconds") or 0.0) for clip in selected)

    clips = []
    for clip in selected:
        clip_id = str(clip.get("id") or "")
        output = output_by_id.get(clip_id, {})
        clips.append(
            {
                "id": clip_id,
                "title": str(clip.get("title") or output.get("title") or "未命名片段"),
                "summary": str(clip.get("summary") or ""),
                "description": str(clip.get("description") or output.get("description") or ""),
                "start": str(clip.get("start") or output.get("start") or ""),
                "end": str(clip.get("end") or output.get("end") or ""),
                "duration_seconds": float(clip.get("duration_seconds") or output.get("duration_seconds") or 0.0),
                "video_path": str(output.get("path") or ""),
            }
        )

    translation_tasks = []
    if translation_pack:
        translation_tasks = [
            {
                "language": str(task.get("language") or ""),
                "label": str(task.get("label") or ""),
                "folder": str(task.get("folder") or ""),
                "source_files": list(task.get("source_files") or []),
            }
            for task in translation_pack.get("tasks", [])
        ]

    optimized_files = []
    if optimized_subtitles:
        optimized_files = [
            {
                "language": str(item.get("language") or ""),
                "label": str(item.get("label") or ""),
                "output_path": str(item.get("output_path") or ""),
            }
            for item in optimized_subtitles.get("files", [])
        ]

    return {
        "source": {
            "video_path": video_path,
            "subtitles_path": subtitles_path,
        },
        "summary": {
            "selected_clip_count": len(selected),
            "clip_output_count": len(outputs),
            "translation_language_count": len(translation_tasks),
            "optimized_subtitle_count": len(optimized_files),
            "total_selected_seconds": round(total_seconds, 3),
        },
        "clips": clips,
        "translation_pack": {
            "pack_dir": str((translation_pack or {}).get("pack_dir") or ""),
            "manifest_path": str((translation_pack or {}).get("manifest_path") or ""),
            "tasks": translation_tasks,
        },
        "optimized_subtitles": optimized_files,
    }


def write_asset_manifest(manifest: dict[str, Any], json_path: Path, markdown_path: Path) -> None:
    json_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    markdown_path.write_text(asset_manifest_markdown(manifest), encoding="utf-8")


def asset_manifest_markdown(manifest: dict[str, Any]) -> str:
    source = manifest.get("source", {})
    summary = manifest.get("summary", {})
    lines = [
        "# 自动剪辑资产清单",
        "",
        "## Source",
        "",
        f"- Video: `{source.get('video_path') or ''}`",
        f"- Subtitles: `{source.get('subtitles_path') or ''}`",
        "",
        "## Summary",
        "",
        f"- Selected clips: {summary.get('selected_clip_count', 0)}",
        f"- Exported videos: {summary.get('clip_output_count', 0)}",
        f"- Translation languages: {summary.get('translation_language_count', 0)}",
        f"- Optimized subtitles: {summary.get('optimized_subtitle_count', 0)}",
        "",
        "## Clips",
        "",
    ]
    for clip in manifest.get("clips", []):
        lines.extend(
            [
                f"### {clip.get('id')} {clip.get('title')}",
                "",
                f"- Time: `{clip.get('start')}` -> `{clip.get('end')}`",
                f"- Summary: {clip.get('summary') or ''}",
                f"- Description: {clip.get('description') or ''}",
                f"- Video: `{clip.get('video_path') or '未导出'}`",
                "",
            ]
        )

    translation_pack = manifest.get("translation_pack", {})
    tasks = translation_pack.get("tasks", [])
    if tasks:
        lines.extend(["## Translation Pack", "", f"- Folder: `{translation_pack.get('pack_dir')}`", ""])
        for task in tasks:
            lines.append(f"### {task.get('label')}")
            lines.append("")
            for path in task.get("source_files", []):
                lines.append(f"- `{path}`")
            lines.append("")

    optimized = manifest.get("optimized_subtitles", [])
    if optimized:
        lines.extend(["## Optimized Subtitles", ""])
        for item in optimized:
            lines.append(f"- {item.get('label')}: `{item.get('output_path')}`")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
