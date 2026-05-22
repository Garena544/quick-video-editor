from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zoom_highlight_cutter.highlights import build_share_highlight_plan
from zoom_highlight_cutter.recap import build_plan_recap, build_transcript_segments
from zoom_highlight_cutter.subtitles import Cue


class RecapTests(unittest.TestCase):
    def test_builds_recap_with_recommendations(self) -> None:
        cues = [
            Cue(0.0, 20.0, "我先讲一个 KOL 监控的业务场景。"),
            Cue(20.0, 45.0, "一开始的问题是人工追踪很慢，告警也不及时。"),
            Cue(45.0, 75.0, "后来我用 Agent 做了自动监控和告警机制。"),
            Cue(75.0, 105.0, "所以这个 learning 是，先把判断标准写清楚，再让 Agent 执行。"),
        ]
        plan = build_share_highlight_plan(
            cues=cues,
            source_subtitles="sample.srt",
            top_n=1,
            min_duration=60,
            max_duration=120,
            pause_threshold=1.5,
        )

        recap = build_plan_recap(cues, plan)

        self.assertIn("overview", recap)
        self.assertGreaterEqual(len(recap["recommended_clips"]), 1)
        self.assertIn("editing_advice", recap)
        self.assertGreaterEqual(recap["stats"]["candidate_count"], 1)

    def test_transcript_segments_mark_clip_ids(self) -> None:
        cues = [
            Cue(0.0, 10.0, "开场。"),
            Cue(10.0, 20.0, "这是候选片段内容。"),
            Cue(20.0, 30.0, "继续展开。"),
        ]
        clips = [
            {
                "id": "clip_001",
                "start": "00:00:09.000",
                "end": "00:00:21.000",
            }
        ]

        segments = build_transcript_segments(cues, clips)

        self.assertEqual(segments[0]["clip_ids"], ["clip_001"])
        self.assertEqual(segments[1]["clip_ids"], ["clip_001"])
        self.assertEqual(segments[2]["clip_ids"], ["clip_001"])

    def test_recap_flags_similar_clips(self) -> None:
        cues = [
            Cue(0.0, 60.0, "Agent 记忆和上下文管理是这次分享的重点。"),
            Cue(60.0, 120.0, "我们讨论 skill 分层、经验沉淀和清理上下文。"),
        ]
        plan = {
            "clips": [
                {
                    "id": "clip_001",
                    "title": "Agent 记忆与 Skill 分层",
                    "summary": "讨论 Agent 在记忆、上下文和 skill 管理上的问题，并给出分层沉淀和清理的做法。",
                    "type": "方法论",
                    "start": "00:01:00.000",
                    "end": "00:03:00.000",
                    "duration_seconds": 120,
                    "score": 50,
                    "transcript": "Agent 记忆 上下文 skill 分层 经验沉淀",
                },
                {
                    "id": "clip_002",
                    "title": "Agent 上下文记忆管理",
                    "summary": "讨论 Agent 在记忆、上下文和 skill 管理上的问题，并给出分层沉淀和清理的做法。",
                    "type": "方法论",
                    "start": "00:05:00.000",
                    "end": "00:07:00.000",
                    "duration_seconds": 120,
                    "score": 48,
                    "transcript": "Agent 记忆 上下文 skill 清理 经验沉淀",
                },
            ]
        }

        recap = build_plan_recap(cues, plan)

        self.assertGreaterEqual(len(recap["similar_clips"]), 1)
        self.assertEqual(recap["similar_clips"][0]["ids"], ["clip_001", "clip_002"])
        self.assertIn("clip_001", recap["similar_clips"][0]["suggestion"])


if __name__ == "__main__":
    unittest.main()
