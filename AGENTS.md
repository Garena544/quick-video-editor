# AGENTS.md

## Project Goal

Build a local, privacy-friendly workflow that turns a meeting video plus timestamped subtitles into reviewable highlight clip plans and ffmpeg-cut video clips.

## Structure

- `scripts/zoom_clipper.py`: CLI entrypoint.
- `src/zoom_highlight_cutter/`: reusable Python modules.
- `docs/workflow.md`: product workflow and operating notes.
- `examples/`: safe sample inputs and plan examples.
- `input/`: local user media files, ignored by git.
- `output/`: generated plans, transcripts, and clips, ignored by git.
- `tests/`: unit tests for parsing and planning behavior.

## Local Commands

```bash
python3 -m unittest discover -s tests
python3 scripts/zoom_clipper.py plan --subtitles examples/sample.srt --out output/sample_clip_plan.json --review output/sample_review.md
python3 scripts/zoom_clipper.py transcript --subtitles examples/sample.srt --out output/sample_transcript.md
```

`ffmpeg` is required only for the `cut` command.

## Editing Notes

- Keep the first version dependency-free unless a new dependency removes meaningful complexity.
- Do not commit files under `input/` or `output/`; they may contain private meeting data.
- Keep generated clip plans human-reviewable before cutting.
- Prefer adding small tests around timestamp parsing, subtitle formats, and plan generation when changing behavior.
