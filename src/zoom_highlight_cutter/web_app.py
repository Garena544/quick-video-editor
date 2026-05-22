"""Small local web app for planning and cutting highlight clips."""

from __future__ import annotations

import cgi
import json
import mimetypes
import re
import shutil
import traceback
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from .assets import build_asset_manifest, write_asset_manifest
from .ffmpeg import cut_clip
from .highlights import DEFAULT_KEYWORDS, build_highlight_plan, build_share_highlight_plan, parse_keywords, write_review_markdown
from .metadata import generate_clip_metadata, rewrite_plan_metadata
from .recap import apply_default_clip_selection, build_plan_recap, build_transcript_segments, write_recap_markdown
from .subtitles import apply_offset, format_timestamp, load_subtitles, parse_timestamp
from .translation import build_translation_pack, optimize_subtitle_file


ROOT_DIR = Path(__file__).resolve().parents[2]
INPUT_DIR = ROOT_DIR / "input"
OUTPUT_DIR = ROOT_DIR / "output"
WEB_JOBS_DIR = OUTPUT_DIR / "web_jobs"


class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class ClipperWebHandler(BaseHTTPRequestHandler):
    server_version = "ZoomClipperWeb/0.1"

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[web] {self.address_string()} - {format % args}")

    def do_GET(self) -> None:
        try:
            parsed = urlparse(self.path)
            if parsed.path == "/":
                self.send_html(INDEX_HTML)
            elif parsed.path == "/api/health":
                self.send_json({"ok": True})
            elif parsed.path == "/api/latest-job":
                self.handle_latest_job()
            elif parsed.path == "/media":
                self.send_media(parsed.query)
            else:
                self.send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError):  # Browser canceled a media range request.
            return
        except Exception as exc:  # pragma: no cover - defensive HTTP boundary
            self.send_exception(exc)

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            body = INDEX_HTML.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
        else:
            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()

    def do_POST(self) -> None:
        try:
            parsed = urlparse(self.path)
            if parsed.path == "/api/stage-video":
                self.handle_stage_video()
            elif parsed.path == "/api/plan":
                self.handle_plan()
            elif parsed.path == "/api/cut":
                self.handle_cut()
            elif parsed.path == "/api/rewrite-metadata":
                self.handle_rewrite_metadata()
            elif parsed.path == "/api/translation-pack":
                self.handle_translation_pack()
            elif parsed.path == "/api/optimize-subtitles":
                self.handle_optimize_subtitles()
            elif parsed.path == "/api/asset-manifest":
                self.handle_asset_manifest()
            else:
                self.send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except Exception as exc:  # pragma: no cover - defensive HTTP boundary
            self.send_exception(exc)

    def handle_stage_video(self) -> None:
        form = self.parse_multipart_form()
        job_id = safe_job_id(field_value(form, "job_id") or new_job_id())
        video_path = save_upload(form, "video_file", job_id)
        if video_path is None:
            raise ValueError("请选择一个视频文件。")

        state = read_job_state(job_id)
        write_job_state(
            job_id,
            {
                **state,
                "job_id": job_id,
                "video_path": str(video_path),
            },
        )
        self.send_json(
            {
                "job_id": job_id,
                "video_path": str(video_path),
                "video_url": media_url(video_path),
            }
        )

    def handle_latest_job(self) -> None:
        state = latest_job_state()
        if not state:
            self.send_json({"job": None})
            return

        video_path = maybe_existing_path(str(state.get("video_path") or ""))
        subtitles_path = maybe_existing_path(str(state.get("subtitles_path") or ""))
        self.send_json(
            {
                "job": {
                    **state,
                    "video_path": str(video_path) if video_path else "",
                    "video_url": media_url(video_path) if video_path else "",
                    "subtitles_path": str(subtitles_path) if subtitles_path else "",
                }
            }
        )

    def handle_plan(self) -> None:
        job_id = new_job_id()
        form = self.parse_multipart_form()

        video_path = save_upload(form, "video_file", job_id)
        if video_path is None:
            video_path = resolve_existing_path(field_value(form, "video_path"))

        subtitles_path = save_upload(form, "subtitles_file", job_id)
        if subtitles_path is None:
            subtitles_path = resolve_existing_path(field_value(form, "subtitles_path"))

        if video_path is None:
            raise ValueError("需要提供 mp4 文件或视频路径。")
        if subtitles_path is None:
            raise ValueError("需要提供 srt/vtt 文件或字幕路径。")

        offset = form_float(form, "offset", 0.0)
        cues = load_subtitles(subtitles_path)
        if offset:
            cues = apply_offset(cues, offset)

        mode = field_value(form, "mode", "share")
        if mode not in {"share", "keyword"}:
            raise ValueError("未知的剪辑模式。")
        if mode == "share":
            plan = build_share_highlight_plan(
                cues=cues,
                source_subtitles=str(subtitles_path),
                top_n=form_int(form, "top", 8),
                min_duration=form_float(form, "min_duration", 60.0),
                max_duration=form_float(form, "max_duration", 180.0),
                pause_threshold=form_float(form, "pause_threshold", 1.5),
            )
        else:
            raw_keywords = field_value(form, "keywords")
            keywords = parse_keywords(raw_keywords) if raw_keywords else DEFAULT_KEYWORDS
            plan = build_highlight_plan(
                cues=cues,
                source_subtitles=str(subtitles_path),
                keywords=keywords,
                top_n=form_int(form, "top", 8),
                min_duration=form_float(form, "min_duration", 20.0),
                max_duration=form_float(form, "max_duration", 90.0),
                context_before=form_float(form, "before", 2.0),
                context_after=form_float(form, "after", 2.0),
            )

        recap = build_plan_recap(cues, plan)
        apply_default_clip_selection(plan, recap)
        transcript_segments = build_transcript_segments(cues, list(plan.get("clips", [])))
        plan["recap"] = recap
        plan["transcript_segments"] = transcript_segments
        job_path = job_dir(job_id)
        job_path.mkdir(parents=True, exist_ok=True)
        plan_path = job_path / "clip_plan.json"
        review_path = job_path / "review.md"
        recap_path = job_path / "recap.md"
        recap_json_path = job_path / "recap.json"
        plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        write_review_markdown(plan, review_path)
        recap_json_path.write_text(json.dumps(recap, ensure_ascii=False, indent=2), encoding="utf-8")
        write_recap_markdown(recap, recap_path)
        write_job_state(
            job_id,
            {
                "job_id": job_id,
                "video_path": str(video_path),
                "subtitles_path": str(subtitles_path),
                "plan_path": str(plan_path),
                "review_path": str(review_path),
                "recap_path": str(recap_path),
                "recap_json_path": str(recap_json_path),
                "mode": mode,
            },
        )

        self.send_json(
            {
                "job_id": job_id,
                "video_path": str(video_path),
                "video_url": media_url(video_path),
                "subtitles_path": str(subtitles_path),
                "plan_path": str(plan_path),
                "review_path": str(review_path),
                "recap_path": str(recap_path),
                "recap": recap,
                "transcript_segments": transcript_segments,
                "plan": plan,
            }
        )

    def handle_rewrite_metadata(self) -> None:
        payload = self.read_json()
        job_id = safe_job_id(str(payload.get("job_id") or new_job_id()))
        plan = payload.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("缺少可改写的 clip plan。")
        if not any(clip.get("enabled", True) for clip in plan.get("clips", [])):
            raise ValueError("请先选择至少一个片段。")

        rewritten = rewrite_plan_metadata(plan)
        state = read_job_state(job_id)
        job_path = job_dir(job_id)
        job_path.mkdir(parents=True, exist_ok=True)
        rewritten_path = job_path / "clip_plan.rewritten.json"
        rewritten_path.write_text(json.dumps(rewritten, ensure_ascii=False, indent=2), encoding="utf-8")
        write_job_state(
            job_id,
            {
                **state,
                "job_id": job_id,
                "rewritten_plan_path": str(rewritten_path),
            },
        )
        self.send_json({"job_id": job_id, "plan": rewritten, "clips": rewritten.get("clips", [])})

    def handle_cut(self) -> None:
        payload = self.read_json()
        job_id = safe_job_id(str(payload.get("job_id") or new_job_id()))
        state = read_job_state(job_id)

        plan = payload.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("缺少可剪辑的 clip plan。")

        video_path = resolve_existing_path(str(payload.get("video_path") or state.get("video_path") or ""))
        subtitles_path = resolve_existing_path(str(payload.get("subtitles_path") or state.get("subtitles_path") or ""))
        if video_path is None:
            raise ValueError("需要提供源视频路径。")

        handle_before = float(payload.get("handle_before") or 0.0)
        handle_after = float(payload.get("handle_after") or 0.0)
        offset = float(payload.get("offset") or 0.0)
        stream_copy = bool(payload.get("copy"))
        burn_subtitles = bool(payload.get("burn_subtitles"))
        subtitle_filter_path = subtitles_path if burn_subtitles else None
        if burn_subtitles and subtitle_filter_path is None:
            raise ValueError("烧录字幕需要提供字幕文件。")

        clips = [clip for clip in plan.get("clips", []) if clip.get("enabled", True)]
        if not clips:
            raise ValueError("没有启用的片段。")

        job_path = job_dir(job_id)
        clips_dir = job_path / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        (job_path / "clip_plan.edited.json").write_text(
            json.dumps(plan, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        results = []
        for index, clip in enumerate(clips, start=1):
            start = parse_timestamp(str(clip["start"])) + offset - handle_before
            end = parse_timestamp(str(clip["end"])) + offset + handle_after
            start = max(0.0, start)
            end = max(start + 0.5, end)

            clip_id = safe_filename(str(clip.get("id") or f"clip_{index:03d}")).rsplit(".", 1)[0]
            output_path = clips_dir / f"{clip_id}.mp4"
            cut_clip(
                video_path=video_path,
                output_path=output_path,
                start_seconds=start,
                end_seconds=end,
                stream_copy=stream_copy,
                burn_subtitles=subtitle_filter_path,
            )
            metadata = generate_clip_metadata(clip, index)
            result = {
                "id": clip_id,
                "path": str(output_path),
                "url": media_url(output_path),
                "start": format_timestamp(start),
                "end": format_timestamp(end),
                "duration_seconds": round(end - start, 3),
                **metadata,
            }
            results.append(result)

        metadata_path = job_path / "clip_metadata.json"
        metadata_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        write_job_state(
            job_id,
            {
                **state,
                "job_id": job_id,
                "video_path": str(video_path),
                "subtitles_path": str(subtitles_path) if subtitles_path else "",
                "clips_dir": str(clips_dir),
                "metadata_path": str(metadata_path),
            },
        )
        self.send_json({"job_id": job_id, "clips_dir": str(clips_dir), "metadata_path": str(metadata_path), "clips": results})

    def handle_translation_pack(self) -> None:
        payload = self.read_json()
        job_id = safe_job_id(str(payload.get("job_id") or new_job_id()))
        state = read_job_state(job_id)
        plan = payload.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("缺少可生成翻译包的 clip plan。")
        subtitles_path = resolve_existing_path(str(payload.get("subtitles_path") or state.get("subtitles_path") or ""))
        if subtitles_path is None:
            raise ValueError("需要提供字幕路径。")
        languages = payload.get("languages")
        if not isinstance(languages, list):
            raise ValueError("请选择目标语言。")

        cues = load_subtitles(subtitles_path)
        pack = build_translation_pack(
            cues=cues,
            clips=list(plan.get("clips", [])),
            languages=[str(language) for language in languages],
            output_dir=job_dir(job_id),
            source_subtitles=subtitles_path,
        )
        write_job_state(
            job_id,
            {
                **state,
                "job_id": job_id,
                "translation_manifest_path": pack.get("manifest_path", ""),
                "translation_pack_dir": pack.get("pack_dir", ""),
            },
        )
        self.send_json({"job_id": job_id, **pack})

    def handle_optimize_subtitles(self) -> None:
        payload = self.read_json()
        job_id = safe_job_id(str(payload.get("job_id") or new_job_id()))
        language = str(payload.get("language") or "")
        raw_paths = payload.get("subtitle_paths")
        if isinstance(raw_paths, str):
            subtitle_paths = [line.strip() for line in raw_paths.splitlines() if line.strip()]
        elif isinstance(raw_paths, list):
            subtitle_paths = [str(path).strip() for path in raw_paths if str(path).strip()]
        else:
            subtitle_paths = []
        if not subtitle_paths:
            raise ValueError("请提供至少一个翻译后的 SRT 路径。")

        output_dir = job_dir(job_id) / "translations" / "optimized"
        results = []
        for raw_path in subtitle_paths:
            path = resolve_existing_path(raw_path)
            if path is None:
                raise ValueError(f"字幕文件不存在：{raw_path}")
            results.append(optimize_subtitle_file(path, output_dir, language))

        state = read_job_state(job_id)
        write_job_state(
            job_id,
            {
                **state,
                "job_id": job_id,
                "optimized_subtitles_dir": str(output_dir),
            },
        )
        self.send_json({"job_id": job_id, "optimized_dir": str(output_dir), "files": results})

    def handle_asset_manifest(self) -> None:
        payload = self.read_json()
        job_id = safe_job_id(str(payload.get("job_id") or new_job_id()))
        state = read_job_state(job_id)
        plan = payload.get("plan")
        if not isinstance(plan, dict):
            raise ValueError("缺少可生成资产清单的 clip plan。")

        manifest = build_asset_manifest(
            video_path=str(payload.get("video_path") or state.get("video_path") or ""),
            subtitles_path=str(payload.get("subtitles_path") or state.get("subtitles_path") or ""),
            plan=plan,
            clip_outputs=list(payload.get("clips") or []),
            translation_pack=payload.get("translation_pack") if isinstance(payload.get("translation_pack"), dict) else None,
            optimized_subtitles=payload.get("optimized_subtitles")
            if isinstance(payload.get("optimized_subtitles"), dict)
            else None,
        )
        output_dir = job_dir(job_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        json_path = output_dir / "asset_manifest.json"
        markdown_path = output_dir / "asset_manifest.md"
        write_asset_manifest(manifest, json_path, markdown_path)
        write_job_state(
            job_id,
            {
                **state,
                "job_id": job_id,
                "asset_manifest_path": str(json_path),
                "asset_manifest_markdown_path": str(markdown_path),
            },
        )
        self.send_json(
            {
                "job_id": job_id,
                "manifest": manifest,
                "manifest_path": str(json_path),
                "markdown_path": str(markdown_path),
            }
        )

    def parse_multipart_form(self) -> cgi.FieldStorage:
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in content_type:
            raise ValueError("Expected multipart/form-data.")
        environ = {
            "REQUEST_METHOD": "POST",
            "CONTENT_TYPE": content_type,
            "CONTENT_LENGTH": self.headers.get("Content-Length", "0"),
        }
        return cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ=environ)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def send_html(self, html: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_exception(self, exc: Exception) -> None:
        traceback.print_exc()
        status = HTTPStatus.BAD_REQUEST if isinstance(exc, ValueError) else HTTPStatus.INTERNAL_SERVER_ERROR
        self.send_json({"error": str(exc)}, status)

    def send_media(self, query: str) -> None:
        params = parse_qs(query)
        raw_path = params.get("path", [""])[0]
        if not raw_path:
            raise ValueError("Missing media path.")
        path = resolve_existing_path(raw_path)
        if path is None or not path.is_file():
            raise ValueError("Media file not found.")
        if not is_under(path, ROOT_DIR):
            self.send_json({"error": "Media preview only serves files inside this workspace."}, HTTPStatus.FORBIDDEN)
            return

        file_size = path.stat().st_size
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        start = 0
        end = file_size - 1
        status = HTTPStatus.OK

        range_header = self.headers.get("Range")
        if range_header and range_header.startswith("bytes="):
            status = HTTPStatus.PARTIAL_CONTENT
            range_value = range_header.removeprefix("bytes=").split(",", 1)[0]
            start_raw, _, end_raw = range_value.partition("-")
            if start_raw:
                start = int(start_raw)
            if end_raw:
                end = min(file_size - 1, int(end_raw))
            if start >= file_size:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return

        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.end_headers()

        with path.open("rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                remaining -= len(chunk)


def new_job_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def safe_job_id(value: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", value).strip(".-")
    return safe or new_job_id()


def job_dir(job_id: str) -> Path:
    return WEB_JOBS_DIR / safe_job_id(job_id)


def write_job_state(job_id: str, state: dict[str, Any]) -> None:
    path = job_dir(job_id)
    path.mkdir(parents=True, exist_ok=True)
    (path / "job.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def read_job_state(job_id: str) -> dict[str, Any]:
    path = job_dir(job_id) / "job.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def latest_job_state() -> dict[str, Any] | None:
    if not WEB_JOBS_DIR.exists():
        return None
    state_files = sorted(WEB_JOBS_DIR.glob("*/job.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    for state_file in state_files:
        try:
            state = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if state.get("video_path"):
            return state
    return None


def field_value(form: cgi.FieldStorage, name: str, default: str = "") -> str:
    if name not in form:
        return default
    item = form[name]
    if isinstance(item, list):
        item = item[0]
    if getattr(item, "filename", ""):
        return default
    return str(item.value).strip()


def form_float(form: cgi.FieldStorage, name: str, default: float) -> float:
    value = field_value(form, name)
    return float(value) if value else default


def form_int(form: cgi.FieldStorage, name: str, default: int) -> int:
    value = field_value(form, name)
    return int(value) if value else default


def save_upload(form: cgi.FieldStorage, name: str, job_id: str) -> Path | None:
    if name not in form:
        return None
    item = form[name]
    if isinstance(item, list):
        item = item[0]
    filename = getattr(item, "filename", "") or ""
    if not filename:
        return None

    upload_dir = INPUT_DIR / "uploads" / safe_job_id(job_id)
    upload_dir.mkdir(parents=True, exist_ok=True)
    destination = unique_path(upload_dir / safe_filename(Path(filename).name))
    with destination.open("wb") as output:
        shutil.copyfileobj(item.file, output)
    return destination.resolve()


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    for index in range(2, 10_000):
        candidate = path.with_name(f"{stem}-{index}{suffix}")
        if not candidate.exists():
            return candidate
    raise ValueError(f"Could not create a unique path for {path}")


def safe_filename(value: str) -> str:
    name = re.sub(r"[^\w.\-()]+", "_", value, flags=re.UNICODE).strip("._")
    return name or "clip"


def resolve_existing_path(raw: str | None) -> Path | None:
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = ROOT_DIR / path
    path = path.resolve()
    if not path.exists():
        raise ValueError(f"文件不存在：{raw}")
    return path


def maybe_existing_path(raw: str | None) -> Path | None:
    try:
        return resolve_existing_path(raw)
    except ValueError:
        return None


def is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def media_url(path: Path) -> str:
    if not is_under(path, ROOT_DIR):
        return ""
    return f"/media?path={quote(str(path.resolve()))}"


def run(host: str = "127.0.0.1", port: int = 8787) -> None:
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    WEB_JOBS_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadedHTTPServer((host, port), ClipperWebHandler)
    display_host = "127.0.0.1" if host in ("", "0.0.0.0") else host
    print(f"Clipper web app running at http://{display_host}:{port}")
    print("Press Ctrl+C to stop.")
    server.serve_forever()


INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>自动剪辑工作台</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #f6f7f5;
      --panel: #ffffff;
      --ink: #1c201d;
      --muted: #667067;
      --line: #d9ded8;
      --accent: #217a55;
      --accent-ink: #ffffff;
      --soft: #edf4ef;
      --warn: #9b4f1d;
      --danger: #b3393a;
      --shadow: 0 12px 30px rgba(24, 33, 27, 0.08);
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font-size: 14px;
    }
    button, input, textarea, select {
      font: inherit;
    }
    button {
      border: 1px solid var(--line);
      background: var(--panel);
      color: var(--ink);
      border-radius: 7px;
      min-height: 36px;
      padding: 0 12px;
      cursor: pointer;
    }
    button.primary {
      border-color: var(--accent);
      background: var(--accent);
      color: var(--accent-ink);
    }
    button:disabled {
      opacity: 0.55;
      cursor: progress;
    }
    label {
      display: grid;
      gap: 6px;
      color: var(--muted);
      font-size: 12px;
      min-width: 0;
    }
    input, textarea {
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 7px;
      background: #fff;
      color: var(--ink);
      padding: 9px 10px;
      outline: none;
    }
    textarea {
      resize: vertical;
      min-height: 74px;
      line-height: 1.5;
    }
    input:focus, textarea:focus, select:focus {
      border-color: var(--accent);
      box-shadow: 0 0 0 3px rgba(33, 122, 85, 0.14);
    }
    select {
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 7px;
      background: #fff;
      color: var(--ink);
      padding: 9px 10px;
      outline: none;
    }
    .app {
      min-height: 100vh;
      display: grid;
      grid-template-rows: auto 1fr;
    }
    header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      padding: 14px 22px;
      border-bottom: 1px solid var(--line);
      background: rgba(255, 255, 255, 0.86);
      position: sticky;
      top: 0;
      z-index: 10;
      backdrop-filter: blur(12px);
    }
    h1 {
      margin: 0;
      font-size: 18px;
      letter-spacing: 0;
    }
    .status {
      min-height: 20px;
      color: var(--muted);
      text-align: right;
    }
    .status.error {
      color: var(--danger);
    }
    main {
      display: grid;
      grid-template-columns: minmax(320px, 430px) minmax(0, 1fr);
      gap: 18px;
      padding: 18px;
      align-items: start;
    }
    .panel {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: var(--shadow);
    }
    .controls {
      padding: 16px;
      display: grid;
      gap: 12px;
      position: sticky;
      top: 66px;
    }
    .workflow-card {
      display: grid;
      gap: 12px;
      padding: 14px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fff;
    }
    .workflow-card-head {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: start;
    }
    .workflow-card h2 {
      margin: 0;
      font-size: 15px;
      letter-spacing: 0;
    }
    .eyebrow {
      margin: 0 0 3px;
      color: var(--muted);
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    .file-status-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }
    .status-chip {
      min-height: 34px;
      border: 1px solid var(--line);
      border-radius: 7px;
      display: grid;
      place-items: center;
      color: var(--muted);
      background: #fafbf9;
      font-size: 12px;
      font-weight: 650;
      white-space: nowrap;
    }
    .status-chip.ready {
      border-color: rgba(33, 122, 85, 0.35);
      background: var(--soft);
      color: var(--accent);
    }
    .control-detail {
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fafbf9;
      overflow: hidden;
    }
    .control-detail summary {
      min-height: 38px;
      display: flex;
      align-items: center;
      padding: 0 12px;
      cursor: pointer;
      color: var(--ink);
      font-weight: 650;
      list-style: none;
    }
    .control-detail summary::-webkit-details-marker {
      display: none;
    }
    .control-detail summary::after {
      content: "⌄";
      margin-left: auto;
      color: var(--muted);
      font-size: 14px;
    }
    .control-detail[open] summary::after {
      transform: rotate(180deg);
    }
    .detail-body {
      display: grid;
      gap: 12px;
      padding: 0 12px 12px;
    }
    button.primary-action {
      width: 100%;
      min-height: 42px;
      font-weight: 750;
    }
    .section-title {
      margin: 0;
      font-size: 13px;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    .grid-2 {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }
    .grid-3 {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 10px;
    }
    .actions {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }
    .language-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }
    .button-link {
      border: 1px solid var(--line);
      background: var(--panel);
      color: var(--ink);
      border-radius: 7px;
      min-height: 36px;
      padding: 0 12px;
      display: inline-flex;
      align-items: center;
      text-decoration: none;
      white-space: nowrap;
    }
    .stepbar {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 8px;
    }
    .step {
      min-height: 34px;
      border: 1px solid var(--line);
      border-radius: 7px;
      display: grid;
      place-items: center;
      color: var(--muted);
      background: #fafbf9;
      font-size: 12px;
      white-space: nowrap;
    }
    .step.done {
      border-color: rgba(33, 122, 85, 0.35);
      background: var(--soft);
      color: var(--accent);
      font-weight: 650;
    }
    .muted-panel {
      display: grid;
      gap: 12px;
      padding: 12px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fafbf9;
    }
    .muted-panel.disabled {
      opacity: 0.58;
    }
    .workspace {
      display: grid;
      gap: 18px;
      min-width: 0;
    }
    .video-panel {
      padding: 12px;
    }
    .recap-panel {
      padding: 16px;
      display: grid;
      gap: 14px;
    }
    .recap-panel h2, .recap-panel h3 {
      margin: 0;
      letter-spacing: 0;
    }
    .recap-panel h2 {
      font-size: 17px;
    }
    .recap-panel h3 {
      font-size: 13px;
      color: var(--muted);
    }
    .recap-summary {
      margin: 0;
      line-height: 1.6;
    }
    .recap-pills {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .recap-list {
      display: grid;
      gap: 8px;
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .recap-list li {
      line-height: 1.5;
      color: var(--ink);
    }
    .recap-recommendations {
      display: grid;
      gap: 8px;
    }
    .recap-item {
      display: grid;
      gap: 6px;
      padding: 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fafbf9;
    }
    .recap-item-top {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }
    .recap-title {
      font-weight: 700;
      min-width: 0;
    }
    .selection-advice {
      display: grid;
      gap: 10px;
      padding: 12px;
      border: 1px solid rgba(33, 122, 85, 0.24);
      border-radius: 8px;
      background: var(--soft);
    }
    .transcript-panel {
      padding: 16px;
      display: grid;
      gap: 12px;
    }
    .transcript-head {
      display: flex;
      justify-content: space-between;
      gap: 12px;
      align-items: center;
      flex-wrap: wrap;
    }
    .transcript-head h2 {
      margin: 0;
      font-size: 17px;
    }
    .transcript-tools {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
      justify-content: space-between;
    }
    .segmented {
      display: inline-flex;
      padding: 3px;
      gap: 3px;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #fafbf9;
    }
    .segmented button {
      min-height: 30px;
      border: 0;
      background: transparent;
      color: var(--muted);
      border-radius: 6px;
      padding: 0 9px;
    }
    .segmented button.active {
      background: #fff;
      color: var(--accent);
      box-shadow: var(--shadow);
      font-weight: 700;
    }
    .transcript-count {
      color: var(--muted);
      font-size: 12px;
    }
    .transcript-scroll {
      display: grid;
      gap: 6px;
      max-height: 520px;
      overflow: auto;
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 10px;
      background: #fff;
    }
    .transcript-cue {
      display: grid;
      grid-template-columns: 126px minmax(0, 1fr);
      gap: 10px;
      padding: 7px 8px;
      border-radius: 7px;
      line-height: 1.55;
    }
    .transcript-panel.hide-times .transcript-cue {
      grid-template-columns: minmax(0, 1fr);
    }
    .transcript-paragraph {
      display: grid;
      grid-template-columns: 126px minmax(0, 1fr);
      gap: 12px;
      padding: 12px;
      border: 1px solid #edf0ec;
      border-radius: 8px;
      line-height: 1.75;
      background: #fff;
    }
    .transcript-panel.hide-times .transcript-paragraph {
      grid-template-columns: minmax(0, 1fr);
    }
    .transcript-paragraph.candidate {
      background: #f8fbf8;
      border-color: #dfe8df;
    }
    .transcript-paragraph.selected {
      background: #eef7f1;
      border-color: rgba(33, 122, 85, 0.36);
    }
    .transcript-paragraph-body {
      display: grid;
      gap: 8px;
      min-width: 0;
    }
    .transcript-paragraph-text {
      color: var(--ink);
      font-size: 14px;
    }
    .transcript-sentence {
      border-radius: 6px;
      padding: 1px 2px;
    }
    .transcript-sentence.candidate {
      background: rgba(33, 122, 85, 0.08);
    }
    .transcript-sentence.selected {
      background: rgba(33, 122, 85, 0.16);
      box-shadow: 0 0 0 1px rgba(33, 122, 85, 0.18);
      cursor: pointer;
    }
    .transcript-paragraph-clips {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
      align-items: center;
    }
    .transcript-cue.candidate {
      background: #f4f7f3;
      border: 1px solid #e2e8e0;
    }
    .transcript-cue.selected {
      background: #e8f4ed;
      border-color: rgba(33, 122, 85, 0.36);
    }
    .transcript-time {
      color: var(--muted);
      font-size: 12px;
      font-variant-numeric: tabular-nums;
    }
    .transcript-panel.hide-times .transcript-time {
      display: none;
    }
    .transcript-text {
      display: grid;
      gap: 4px;
      min-width: 0;
    }
    .clip-token {
      min-height: 24px;
      border-radius: 999px;
      border: 1px solid var(--line);
      background: #fff;
      padding: 0 8px;
      font-size: 12px;
      color: var(--muted);
      cursor: pointer;
    }
    .clip-token.selected {
      color: var(--accent);
      border-color: rgba(33, 122, 85, 0.4);
      background: var(--soft);
      font-weight: 700;
    }
    video {
      width: 100%;
      max-height: 48vh;
      background: #111;
      border-radius: 7px;
      display: block;
    }
    .clip-list, .result-list {
      display: grid;
      gap: 10px;
    }
    .clip-row, .result-row {
      display: grid;
      gap: 12px;
      padding: 12px;
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
    }
    .clip-row.selected {
      border-color: rgba(33, 122, 85, 0.34);
      background: #fbfefc;
    }
    .clip-top, .result-top {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr) auto;
      gap: 10px;
      align-items: start;
    }
    .clip-main {
      display: grid;
      gap: 7px;
      min-width: 0;
    }
    .clip-title-line {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      min-width: 0;
    }
    .clip-title-text {
      font-weight: 750;
      color: var(--ink);
      min-width: 0;
    }
    .clip-summary {
      margin: 0;
      color: var(--ink);
      line-height: 1.55;
    }
    .clip-meta {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }
    .clip-actions {
      display: flex;
      flex-wrap: wrap;
      justify-content: flex-end;
      gap: 8px;
    }
    .clip-details {
      display: grid;
      gap: 10px;
      padding-top: 10px;
      border-top: 1px solid var(--line);
    }
    .clip-reason {
      padding: 10px;
      border-radius: 7px;
      background: #fafbf9;
      border: 1px solid var(--line);
      color: var(--muted);
      line-height: 1.5;
    }
    .clip-id {
      font-weight: 700;
      color: var(--accent);
      min-width: 68px;
    }
    .clip-heading {
      display: flex;
      align-items: center;
      gap: 8px;
      min-width: 0;
      flex-wrap: wrap;
    }
    .pill {
      min-height: 28px;
      display: inline-grid;
      place-items: center;
      border-radius: 999px;
      padding: 0 10px;
      background: var(--soft);
      color: var(--accent);
      font-size: 12px;
      white-space: nowrap;
    }
    .time-grid {
      display: grid;
      grid-template-columns: 1fr 1fr 100px;
      gap: 10px;
    }
    .path {
      color: var(--muted);
      overflow-wrap: anywhere;
      font-size: 12px;
    }
    .empty {
      padding: 28px;
      border: 1px dashed var(--line);
      border-radius: 8px;
      color: var(--muted);
      background: rgba(255, 255, 255, 0.5);
      text-align: center;
    }
    .switch {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      color: var(--ink);
      font-size: 13px;
      white-space: nowrap;
    }
    .switch input {
      width: 18px;
      height: 18px;
      padding: 0;
      accent-color: var(--accent);
    }
    .hidden {
      display: none !important;
    }
    .result-row video {
      max-height: 260px;
    }
    @media (max-width: 980px) {
      main {
        grid-template-columns: 1fr;
      }
      .controls {
        position: static;
      }
    }
    @media (max-width: 640px) {
      header {
        display: grid;
        align-items: start;
      }
      .status {
        text-align: left;
      }
      main {
        padding: 12px;
      }
      .grid-2, .grid-3, .time-grid, .clip-top, .result-top, .file-status-grid {
        grid-template-columns: 1fr;
      }
      .language-grid {
        grid-template-columns: 1fr;
      }
      .clip-actions {
        justify-content: flex-start;
      }
      .transcript-cue, .transcript-paragraph {
        grid-template-columns: 1fr;
      }
      .stepbar {
        grid-template-columns: 1fr 1fr;
      }
    }
  </style>
</head>
<body>
  <div class="app">
    <header>
      <h1>自动剪辑工作台</h1>
      <div id="status" class="status"></div>
    </header>

    <main>
      <form id="planForm" class="panel controls">
        <div class="stepbar">
          <div id="videoStep" class="step">1 视频</div>
          <div id="subtitleStep" class="step">2 字幕</div>
          <div id="planStep" class="step">3 高亮</div>
          <div id="cutStep" class="step">4 成片</div>
        </div>

        <section class="workflow-card">
          <div class="workflow-card-head">
            <div>
              <p class="eyebrow">素材</p>
              <h2>视频与字幕</h2>
            </div>
          </div>
          <div class="file-status-grid">
            <div id="videoReadyText" class="status-chip">等待视频</div>
            <div id="subtitleReadyText" class="status-chip">等待字幕</div>
          </div>
          <label>视频文件
            <input id="videoFile" name="video_file" type="file" accept="video/mp4,video/*" />
          </label>
          <details class="control-detail">
            <summary>视频路径</summary>
            <div class="detail-body">
              <label>视频路径
                <input id="videoPath" name="video_path" placeholder="选择视频后自动填入" />
              </label>
            </div>
          </details>
          <div id="subtitlePanel" class="muted-panel disabled">
            <div class="actions">
              <a class="button-link" href="https://pet.run.ingarena.net/video-subtitle-generation" target="_blank" rel="noreferrer">打开 PET 生成 SRT</a>
              <button id="copyVideoPathButton" type="button" disabled>复制视频路径</button>
            </div>
            <label>字幕文件
              <input id="subtitleFile" name="subtitles_file" type="file" accept=".srt,.vtt,text/vtt" />
            </label>
            <details class="control-detail">
              <summary>字幕路径</summary>
              <div class="detail-body">
                <label>字幕路径
                  <input id="subtitlePath" name="subtitles_path" placeholder="PET 生成后填入 .srt / .vtt 路径" />
                </label>
              </div>
            </details>
          </div>
        </section>

        <section class="workflow-card">
          <div class="workflow-card-head">
            <div>
              <p class="eyebrow">分析</p>
              <h2>复盘与推荐</h2>
            </div>
          </div>
          <div class="grid-2">
            <label>剪辑模式
              <select id="clipMode" name="mode">
                <option value="share" selected>分享片段</option>
                <option value="keyword">关键词短切</option>
              </select>
            </label>
            <label>推荐数量
              <input name="top" type="number" min="1" max="50" value="8" />
            </label>
          </div>
          <label class="keyword-only">关键词
            <textarea name="keywords">重点,关键,核心,问题,痛点,结论,风险,机会,下一步,客户,用户,数据,方案</textarea>
          </label>
          <div class="grid-2">
            <label>最短时长
              <input id="minDuration" name="min_duration" type="number" min="1" step="1" value="60" />
            </label>
            <label>最长时长
              <input id="maxDuration" name="max_duration" type="number" min="5" step="1" value="180" />
            </label>
          </div>
          <details class="control-detail">
            <summary>高级参数</summary>
            <div class="detail-body">
              <div class="grid-3">
                <label class="share-only">停顿阈值
                  <input id="pauseThreshold" name="pause_threshold" type="number" min="0.2" step="0.1" value="1.5" />
                </label>
                <label class="keyword-only">前置秒数
                  <input name="before" type="number" min="0" step="0.5" value="2" />
                </label>
                <label class="keyword-only">后置秒数
                  <input name="after" type="number" min="0" step="0.5" value="2" />
                </label>
                <label>字幕偏移
                  <input name="offset" type="number" step="0.1" value="0" />
                </label>
              </div>
            </div>
          </details>
          <div class="actions">
            <button id="generateButton" class="primary primary-action" type="submit" disabled>分析素材并推荐片段</button>
          </div>
        </section>

        <section id="exportSection" class="workflow-card hidden">
          <div class="workflow-card-head">
            <div>
              <p class="eyebrow">导出</p>
              <h2>剪辑成片</h2>
            </div>
          </div>
          <div class="grid-2">
            <label>片头余量
              <input id="handleBefore" type="number" min="0" step="0.1" value="1.5" />
            </label>
            <label>片尾余量
              <input id="handleAfter" type="number" min="0" step="0.1" value="1.5" />
            </label>
          </div>
          <div class="grid-2">
            <label>视频偏移
              <input id="cutOffset" type="number" step="0.1" value="0" />
            </label>
            <label class="switch">
              <input id="burnSubtitles" type="checkbox" />
              烧录字幕
            </label>
          </div>
          <div class="actions">
            <button id="cutButton" class="primary primary-action" type="button" disabled>剪辑并生成文案</button>
          </div>
        </section>

        <section id="translationSection" class="workflow-card hidden">
          <div class="workflow-card-head">
            <div>
              <p class="eyebrow">字幕</p>
              <h2>多语言翻译</h2>
            </div>
          </div>
          <div class="language-grid" id="translationLanguages">
            <label class="switch"><input type="checkbox" value="en" checked /> English</label>
            <label class="switch"><input type="checkbox" value="ja" checked /> 日本語</label>
            <label class="switch"><input type="checkbox" value="ko" /> 한국어</label>
            <label class="switch"><input type="checkbox" value="th" /> ไทย</label>
            <label class="switch"><input type="checkbox" value="id" /> Indonesia</label>
            <label class="switch"><input type="checkbox" value="vi" /> Tiếng Việt</label>
            <label class="switch"><input type="checkbox" value="es" /> Español</label>
          </div>
          <div class="actions">
            <button id="translationPackButton" type="button" disabled>生成翻译包</button>
            <a class="button-link" href="https://pet.run.ingarena.net/srt-translation" target="_blank" rel="noreferrer">打开 PET 翻译 SRT</a>
          </div>
          <label>翻译后字幕路径
            <textarea id="translatedSubtitlePaths" placeholder="每行一个 .srt 路径"></textarea>
          </label>
          <label>优化语言
            <select id="optimizeLanguage">
              <option value="en">English</option>
              <option value="ja">日本語</option>
              <option value="ko">한국어</option>
              <option value="th">ไทย</option>
              <option value="id">Bahasa Indonesia</option>
              <option value="vi">Tiếng Việt</option>
              <option value="es">Español</option>
            </select>
          </label>
          <div class="actions">
            <button id="optimizeSubtitlesButton" type="button" disabled>优化字幕</button>
          </div>
        </section>
      </form>

      <section class="workspace">
        <div class="panel video-panel">
          <video id="sourceVideo" controls preload="metadata"></video>
        </div>
        <div id="recapPanel" class="panel recap-panel hidden"></div>
        <div id="transcriptPanel" class="panel transcript-panel hidden"></div>
        <div id="assetPanel" class="panel recap-panel hidden"></div>
        <div id="clipList" class="clip-list">
          <div class="empty">等待生成候选片段</div>
        </div>
        <div id="resultList" class="result-list"></div>
        <div id="translationList" class="result-list"></div>
      </section>
    </main>
  </div>

  <script>
    const state = {
      jobId: "",
      videoPath: "",
      subtitlesPath: "",
      videoUrl: "",
      plan: null,
      recap: null,
      transcriptSegments: [],
      transcriptMode: "context",
      transcriptLayout: "paragraph",
      transcriptShowTimes: false,
      expandedClipIds: new Set(),
      finishedClips: [],
      translationPack: null,
      optimizedSubtitles: null,
      assetManifest: null
    };

    const $ = (selector, root = document) => root.querySelector(selector);
    const statusEl = $("#status");
    const planForm = $("#planForm");
    const clipModeSelect = $("#clipMode");
    const minDurationInput = $("#minDuration");
    const maxDurationInput = $("#maxDuration");
    const videoFileInput = $("#videoFile");
    const videoPathInput = $("#videoPath");
    const subtitleFileInput = $("#subtitleFile");
    const subtitlePathInput = $("#subtitlePath");
    const subtitlePanel = $("#subtitlePanel");
    const videoReadyText = $("#videoReadyText");
    const subtitleReadyText = $("#subtitleReadyText");
    const exportSection = $("#exportSection");
    const translationSection = $("#translationSection");
    const generateButton = $("#generateButton");
    const copyVideoPathButton = $("#copyVideoPathButton");
    const clipList = $("#clipList");
    const recapPanel = $("#recapPanel");
    const transcriptPanel = $("#transcriptPanel");
    const assetPanel = $("#assetPanel");
    const resultList = $("#resultList");
    const translationList = $("#translationList");
    const sourceVideo = $("#sourceVideo");
    const cutButton = $("#cutButton");
    const translationLanguages = $("#translationLanguages");
    const translationPackButton = $("#translationPackButton");
    const translatedSubtitlePathsInput = $("#translatedSubtitlePaths");
    const optimizeLanguageSelect = $("#optimizeLanguage");
    const optimizeSubtitlesButton = $("#optimizeSubtitlesButton");
    const steps = {
      video: $("#videoStep"),
      subtitle: $("#subtitleStep"),
      plan: $("#planStep"),
      cut: $("#cutStep")
    };

    applyModeControls(false);
    restoreLatestJob();

    clipModeSelect.addEventListener("change", () => {
      applyModeControls(true);
      state.plan = null;
      state.recap = null;
      state.transcriptSegments = [];
      state.transcriptMode = "context";
      state.transcriptLayout = "paragraph";
      state.transcriptShowTimes = false;
      state.expandedClipIds = new Set();
      state.finishedClips = [];
      state.translationPack = null;
      state.optimizedSubtitles = null;
      state.assetManifest = null;
      resultList.innerHTML = "";
      translationList.innerHTML = "";
      renderRecap();
      renderTranscript();
      renderAssetPanel();
      clipList.innerHTML = `<div class="empty">等待生成候选片段</div>`;
      updateControls();
    });

    videoFileInput.addEventListener("change", async () => {
      const file = videoFileInput.files?.[0];
      if (!file) return;
      setBusy(true, "正在保存视频到本地工作区...");
      try {
        const formData = new FormData();
        formData.append("video_file", file);
        if (state.jobId) {
          formData.append("job_id", state.jobId);
        }
        const response = await fetch("/api/stage-video", { method: "POST", body: formData });
        const data = await parseResponse(response);
        state.jobId = data.job_id;
        state.videoPath = data.video_path;
        state.videoUrl = data.video_url;
        videoPathInput.value = data.video_path;
        if (state.videoUrl) {
          sourceVideo.src = state.videoUrl;
        }
        videoFileInput.value = "";
        setStatus("视频已保存，下一步生成或导入字幕");
      } catch (error) {
        setStatus(error.message, true);
      } finally {
        setBusy(false);
      }
    });

    videoPathInput.addEventListener("input", () => {
      state.videoPath = videoPathInput.value.trim();
      state.videoUrl = "";
      updateControls();
    });

    subtitleFileInput.addEventListener("change", () => {
      if (subtitleFileInput.files?.[0]) {
        setStatus("字幕已选择，可以生成高亮候选");
      }
      updateControls();
    });

    subtitlePathInput.addEventListener("input", () => {
      state.subtitlesPath = subtitlePathInput.value.trim();
      updateControls();
    });

    translationLanguages.addEventListener("change", updateControls);
    translatedSubtitlePathsInput.addEventListener("input", updateControls);

    copyVideoPathButton.addEventListener("click", async () => {
      const path = currentVideoPath();
      if (!path) return;
      await navigator.clipboard.writeText(path);
      setStatus("视频路径已复制");
    });

    planForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!currentVideoPath() && !videoFileInput.files?.[0]) {
        setStatus("请先选择视频", true);
        return;
      }
      if (!currentSubtitlePath() && !subtitleFileInput.files?.[0]) {
        setStatus("请先生成或导入字幕", true);
        return;
      }
      setBusy(true, "正在生成候选片段...");
      resultList.innerHTML = "";
      translationList.innerHTML = "";
      state.recap = null;
      state.transcriptSegments = [];
      state.transcriptLayout = "paragraph";
      state.transcriptShowTimes = false;
      state.finishedClips = [];
      state.translationPack = null;
      state.optimizedSubtitles = null;
      state.assetManifest = null;
      renderRecap();
      renderTranscript();
      renderAssetPanel();
      try {
        const formData = new FormData(planForm);
        const response = await fetch("/api/plan", { method: "POST", body: formData });
        const data = await parseResponse(response);
        state.jobId = data.job_id;
        state.videoPath = data.video_path;
        state.subtitlesPath = data.subtitles_path;
        state.videoUrl = data.video_url;
        state.plan = data.plan;
        state.recap = data.recap || data.plan?.recap || null;
        state.transcriptSegments = data.transcript_segments || data.plan?.transcript_segments || [];
        state.transcriptMode = "context";
        state.transcriptLayout = "paragraph";
        state.transcriptShowTimes = false;
        state.expandedClipIds = defaultExpandedClipIds(state.plan);
        videoPathInput.value = data.video_path;
        subtitlePathInput.value = data.subtitles_path;
        if (state.videoUrl) {
          sourceVideo.src = state.videoUrl;
        }
        renderRecap();
        renderTranscript();
        renderAssetPanel();
        renderClips();
        setStatus(`已生成 ${state.plan.clips.length} 个候选片段`);
      } catch (error) {
        setStatus(error.message, true);
      } finally {
        setBusy(false);
      }
    });

    cutButton.addEventListener("click", async () => {
      if (!state.plan) return;
      syncPlanFromDom();
      setBusy(true, "正在剪辑并生成文案...");
      try {
        const response = await fetch("/api/cut", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            job_id: state.jobId,
            video_path: currentVideoPath(),
            subtitles_path: currentSubtitlePath(),
            plan: state.plan,
            handle_before: Number($("#handleBefore").value || 0),
            handle_after: Number($("#handleAfter").value || 0),
            offset: Number($("#cutOffset").value || 0),
            burn_subtitles: $("#burnSubtitles").checked
          })
        });
        const data = await parseResponse(response);
        state.finishedClips = data.clips || [];
        renderResults(data.clips);
        renderAssetPanel();
        setStatus(`已完成 ${data.clips.length} 个片段`);
        steps.cut.classList.add("done");
      } catch (error) {
        setStatus(error.message, true);
      } finally {
        setBusy(false);
      }
    });

    translationPackButton.addEventListener("click", async () => {
      if (!state.plan) return;
      syncPlanFromDom();
      const languages = selectedTranslationLanguages();
      if (!languages.length) {
        setStatus("请至少选择一种目标语言", true);
        return;
      }
      setBusy(true, "正在生成多语言翻译包...");
      try {
        const response = await fetch("/api/translation-pack", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            job_id: state.jobId,
            subtitles_path: currentSubtitlePath(),
            plan: state.plan,
            languages
          })
        });
        const data = await parseResponse(response);
        state.jobId = data.job_id || state.jobId;
        state.translationPack = data;
        renderTranslationPack(data);
        renderAssetPanel();
        setStatus(`已生成 ${data.tasks.length} 个语言翻译任务`);
      } catch (error) {
        setStatus(error.message, true);
      } finally {
        setBusy(false);
      }
    });

    optimizeSubtitlesButton.addEventListener("click", async () => {
      const paths = translatedSubtitlePathsInput.value.split("\n").map((path) => path.trim()).filter(Boolean);
      if (!paths.length) {
        setStatus("请填写翻译后的字幕路径", true);
        return;
      }
      setBusy(true, "正在优化字幕...");
      try {
        const response = await fetch("/api/optimize-subtitles", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            job_id: state.jobId,
            subtitle_paths: paths,
            language: optimizeLanguageSelect.value
          })
        });
        const data = await parseResponse(response);
        state.jobId = data.job_id || state.jobId;
        state.optimizedSubtitles = data;
        renderOptimizedSubtitles(data);
        renderAssetPanel();
        setStatus(`已优化 ${data.files.length} 个字幕文件`);
      } catch (error) {
        setStatus(error.message, true);
      } finally {
        setBusy(false);
      }
    });

    clipList.addEventListener("input", (event) => {
      const target = event.target;
      if (target.matches("[data-field]")) {
        updateClipField(target);
        renderSelectionAdvice();
        renderAssetPanel();
      }
    });

    clipList.addEventListener("change", (event) => {
      const target = event.target;
      if (target.matches("[data-field]")) {
        updateClipField(target);
        if (target.dataset.field === "enabled") {
          syncExpandedStateForEnabled(target);
          renderClips();
        }
        renderTranscript();
        renderSelectionAdvice();
        renderAssetPanel();
        updateControls();
      }
    });

    clipList.addEventListener("click", (event) => {
      const previewButton = event.target.closest("button[data-action='preview']");
      if (previewButton) {
        previewClip(Number(previewButton.dataset.index));
        return;
      }
      const detailsButton = event.target.closest("button[data-action='toggle-details']");
      if (detailsButton) {
        toggleClipDetails(Number(detailsButton.dataset.index));
      }
    });

    transcriptPanel.addEventListener("click", (event) => {
      const modeButton = event.target.closest("[data-transcript-mode]");
      if (modeButton) {
        state.transcriptMode = modeButton.dataset.transcriptMode;
        renderTranscript();
        return;
      }
      const layoutButton = event.target.closest("[data-transcript-layout]");
      if (layoutButton) {
        state.transcriptLayout = layoutButton.dataset.transcriptLayout;
        renderTranscript();
        return;
      }
      const timeButton = event.target.closest("[data-action='toggle-transcript-times']");
      if (timeButton) {
        state.transcriptShowTimes = !state.transcriptShowTimes;
        renderTranscript();
        return;
      }
      const token = event.target.closest("[data-clip-id]");
      if (token) {
        toggleClipEnabled(token.dataset.clipId);
        return;
      }
      const cue = event.target.closest("[data-primary-clip-id]");
      if (cue) {
        toggleClipEnabled(cue.dataset.primaryClipId);
      }
    });

    recapPanel.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-action='rewrite-metadata']");
      if (!button) return;
      rewriteSelectedMetadata();
    });

    assetPanel.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-action='export-assets']");
      if (!button) return;
      exportAssetManifest();
    });

    resultList.addEventListener("click", async (event) => {
      const button = event.target.closest("button[data-action='copy']");
      if (!button) return;
      const row = button.closest(".result-row");
      const text = `${$(".result-title", row).value}\n\n${$(".result-description", row).value}`;
      await navigator.clipboard.writeText(text);
      setStatus("标题和简介已复制");
    });

    function renderClips() {
      if (!state.plan || !state.plan.clips.length) {
        clipList.innerHTML = `<div class="empty">没有候选片段</div>`;
        return;
      }
      clipList.innerHTML = state.plan.clips.map((clip, index) => `
        <article class="clip-row ${clip.enabled !== false ? "selected" : ""}" data-index="${index}">
          <div class="clip-top">
            <label class="switch">
              <input type="checkbox" data-index="${index}" data-field="enabled" ${clip.enabled !== false ? "checked" : ""} />
              启用
            </label>
            <div class="clip-main">
              <div class="clip-title-line">
                <span class="clip-id">${escapeHtml(clip.id)}</span>
                <span class="clip-title-text">${escapeHtml(clip.title || "未命名片段")}</span>
              </div>
              <p class="clip-summary">${escapeHtml(compactClipSummary(clip))}</p>
              <div class="clip-meta">
                <span class="pill">${escapeHtml(clipRecommendationLabel(clip))}</span>
                ${clip.type ? `<span class="pill">${escapeHtml(clip.type)}</span>` : ""}
                <span class="path">${escapeHtml(clip.start || "-")} → ${escapeHtml(clip.end || "-")}</span>
                <span class="path">${escapeHtml(formatDuration(clip.duration_seconds || 0))}</span>
              </div>
            </div>
            <div class="clip-actions">
              <button type="button" data-action="preview" data-index="${index}">预览</button>
              <button type="button" data-action="toggle-details" data-index="${index}">${state.expandedClipIds.has(clip.id) ? "收起" : "编辑"}</button>
            </div>
          </div>
          <div class="clip-details ${state.expandedClipIds.has(clip.id) ? "" : "hidden"}">
            <label>标题
              <input data-index="${index}" data-field="title" value="${escapeAttr(clip.title || "")}" />
            </label>
            <label>摘要
              <textarea data-index="${index}" data-field="summary">${escapeHtml(clip.summary || "")}</textarea>
            </label>
            <label>简介
              <textarea data-index="${index}" data-field="description">${escapeHtml(clip.description || clip.summary || "")}</textarea>
            </label>
            <div class="time-grid">
              <label>开始
                <input data-index="${index}" data-field="start" value="${escapeAttr(clip.start || "")}" />
              </label>
              <label>结束
                <input data-index="${index}" data-field="end" value="${escapeAttr(clip.end || "")}" />
              </label>
              <label>时长
                <input value="${escapeAttr(String(clip.duration_seconds || ""))}" disabled />
              </label>
            </div>
            <label>逐字稿
              <textarea data-index="${index}" data-field="transcript">${escapeHtml(clip.transcript || "")}</textarea>
            </label>
            ${clip.reason ? `<div class="clip-reason">${escapeHtml(clip.reason)}</div>` : ""}
          </div>
        </article>
      `).join("");
    }

    function renderRecap() {
      const recap = state.recap;
      if (!recap) {
        recapPanel.classList.add("hidden");
        recapPanel.innerHTML = "";
        return;
      }

      const stats = recap.stats || {};
      const themes = recap.themes || [];
      const advice = recap.editing_advice || [];
      const recommended = recap.recommended_clips || [];
      const cautious = recap.cautious_clips || [];
      const similar = recap.similar_clips || [];
      recapPanel.classList.remove("hidden");
      recapPanel.innerHTML = `
        <h2>${escapeHtml(recap.title || "整体复盘与剪辑建议")}</h2>
        <p class="recap-summary">${escapeHtml(recap.overview || "")}</p>
        <div class="recap-pills">
          <span class="pill">素材 ${escapeHtml(stats.source_duration || "-")}</span>
          <span class="pill">${escapeHtml(String(stats.candidate_count ?? 0))} 个候选</span>
          <span class="pill">${escapeHtml(String(stats.recommended_count ?? 0))} 个优先剪</span>
        </div>
        ${themes.length ? `
          <h3>主题判断</h3>
          <ul class="recap-list">
            ${themes.map((theme) => `<li><strong>${escapeHtml(theme.name)}</strong>：${escapeHtml(theme.summary)}</li>`).join("")}
          </ul>
        ` : ""}
        ${advice.length ? `
          <h3>剪辑建议</h3>
          <ul class="recap-list">
            ${advice.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}
          </ul>
        ` : ""}
        <div id="selectionAdvice" class="selection-advice"></div>
        ${recommended.length ? `
          <h3>建议先看这些片段</h3>
          <div class="recap-recommendations">
            ${recommended.map((clip) => `
              <div class="recap-item">
                <div class="recap-item-top">
                  <span class="pill">${escapeHtml(clip.priority)}</span>
                  <span class="pill">${escapeHtml(clip.type)}</span>
                  <span class="path">${escapeHtml(clip.start)} → ${escapeHtml(clip.end)}</span>
                </div>
                <div class="recap-title">${escapeHtml(clip.id)} ${escapeHtml(clip.title)}</div>
                ${clip.summary ? `<div>${escapeHtml(clip.summary)}</div>` : ""}
                <div>${escapeHtml(clip.why)}</div>
                <div class="path">${escapeHtml(clip.suggested_edit)}</div>
              </div>
            `).join("")}
          </div>
        ` : ""}
        ${cautious.length ? `
          <h3>剪之前要多看一眼</h3>
          <ul class="recap-list">
            ${cautious.map((clip) => `<li>${escapeHtml(clip.id)} ${escapeHtml(clip.title)}：${escapeHtml(clip.reason)}</li>`).join("")}
          </ul>
        ` : ""}
        ${similar.length ? `
          <h3>相似片段与组合建议</h3>
          <div class="recap-recommendations">
            ${similar.map((group) => `
              <div class="recap-item">
                <div class="recap-item-top">
                  <span class="pill">${escapeHtml(group.action || "相似片段")}</span>
                  <span class="path">${escapeHtml((group.ids || []).join(" / "))}</span>
                </div>
                <div class="recap-title">${escapeHtml(group.theme || "相似主题")}</div>
                <div>${escapeHtml(group.reason || "")}</div>
                <div class="path">${escapeHtml(group.suggestion || "")}</div>
              </div>
            `).join("")}
          </div>
        ` : ""}
      `;
      renderSelectionAdvice();
    }

    function renderSelectionAdvice() {
      const container = $("#selectionAdvice", recapPanel);
      if (!container) return;
      const selected = selectedClips();
      if (!selected.length) {
        container.innerHTML = `
          <h3>已选片段剪辑建议</h3>
          <p class="recap-summary">还没有选择片段。可以在 transcript 高亮处点 clip 标签，或在候选卡片里勾选。</p>
        `;
        return;
      }

      const totalSeconds = selected.reduce((sum, clip) => sum + Number(clip.duration_seconds || 0), 0);
      const typeOrder = [...new Set(selected.map((clip) => clip.type).filter(Boolean))].join(" / ") || "混合片段";
      const totalAdvice = totalSeconds > 900
        ? "当前选择偏长，建议先收敛到 3-5 条最完整的片段。"
        : totalSeconds < 180
          ? "当前选择偏短，适合作为精华合集，也可以再补一个背景段。"
          : "当前选择适合作为一组内部分享片段。";
      const similarityAdvice = selectedSimilarityAdvice(selected);
      container.innerHTML = `
        <h3>已选片段剪辑建议</h3>
        <p class="recap-summary">已选 ${selected.length} 条，总时长约 ${escapeHtml(formatDuration(totalSeconds))}，类型覆盖 ${escapeHtml(typeOrder)}。${escapeHtml(totalAdvice)}</p>
        <div class="actions">
          <button type="button" data-action="rewrite-metadata">重写已选标题简介</button>
        </div>
        ${similarityAdvice.length ? `
          <ul class="recap-list">
            ${similarityAdvice.map((item) => `<li><strong>${escapeHtml(item.ids.join(" / "))}</strong>：${escapeHtml(item.message)}</li>`).join("")}
          </ul>
        ` : ""}
        <ul class="recap-list">
          ${selected.map((clip, index) => `
            <li><strong>${index + 1}. ${escapeHtml(clip.id)} ${escapeHtml(clip.title || "未命名片段")}</strong>：${escapeHtml(clip.summary || clip.reason || "建议预览确认内容完整性。")}</li>
          `).join("")}
        </ul>
      `;
    }

    function selectedSimilarityAdvice(selected) {
      const selectedIds = new Set(selected.map((clip) => clip.id));
      return (state.recap?.similar_clips || [])
        .map((group) => {
          const ids = (group.ids || []).filter((id) => selectedIds.has(id));
          if (ids.length < 2) return null;
          return {
            ids,
            message: group.suggestion || `${group.action || "建议复核"}，避免相似内容重复。`
          };
        })
        .filter(Boolean);
    }

    async function rewriteSelectedMetadata() {
      if (!state.plan) return;
      syncPlanFromDom();
      if (!selectedClips().length) {
        setStatus("请先选择至少一个片段", true);
        return;
      }
      setBusy(true, "正在重写已选标题简介...");
      try {
        const response = await fetch("/api/rewrite-metadata", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            job_id: state.jobId,
            plan: state.plan
          })
        });
        const data = await parseResponse(response);
        state.jobId = data.job_id || state.jobId;
        state.plan = data.plan;
        state.recap = data.plan?.recap || state.recap;
        state.expandedClipIds = defaultExpandedClipIds(state.plan);
        renderRecap();
        renderTranscript();
        renderClips();
        renderAssetPanel();
        setStatus("已重写选中片段的标题和简介");
      } catch (error) {
        setStatus(error.message, true);
      } finally {
        setBusy(false);
      }
    }

    function renderTranscript() {
      if (!state.transcriptSegments.length) {
        transcriptPanel.classList.add("hidden");
        transcriptPanel.innerHTML = "";
        return;
      }

      const selectedIds = new Set(selectedClips().map((clip) => clip.id));
      const visibleSegments = visibleTranscriptSegments();
      const visibleParagraphs = transcriptParagraphs(visibleSegments);
      const transcriptModeLabels = {
        candidates: "只看候选",
        context: "看上下文",
        full: "看全文"
      };
      const transcriptLayoutLabels = {
        paragraph: "段落",
        lines: "逐句"
      };
      transcriptPanel.classList.remove("hidden");
      transcriptPanel.classList.toggle("hide-times", !state.transcriptShowTimes);
      transcriptPanel.innerHTML = `
        <div class="transcript-head">
          <h2>逐字稿</h2>
          <span class="path">候选片段可多选/取消。</span>
        </div>
        <div class="transcript-tools">
          <div class="segmented">
            ${Object.entries(transcriptModeLabels).map(([mode, label]) => `
              <button class="${state.transcriptMode === mode ? "active" : ""}" type="button" data-transcript-mode="${escapeAttr(mode)}">${escapeHtml(label)}</button>
            `).join("")}
          </div>
          <div class="segmented">
            ${Object.entries(transcriptLayoutLabels).map(([layout, label]) => `
              <button class="${state.transcriptLayout === layout ? "active" : ""}" type="button" data-transcript-layout="${escapeAttr(layout)}">${escapeHtml(label)}</button>
            `).join("")}
          </div>
          <div class="segmented">
            <button class="${state.transcriptShowTimes ? "active" : ""}" type="button" data-action="toggle-transcript-times">时间戳</button>
          </div>
          <span class="transcript-count">${escapeHtml(transcriptCountLabel(visibleSegments.length, visibleParagraphs.length))}</span>
        </div>
        <div class="transcript-scroll">
          ${state.transcriptLayout === "lines"
            ? visibleSegments.map((item) => renderTranscriptCue(item, selectedIds)).join("")
            : visibleParagraphs.map((paragraph) => renderTranscriptParagraph(paragraph, selectedIds)).join("")}
        </div>
      `;
    }

    function renderTranscriptCue({ segment, index }, selectedIds) {
      const clipIds = uniqueClipIds(segment);
      const previousIds = new Set(index > 0 ? state.transcriptSegments[index - 1].clip_ids || [] : []);
      const enteringClipIds = clipIds.filter((id) => !previousIds.has(id));
      const isCandidate = clipIds.length > 0;
      const isSelected = clipIds.some((id) => selectedIds.has(id));
      return `
        <div class="transcript-cue ${isCandidate ? "candidate" : ""} ${isSelected ? "selected" : ""}" ${clipIds[0] ? `data-primary-clip-id="${escapeAttr(clipIds[0])}"` : ""}>
          <div class="transcript-time">${escapeHtml(segment.start)} → ${escapeHtml(segment.end)}</div>
          <div class="transcript-text">
            <div>${escapeHtml(segment.text)}</div>
            ${enteringClipIds.length ? `<div>${enteringClipIds.map((id) => renderClipToken(id, selectedIds)).join(" ")}</div>` : ""}
          </div>
        </div>
      `;
    }

    function renderTranscriptParagraph(paragraph, selectedIds) {
      const first = paragraph.items[0].segment;
      const last = paragraph.items[paragraph.items.length - 1].segment;
      const clipIds = paragraph.clipIds;
      const isCandidate = clipIds.length > 0;
      const isSelected = clipIds.some((id) => selectedIds.has(id));
      return `
        <div class="transcript-paragraph ${isCandidate ? "candidate" : ""} ${isSelected ? "selected" : ""}">
          <div class="transcript-time">${escapeHtml(first.start)} → ${escapeHtml(last.end)}</div>
          <div class="transcript-paragraph-body">
            <div class="transcript-paragraph-text">
              ${paragraph.items.map(({ segment }) => renderTranscriptSentence(segment, selectedIds)).join(" ")}
            </div>
            ${clipIds.length ? `<div class="transcript-paragraph-clips">${clipIds.map((id) => renderClipToken(id, selectedIds)).join("")}</div>` : ""}
          </div>
        </div>
      `;
    }

    function renderTranscriptSentence(segment, selectedIds) {
      const clipIds = uniqueClipIds(segment);
      const isCandidate = clipIds.length > 0;
      const isSelected = clipIds.some((id) => selectedIds.has(id));
      return `<span class="transcript-sentence ${isCandidate ? "candidate" : ""} ${isSelected ? "selected" : ""}" ${clipIds[0] ? `data-primary-clip-id="${escapeAttr(clipIds[0])}"` : ""}>${escapeHtml(segment.text)}</span>`;
    }

    function renderClipToken(id, selectedIds) {
      return `<button class="clip-token ${selectedIds.has(id) ? "selected" : ""}" type="button" data-clip-id="${escapeAttr(id)}">${escapeHtml(id)}</button>`;
    }

    function visibleTranscriptSegments() {
      const allSegments = state.transcriptSegments || [];
      if (state.transcriptMode === "full") {
        return allSegments.map((segment, index) => ({ segment, index }));
      }

      const candidateIndexes = new Set();
      allSegments.forEach((segment, index) => {
        if ((segment.clip_ids || []).length) {
          candidateIndexes.add(index);
        }
      });

      if (state.transcriptMode === "candidates") {
        return [...candidateIndexes]
          .sort((left, right) => left - right)
          .map((index) => ({ segment: allSegments[index], index }));
      }

      const contextIndexes = new Set();
      candidateIndexes.forEach((index) => {
        for (let offset = -3; offset <= 3; offset += 1) {
          const contextIndex = index + offset;
          if (contextIndex >= 0 && contextIndex < allSegments.length) {
            contextIndexes.add(contextIndex);
          }
        }
      });
      return [...contextIndexes]
        .sort((left, right) => left - right)
        .map((index) => ({ segment: allSegments[index], index }));
    }

    function transcriptParagraphs(items) {
      const paragraphs = [];
      let current = null;
      items.forEach((item) => {
        if (!current || shouldStartTranscriptParagraph(current, item)) {
          if (current) paragraphs.push(enrichTranscriptParagraph(current));
          current = { items: [item] };
          return;
        }
        current.items.push(item);
      });
      if (current) paragraphs.push(enrichTranscriptParagraph(current));
      return paragraphs;
    }

    function enrichTranscriptParagraph(paragraph) {
      const clipIds = [];
      paragraph.items.forEach(({ segment }) => {
        uniqueClipIds(segment).forEach((id) => {
          if (!clipIds.includes(id)) clipIds.push(id);
        });
      });
      return { ...paragraph, clipIds };
    }

    function shouldStartTranscriptParagraph(paragraph, item) {
      const previous = paragraph.items[paragraph.items.length - 1];
      if (!previous) return false;
      if (item.index !== previous.index + 1) return true;

      const textLength = transcriptParagraphTextLength(paragraph);
      const previousClipIds = uniqueClipIds(previous.segment);
      const currentClipIds = uniqueClipIds(item.segment);
      const previousHasClip = previousClipIds.length > 0;
      const currentHasClip = currentClipIds.length > 0;
      const gapSeconds = parseTimestamp(item.segment.start) - parseTimestamp(previous.segment.end);

      if (gapSeconds >= 1.6) return true;
      if (previousHasClip && currentHasClip && !hasSharedItem(previousClipIds, currentClipIds)) return true;
      if (previousHasClip !== currentHasClip && textLength >= 120) return true;
      if (paragraph.items.length >= 7) return true;
      if (textLength >= 280) return true;
      if (textLength >= 90 && isSemanticParagraphStart(item.segment.text) && endsParagraph(previous.segment.text)) return true;
      if (textLength >= 150 && isSemanticParagraphStart(item.segment.text)) return true;
      return false;
    }

    function transcriptParagraphTextLength(paragraph) {
      return paragraph.items.reduce((sum, { segment }) => sum + String(segment.text || "").trim().length, 0);
    }

    function uniqueClipIds(segment) {
      return [...new Set(segment.clip_ids || [])].filter(Boolean);
    }

    function hasSharedItem(left, right) {
      const rightSet = new Set(right);
      return left.some((item) => rightSet.has(item));
    }

    function endsParagraph(text) {
      return /[。！？!?；;]$/.test(String(text || "").trim());
    }

    function isSemanticParagraphStart(text) {
      return /^(好|那|然后|所以|但是|不过|另外|接下来|其次|第二|第三|最后|总结|比如|举个例子|我觉得|我认为|其实|这里|这个问题|痛点|关键|核心|下一步)/.test(String(text || "").trim());
    }

    function transcriptCountLabel(visibleCount, paragraphCount) {
      const total = state.transcriptSegments.length;
      const labels = {
        candidates: "候选字幕",
        context: "候选上下文",
        full: "完整逐字稿"
      };
      if (state.transcriptLayout === "paragraph") {
        return `${labels[state.transcriptMode] || "逐字稿"}：${paragraphCount} 段（${visibleCount} / ${total} 行）`;
      }
      return `${labels[state.transcriptMode] || "逐字稿"}：${visibleCount} / ${total} 行`;
    }

    function renderResults(clips) {
      resultList.innerHTML = clips.map((clip) => `
        <article class="result-row">
          <div class="result-top">
            <div class="clip-id">${escapeHtml(clip.id)}</div>
            <span class="pill">${escapeHtml(clip.duration_seconds)}s</span>
            <button type="button" data-action="copy">复制文案</button>
            <a class="pill" href="${escapeAttr(clip.url)}" target="_blank" rel="noreferrer">打开视频</a>
          </div>
          <video controls preload="metadata" src="${escapeAttr(clip.url)}"></video>
          <label>标题
            <input class="result-title" value="${escapeAttr(clip.title)}" />
          </label>
          <label>简介
            <textarea class="result-description">${escapeHtml(clip.description)}</textarea>
          </label>
          <div class="path">${escapeHtml(clip.path)}</div>
        </article>
      `).join("");
    }

    function renderTranslationPack(data) {
      const tasks = data.tasks || [];
      translationList.innerHTML = `
        <article class="result-row">
          <div class="result-top">
            <div class="clip-id">字幕翻译</div>
            <span class="pill">${escapeHtml(String(tasks.length))} 个语言</span>
            <a class="pill" href="https://pet.run.ingarena.net/srt-translation" target="_blank" rel="noreferrer">打开 PET</a>
          </div>
          <div class="path">${escapeHtml(data.pack_dir || "")}</div>
          ${tasks.map((task) => `
            <div class="clip-reason">
              <strong>${escapeHtml(task.label)}</strong>
              <div class="path">${escapeHtml(task.folder)}</div>
              <ul class="recap-list">
                ${(task.source_files || []).map((path) => `<li>${escapeHtml(path)}</li>`).join("")}
              </ul>
            </div>
          `).join("")}
        </article>
      `;
    }

    function renderOptimizedSubtitles(data) {
      const files = data.files || [];
      translationList.innerHTML = `
        <article class="result-row">
          <div class="result-top">
            <div class="clip-id">字幕优化</div>
            <span class="pill">${escapeHtml(String(files.length))} 个文件</span>
          </div>
          <div class="path">${escapeHtml(data.optimized_dir || "")}</div>
          <ul class="recap-list">
            ${files.map((file) => `<li><strong>${escapeHtml(file.label)}</strong>：${escapeHtml(file.output_path)}</li>`).join("")}
          </ul>
        </article>
      `;
    }

    function renderAssetPanel() {
      if (!state.plan) {
        assetPanel.classList.add("hidden");
        assetPanel.innerHTML = "";
        return;
      }
      const selected = selectedClips();
      const totalSeconds = selected.reduce((sum, clip) => sum + Number(clip.duration_seconds || 0), 0);
      const finishedById = new Map((state.finishedClips || []).map((clip) => [clip.id, clip]));
      const translationTasks = state.translationPack?.tasks || [];
      const optimizedFiles = state.optimizedSubtitles?.files || [];
      assetPanel.classList.remove("hidden");
      assetPanel.innerHTML = `
        <h2>导出确认</h2>
        <p class="recap-summary">最后确认资产是否齐全：选中片段、标题简介、成片视频和多语言字幕都会汇总到这里。</p>
        <div class="recap-pills">
          <span class="pill">${escapeHtml(String(selected.length))} 个片段</span>
          <span class="pill">${escapeHtml(formatDuration(totalSeconds))}</span>
          <span class="pill">${escapeHtml(String(state.finishedClips.length))} 个成片</span>
          <span class="pill">${escapeHtml(String(translationTasks.length))} 个语言</span>
          <span class="pill">${escapeHtml(String(optimizedFiles.length))} 个优化字幕</span>
        </div>
        <div class="actions">
          <button type="button" data-action="export-assets">生成资产清单</button>
        </div>
        ${state.assetManifest ? `
          <div class="clip-reason">
            <strong>资产清单已生成</strong>
            <div class="path">${escapeHtml(state.assetManifest.markdown_path || "")}</div>
            <div class="path">${escapeHtml(state.assetManifest.manifest_path || "")}</div>
          </div>
        ` : ""}
        <h3>选中片段</h3>
        <div class="recap-recommendations">
          ${selected.map((clip) => {
            const output = finishedById.get(clip.id);
            return `
              <div class="recap-item">
                <div class="recap-item-top">
                  <span class="pill">${output ? "已导出" : "待剪辑"}</span>
                  <span class="path">${escapeHtml(clip.start || "")} → ${escapeHtml(clip.end || "")}</span>
                </div>
                <div class="recap-title">${escapeHtml(clip.id)} ${escapeHtml(clip.title || "未命名片段")}</div>
                <div>${escapeHtml(clip.description || clip.summary || "暂无简介")}</div>
                ${output?.path ? `<div class="path">${escapeHtml(output.path)}</div>` : ""}
              </div>
            `;
          }).join("")}
        </div>
        ${translationTasks.length ? `
          <h3>字幕翻译包</h3>
          <ul class="recap-list">
            ${translationTasks.map((task) => `<li><strong>${escapeHtml(task.label)}</strong>：${escapeHtml(task.folder)}</li>`).join("")}
          </ul>
        ` : ""}
        ${optimizedFiles.length ? `
          <h3>优化字幕</h3>
          <ul class="recap-list">
            ${optimizedFiles.map((file) => `<li><strong>${escapeHtml(file.label)}</strong>：${escapeHtml(file.output_path)}</li>`).join("")}
          </ul>
        ` : ""}
      `;
    }

    async function exportAssetManifest() {
      if (!state.plan) return;
      syncPlanFromDom();
      setStatus("正在生成资产清单...");
      try {
        const response = await fetch("/api/asset-manifest", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            job_id: state.jobId,
            video_path: currentVideoPath(),
            subtitles_path: currentSubtitlePath(),
            plan: state.plan,
            clips: state.finishedClips,
            translation_pack: state.translationPack,
            optimized_subtitles: state.optimizedSubtitles
          })
        });
        const data = await parseResponse(response);
        state.jobId = data.job_id || state.jobId;
        state.assetManifest = data;
        renderAssetPanel();
        setStatus("资产清单已生成");
      } catch (error) {
        setStatus(error.message, true);
      }
    }

    function updateClipField(target) {
      const clip = state.plan?.clips?.[Number(target.dataset.index)];
      if (!clip) return;
      if (target.type === "checkbox") {
        clip[target.dataset.field] = target.checked;
      } else {
        clip[target.dataset.field] = target.value;
      }
    }

    function syncPlanFromDom() {
      document.querySelectorAll("[data-field]").forEach(updateClipField);
      renderTranscript();
      renderSelectionAdvice();
    }

    function selectedClips() {
      return [...(state.plan?.clips || [])]
        .filter((clip) => clip.enabled !== false)
        .sort((left, right) => parseTimestamp(left.start) - parseTimestamp(right.start));
    }

    function selectedTranslationLanguages() {
      return Array.from(translationLanguages.querySelectorAll("input[type='checkbox']:checked"))
        .map((input) => input.value);
    }

    function defaultExpandedClipIds(plan) {
      return new Set((plan?.clips || [])
        .filter((clip) => clip.enabled !== false)
        .map((clip) => clip.id));
    }

    function syncExpandedStateForEnabled(target) {
      const clip = state.plan?.clips?.[Number(target.dataset.index)];
      if (!clip) return;
      if (target.checked) {
        state.expandedClipIds.add(clip.id);
      } else {
        state.expandedClipIds.delete(clip.id);
      }
    }

    function toggleClipDetails(index) {
      const clip = state.plan?.clips?.[index];
      if (!clip) return;
      if (state.expandedClipIds.has(clip.id)) {
        state.expandedClipIds.delete(clip.id);
      } else {
        state.expandedClipIds.add(clip.id);
      }
      renderClips();
    }

    function clipRecommendationLabel(clip) {
      const recommended = (state.recap?.recommended_clips || []).find((item) => item.id === clip.id);
      if (recommended?.priority) return recommended.priority;
      const cautious = (state.recap?.cautious_clips || []).find((item) => item.id === clip.id);
      if (cautious) return "谨慎";
      return clip.enabled !== false ? "已选" : "备选";
    }

    function compactClipSummary(clip) {
      return trimText(clip.summary || clip.reason || clip.transcript || "建议预览确认内容完整性。", 96);
    }

    function trimText(value, maxLength) {
      const text = String(value || "").replace(/\s+/g, " ").trim();
      if (text.length <= maxLength) return text;
      return `${text.slice(0, maxLength - 1)}…`;
    }

    function toggleClipEnabled(clipId) {
      const clip = (state.plan?.clips || []).find((item) => item.id === clipId);
      if (!clip) return;
      const nextEnabled = clip.enabled === false;
      clip.enabled = nextEnabled;
      if (nextEnabled) {
        state.expandedClipIds.add(clip.id);
      } else {
        state.expandedClipIds.delete(clip.id);
      }
      renderClips();
      renderTranscript();
      renderSelectionAdvice();
      renderAssetPanel();
      updateControls();
    }

    function formatDuration(totalSeconds) {
      const seconds = Math.max(0, Math.round(Number(totalSeconds) || 0));
      const minutes = Math.floor(seconds / 60);
      const rest = seconds % 60;
      if (minutes <= 0) return `${rest}s`;
      return `${minutes}m ${String(rest).padStart(2, "0")}s`;
    }

    function currentVideoPath() {
      return (state.videoPath || videoPathInput.value || "").trim();
    }

    function currentSubtitlePath() {
      return (state.subtitlesPath || subtitlePathInput.value || "").trim();
    }

    function applyModeControls(resetDurations) {
      const isShareMode = clipModeSelect.value === "share";
      if (resetDurations) {
        minDurationInput.value = isShareMode ? "60" : "20";
        maxDurationInput.value = isShareMode ? "180" : "90";
      }
      document.querySelectorAll(".share-only").forEach((element) => {
        element.classList.toggle("hidden", !isShareMode);
        setContainedDisabled(element, !isShareMode);
      });
      document.querySelectorAll(".keyword-only").forEach((element) => {
        element.classList.toggle("hidden", isShareMode);
        setContainedDisabled(element, isShareMode);
      });
    }

    function setContainedDisabled(container, disabled) {
      container.querySelectorAll("input, textarea, select, button").forEach((element) => {
        element.disabled = disabled;
      });
    }

    async function restoreLatestJob() {
      if (currentVideoPath()) return;
      try {
        const response = await fetch("/api/latest-job");
        const data = await parseResponse(response);
        if (!data.job?.video_path) {
          updateControls();
          return;
        }
        state.jobId = data.job.job_id || "";
        state.videoPath = data.job.video_path;
        state.subtitlesPath = data.job.subtitles_path || "";
        state.videoUrl = data.job.video_url || "";
        videoPathInput.value = state.videoPath;
        subtitlePathInput.value = state.subtitlesPath;
        if (state.videoUrl) {
          sourceVideo.src = state.videoUrl;
        }
        updateControls();
        setStatus("已恢复最近保存的视频");
      } catch (error) {
        updateControls();
      }
    }

    function setStatusChip(element, ready, readyText, pendingText) {
      element.textContent = ready ? readyText : pendingText;
      element.classList.toggle("ready", ready);
    }

    function updateControls() {
      const hasVideo = Boolean(currentVideoPath() || videoFileInput.files?.length);
      const hasSubtitle = Boolean(currentSubtitlePath() || subtitleFileInput.files?.length);
      const hasPlan = Boolean(state.plan && state.plan.clips.length);
      subtitlePanel.classList.toggle("disabled", !hasVideo);
      subtitlePanel.querySelectorAll("input, button").forEach((element) => {
        element.disabled = !hasVideo;
      });
      setStatusChip(videoReadyText, hasVideo, "视频已就绪", "等待视频");
      setStatusChip(subtitleReadyText, hasSubtitle, "字幕已就绪", "等待字幕");
      copyVideoPathButton.disabled = !currentVideoPath();
      generateButton.disabled = !(hasVideo && hasSubtitle);
      exportSection.classList.toggle("hidden", !hasPlan);
      translationSection.classList.toggle("hidden", !hasPlan);
      cutButton.disabled = !hasPlan;
      translationPackButton.disabled = !(hasPlan && hasSubtitle && selectedTranslationLanguages().length);
      optimizeSubtitlesButton.disabled = !translatedSubtitlePathsInput.value.trim();
      steps.video.classList.toggle("done", hasVideo);
      steps.subtitle.classList.toggle("done", hasSubtitle);
      steps.plan.classList.toggle("done", hasPlan);
      steps.cut.classList.toggle("done", Boolean(resultList.querySelector(".result-row")));
    }

    function previewClip(index) {
      const clip = state.plan?.clips?.[index];
      if (!clip) return;
      if (!state.videoUrl) {
        setStatus("源视频不在项目目录内，无法在页面预览。", true);
        return;
      }
      if (sourceVideo.src !== location.origin + state.videoUrl) {
        sourceVideo.src = state.videoUrl;
      }
      sourceVideo.currentTime = Math.max(0, parseTimestamp(clip.start) - 0.2);
      sourceVideo.play();
      setStatus(`正在预览 ${clip.id}`);
    }

    function parseTimestamp(value) {
      const match = String(value).match(/(?:(\d{1,2}):)?(\d{1,2}):(\d{1,2})[.,]?(\d{1,3})?/);
      if (!match) return 0;
      const hours = Number(match[1] || 0);
      const minutes = Number(match[2] || 0);
      const seconds = Number(match[3] || 0);
      const millis = Number((match[4] || "0").padEnd(3, "0"));
      return hours * 3600 + minutes * 60 + seconds + millis / 1000;
    }

    async function parseResponse(response) {
      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || `请求失败：${response.status}`);
      }
      return data;
    }

    function setBusy(isBusy, message = "") {
      planForm.querySelectorAll("button").forEach((button) => {
        button.disabled = isBusy;
      });
      if (!isBusy) updateControls();
      if (message) setStatus(message);
    }

    function setStatus(message, isError = false) {
      statusEl.textContent = message || "";
      statusEl.classList.toggle("error", Boolean(isError));
    }

    function escapeHtml(value) {
      return String(value)
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#039;");
    }

    function escapeAttr(value) {
      return escapeHtml(value);
    }

    updateControls();
  </script>
</body>
</html>
"""
