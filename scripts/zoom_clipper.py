#!/usr/bin/env python3
"""Local CLI for finding and cutting meeting highlight clips."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zoom_highlight_cutter.ffmpeg import cut_clip
from zoom_highlight_cutter.highlights import (
    DEFAULT_KEYWORDS,
    build_highlight_plan,
    build_share_highlight_plan,
    parse_keywords,
    write_review_markdown,
)
from zoom_highlight_cutter.recap import apply_default_clip_selection, build_plan_recap, build_transcript_segments, write_recap_markdown
from zoom_highlight_cutter.subtitles import (
    apply_offset,
    format_timestamp,
    load_subtitles,
    parse_timestamp,
    write_transcript_markdown,
)


def command_plan(args: argparse.Namespace) -> int:
    subtitle_path = Path(args.subtitles)
    cues = load_subtitles(subtitle_path)
    if args.offset:
        cues = apply_offset(cues, args.offset)

    if args.mode == "share":
        plan = build_share_highlight_plan(
            cues=cues,
            source_subtitles=str(subtitle_path),
            top_n=args.top,
            min_duration=args.min_duration if args.min_duration is not None else 60.0,
            max_duration=args.max_duration if args.max_duration is not None else 180.0,
            pause_threshold=args.pause_threshold,
        )
    else:
        keywords = parse_keywords(args.keywords) if args.keywords else DEFAULT_KEYWORDS
        plan = build_highlight_plan(
            cues=cues,
            source_subtitles=str(subtitle_path),
            keywords=keywords,
            top_n=args.top,
            min_duration=args.min_duration if args.min_duration is not None else 20.0,
            max_duration=args.max_duration if args.max_duration is not None else 90.0,
            context_before=args.before,
            context_after=args.after,
        )

    recap = build_plan_recap(cues, plan)
    apply_default_clip_selection(plan, recap)
    transcript_segments = build_transcript_segments(cues, list(plan.get("clips", [])))
    plan["recap"] = recap
    plan["transcript_segments"] = transcript_segments
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.review:
        review_path = Path(args.review)
        review_path.parent.mkdir(parents=True, exist_ok=True)
        write_review_markdown(plan, review_path)
    if args.recap:
        recap_path = Path(args.recap)
        recap_path.parent.mkdir(parents=True, exist_ok=True)
        write_recap_markdown(recap, recap_path)

    print(f"Wrote {out_path}")
    if args.review:
        print(f"Wrote {args.review}")
    if args.recap:
        print(f"Wrote {args.recap}")
    return 0


def command_cut(args: argparse.Namespace) -> int:
    video_path = Path(args.video)
    plan_path = Path(args.plan)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    clips = [clip for clip in plan.get("clips", []) if clip.get("enabled", True)]
    if not clips:
        raise SystemExit("No enabled clips found in the plan.")

    for index, clip in enumerate(clips, start=1):
        start = parse_timestamp(str(clip["start"])) + args.offset - args.handle_before
        end = parse_timestamp(str(clip["end"])) + args.offset + args.handle_after
        start = max(0.0, start)
        end = max(start + 0.5, end)

        clip_id = clip.get("id") or f"clip_{index:03d}"
        output_path = out_dir / f"{clip_id}.mp4"
        print(f"Cutting {clip_id}: {format_timestamp(start)} -> {format_timestamp(end)}")
        cut_clip(
            video_path=video_path,
            output_path=output_path,
            start_seconds=start,
            end_seconds=end,
            stream_copy=args.copy,
            burn_subtitles=Path(args.burn_subtitles) if args.burn_subtitles else None,
        )

    print(f"Wrote {len(clips)} clip(s) to {out_dir}")
    return 0


def command_transcript(args: argparse.Namespace) -> int:
    cues = load_subtitles(Path(args.subtitles))
    if args.offset:
        cues = apply_offset(cues, args.offset)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_transcript_markdown(cues, out_path)
    print(f"Wrote {out_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zoom_clipper.py",
        description="Generate highlight clip plans from SRT/VTT subtitles and cut videos with ffmpeg.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan", help="Generate a highlight candidate plan.")
    plan.add_argument("--subtitles", required=True, help="Path to .srt or .vtt subtitles.")
    plan.add_argument("--out", default="output/clip_plan.json", help="Output JSON plan path.")
    plan.add_argument("--review", default="output/review.md", help="Optional markdown review path.")
    plan.add_argument("--recap", default="output/recap.md", help="Optional recap and editing advice path.")
    plan.add_argument("--mode", choices=["keyword", "share"], default="share", help="Candidate selection mode.")
    plan.add_argument("--keywords", help="Comma-separated highlight keywords.")
    plan.add_argument("--top", type=int, default=8, help="Number of clips to propose.")
    plan.add_argument("--min-duration", type=float, help="Minimum clip duration in seconds.")
    plan.add_argument("--max-duration", type=float, help="Maximum clip duration in seconds.")
    plan.add_argument("--before", type=float, default=2.0, help="Seconds to include before the anchor cue.")
    plan.add_argument("--after", type=float, default=2.0, help="Seconds to include after the anchor cue.")
    plan.add_argument("--pause-threshold", type=float, default=1.5, help="Pause seconds used as topic boundaries in share mode.")
    plan.add_argument("--offset", type=float, default=0.0, help="Subtitle time offset in seconds.")
    plan.set_defaults(func=command_plan)

    cut = subparsers.add_parser("cut", help="Cut clips described by a JSON plan.")
    cut.add_argument("--video", required=True, help="Path to source video.")
    cut.add_argument("--plan", default="output/clip_plan.json", help="Path to clip plan JSON.")
    cut.add_argument("--out-dir", default="output/clips", help="Directory for generated clips.")
    cut.add_argument("--handle-before", type=float, default=0.0, help="Extra seconds before each clip.")
    cut.add_argument("--handle-after", type=float, default=0.0, help="Extra seconds after each clip.")
    cut.add_argument("--offset", type=float, default=0.0, help="Video time offset in seconds.")
    cut.add_argument("--copy", action="store_true", help="Use stream copy for faster, less accurate cuts.")
    cut.add_argument("--burn-subtitles", help="Optional subtitle file to burn into the clip.")
    cut.set_defaults(func=command_cut)

    transcript = subparsers.add_parser("transcript", help="Export timestamped subtitles as markdown.")
    transcript.add_argument("--subtitles", required=True, help="Path to .srt or .vtt subtitles.")
    transcript.add_argument("--out", default="output/transcript.md", help="Output markdown transcript path.")
    transcript.add_argument("--offset", type=float, default=0.0, help="Subtitle time offset in seconds.")
    transcript.set_defaults(func=command_transcript)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
