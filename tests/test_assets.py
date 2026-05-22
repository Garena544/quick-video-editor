from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zoom_highlight_cutter.assets import build_asset_manifest, write_asset_manifest


class AssetManifestTests(unittest.TestCase):
    def test_builds_manifest_from_selected_clips_and_outputs(self) -> None:
        manifest = build_asset_manifest(
            video_path="/tmp/source.mp4",
            subtitles_path="/tmp/source.srt",
            plan={
                "clips": [
                    {
                        "id": "clip_001",
                        "enabled": True,
                        "title": "直播数据抓取踩坑",
                        "summary": "说明直播数据限制。",
                        "start": "00:00:01.000",
                        "end": "00:00:30.000",
                        "duration_seconds": 29,
                    },
                    {"id": "clip_002", "enabled": False, "title": "未选"},
                ]
            },
            clip_outputs=[{"id": "clip_001", "path": "/tmp/clip_001.mp4"}],
            translation_pack={
                "pack_dir": "/tmp/translations",
                "tasks": [{"language": "en", "label": "English", "folder": "/tmp/en", "source_files": ["/tmp/a.srt"]}],
            },
            optimized_subtitles={"files": [{"language": "en", "label": "English", "output_path": "/tmp/a.optimized.srt"}]},
        )

        self.assertEqual(manifest["summary"]["selected_clip_count"], 1)
        self.assertEqual(manifest["summary"]["clip_output_count"], 1)
        self.assertEqual(manifest["clips"][0]["video_path"], "/tmp/clip_001.mp4")
        self.assertEqual(manifest["translation_pack"]["tasks"][0]["language"], "en")

    def test_writes_json_and_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            manifest = build_asset_manifest(
                video_path="/tmp/source.mp4",
                subtitles_path="/tmp/source.srt",
                plan={"clips": [{"id": "clip_001", "enabled": True, "title": "片段"}]},
            )
            json_path = root / "asset_manifest.json"
            markdown_path = root / "asset_manifest.md"

            write_asset_manifest(manifest, json_path, markdown_path)

            self.assertTrue(json_path.exists())
            self.assertIn("自动剪辑资产清单", markdown_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
