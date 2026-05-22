from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zoom_highlight_cutter.subtitles import format_timestamp, parse_subtitles, parse_timestamp


class SubtitleParsingTests(unittest.TestCase):
    def test_parse_srt_cues(self) -> None:
        cues = parse_subtitles(
            """
1
00:00:01,000 --> 00:00:03,500
第一句。

2
00:00:04,000 --> 00:00:06,000
第二句。
""".strip()
        )

        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0].start, 1.0)
        self.assertEqual(cues[0].end, 3.5)
        self.assertEqual(cues[0].text, "第一句。")

    def test_parse_vtt_cues(self) -> None:
        cues = parse_subtitles(
            """
WEBVTT

00:01.000 --> 00:02.250
hello <b>world</b>
""".strip()
        )

        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "hello world")
        self.assertEqual(cues[0].end, 2.25)

    def test_timestamp_roundtrip(self) -> None:
        self.assertEqual(parse_timestamp("01:02:03,456"), 3723.456)
        self.assertEqual(format_timestamp(3723.456), "01:02:03.456")


if __name__ == "__main__":
    unittest.main()
