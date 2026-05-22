from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zoom_highlight_cutter.subtitles import Cue
from zoom_highlight_cutter.translation import (
    build_translation_pack,
    optimize_subtitle_text,
    slice_clip_cues,
    wrap_subtitle_text,
)


class TranslationWorkflowTests(unittest.TestCase):
    def test_slice_clip_cues_shifts_to_clip_timeline(self) -> None:
        cues = [
            Cue(8.0, 12.0, "片段前后重叠。"),
            Cue(12.0, 15.0, "片段内部。"),
            Cue(20.0, 25.0, "片段之后。"),
        ]
        clip = {"start": "00:00:10.000", "end": "00:00:18.000"}

        sliced = slice_clip_cues(cues, clip)

        self.assertEqual(len(sliced), 2)
        self.assertEqual(sliced[0].start, 0.0)
        self.assertEqual(sliced[0].end, 2.0)
        self.assertEqual(sliced[1].start, 2.0)

    def test_build_translation_pack_for_multiple_languages(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "source.srt"
            source.write_text("source", encoding="utf-8")
            pack = build_translation_pack(
                cues=[Cue(10.0, 12.0, "你好。"), Cue(12.0, 14.0, "第二句。")],
                clips=[
                    {
                        "id": "clip_001",
                        "enabled": True,
                        "title": "测试片段",
                        "start": "00:00:10.000",
                        "end": "00:00:14.000",
                    }
                ],
                languages=["en", "ja"],
                output_dir=root,
                source_subtitles=source,
            )

            self.assertEqual([task["language"] for task in pack["tasks"]], ["en", "ja"])
            self.assertTrue(Path(pack["manifest_path"]).exists())
            self.assertTrue(Path(pack["tasks"][0]["source_files"][0]).exists())

    def test_optimizes_subtitle_spacing_and_wrap(self) -> None:
        self.assertEqual(optimize_subtitle_text("你好 ，  世界 ！", "zh-cn"), "你好，世界！")
        wrapped = wrap_subtitle_text("This is a sentence that should wrap nicely", 18)
        self.assertGreater(len(wrapped), 1)


if __name__ == "__main__":
    unittest.main()
