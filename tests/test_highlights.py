from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zoom_highlight_cutter.highlights import build_highlight_plan, build_share_highlight_plan
from zoom_highlight_cutter.subtitles import Cue


class HighlightPlanningTests(unittest.TestCase):
    def test_builds_reviewable_plan(self) -> None:
        cues = [
            Cue(1.0, 5.0, "普通开场。"),
            Cue(6.0, 10.0, "我觉得核心问题是客户上线风险。"),
            Cue(11.0, 15.0, "下一步我们整理案例。"),
        ]

        plan = build_highlight_plan(
            cues=cues,
            source_subtitles="sample.srt",
            keywords=["核心", "风险", "下一步"],
            top_n=2,
            min_duration=8,
            max_duration=30,
            context_before=1,
            context_after=1,
        )

        self.assertEqual(plan["version"], 1)
        self.assertGreaterEqual(len(plan["clips"]), 1)
        self.assertTrue(plan["clips"][0]["enabled"])
        self.assertIn("start", plan["clips"][0])
        self.assertIn("end", plan["clips"][0])

    def test_builds_share_plan_from_complete_segments(self) -> None:
        cues = [
            Cue(0.0, 8.0, "我先讲一个业务场景，我们要监控 KOL 的发文表现。"),
            Cue(8.0, 20.0, "一开始的问题是很多数据都要人工追踪，时效性很差。"),
            Cue(20.0, 34.0, "后来我把告警机制做成 Agent，每天自动抓异常。"),
            Cue(35.8, 48.0, "所以这个 learning 是，先把判断标准写清楚，再让 Agent 执行。"),
            Cue(50.0, 64.0, "谢谢大家，可以看大家有没有什么问题。"),
        ]

        plan = build_share_highlight_plan(
            cues=cues,
            source_subtitles="sample.srt",
            top_n=1,
            min_duration=30,
            max_duration=70,
            pause_threshold=1.5,
        )

        self.assertEqual(plan["mode"], "share")
        self.assertEqual(len(plan["clips"]), 1)
        self.assertIn(plan["clips"][0]["type"], {"案例分享", "踩坑复盘", "方法论", "观点分享"})
        self.assertGreaterEqual(plan["clips"][0]["duration_seconds"], 30)
        self.assertIn("summary", plan["clips"][0])

    def test_share_plan_prefers_answer_boundary_after_qna_handoff(self) -> None:
        cues = [
            Cue(0.0, 4.0, "看看在场和线上的同学们有没有什么问题想交流？"),
            Cue(4.5, 7.0, "我想问个问题，你怎么做 Agent 的制度？"),
            Cue(8.0, 10.0, "我可以分享，"),
            Cue(10.0, 18.0, "因为我的场景是多个 Agent 协作，最容易出现上下文混乱。"),
            Cue(18.0, 30.0, "后来我的方法是把制度、记忆和 skill 分层管理。"),
            Cue(30.0, 42.0, "所以结论是，通用原则放记忆，具体案例放经验文档。"),
        ]

        plan = build_share_highlight_plan(
            cues=cues,
            source_subtitles="sample.srt",
            top_n=1,
            min_duration=25,
            max_duration=45,
            pause_threshold=1.5,
        )

        self.assertEqual(len(plan["clips"]), 1)
        self.assertTrue(plan["clips"][0]["transcript"].startswith("我可以分享"))

    def test_share_plan_does_not_cross_generic_qna_handoff(self) -> None:
        cues = [
            Cue(0.0, 15.0, "我先讲一个业务场景，多个 Agent 协作会让上下文越来越乱。"),
            Cue(15.0, 32.0, "主要问题是记忆冲突之后，执行会变慢，也会出现错误。"),
            Cue(32.0, 50.0, "后来我的方法是把规则、记忆和 skill 拆成不同层级管理。"),
            Cue(50.0, 62.0, "所以结论是，通用原则进记忆，具体案例进入经验文档。"),
            Cue(64.0, 68.0, "看看在场和线上的同学们有没有什么问题想交流？"),
            Cue(69.0, 72.0, "我可以分享，"),
            Cue(72.0, 88.0, "我的补充是，开新 session 之前先把 PRD 和 Memory 更新好。"),
            Cue(88.0, 106.0, "这样下一个 Agent 可以从干净的上下文继续接手。"),
        ]

        plan = build_share_highlight_plan(
            cues=cues,
            source_subtitles="sample.srt",
            top_n=2,
            min_duration=25,
            max_duration=90,
            pause_threshold=1.5,
        )

        self.assertTrue(plan["clips"])
        self.assertTrue(all("看看在场" not in clip["transcript"] for clip in plan["clips"]))

    def test_share_plan_uses_concise_topic_title(self) -> None:
        cues = [
            Cue(0.0, 18.0, "然后这个的话，我今天主要讲的是 Agent 的三权分立工作流。"),
            Cue(18.0, 40.0, "一个 Agent 做策划，一个 Agent 做执行，第三个 Agent 做独立审计。"),
            Cue(40.0, 70.0, "所以这个方法可以减少上下文混乱，也能让测试和开发互相制衡。"),
        ]

        plan = build_share_highlight_plan(
            cues=cues,
            source_subtitles="sample.srt",
            top_n=1,
            min_duration=60,
            max_duration=90,
            pause_threshold=1.5,
        )

        self.assertEqual(plan["clips"][0]["title"], "三权分立式 Agent 工作流")
        self.assertLessEqual(len(plan["clips"][0]["title"]), 22)


if __name__ == "__main__":
    unittest.main()
