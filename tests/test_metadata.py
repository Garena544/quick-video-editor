from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zoom_highlight_cutter.metadata import generate_clip_metadata, rewrite_plan_metadata


class MetadataTests(unittest.TestCase):
    def test_generates_short_title_and_description(self) -> None:
        metadata = generate_clip_metadata(
            {
                "title": "客户真正关心的是上线风险",
                "transcript": "普通开场。 我觉得核心问题不是功能数量，而是客户上线之前对风险的担心。 下一步我们整理三个案例。",
            },
            index=1,
        )

        self.assertLessEqual(len(metadata["title"]), 34)
        self.assertLessEqual(len(metadata["description"]), 140)
        self.assertIn("风险", metadata["title"])
        self.assertIn("核心问题", metadata["description"])

    def test_generate_metadata_prefers_rewritten_description(self) -> None:
        metadata = generate_clip_metadata(
            {
                "title": "直播数据抓取踩坑",
                "summary": "旧摘要。",
                "description": "用直播数据抓取案例说明平台指标限制。",
                "transcript": "普通开场。",
            },
            index=1,
        )

        self.assertEqual(metadata["description"], "用直播数据抓取案例说明平台指标限制")

    def test_rewrites_enabled_clip_metadata(self) -> None:
        plan = {
            "clips": [
                {
                    "id": "clip_001",
                    "enabled": True,
                    "title": "然后我们讲一下这个",
                    "summary": "",
                    "transcript": "直播数据抓取有很多限制，PCV 和 CCV 需要让 Agent 校验。",
                },
                {
                    "id": "clip_002",
                    "enabled": False,
                    "title": "不要改我",
                    "summary": "保持原样。",
                    "transcript": "Agent 上下文管理。",
                },
            ]
        }

        rewritten = rewrite_plan_metadata(plan)

        self.assertEqual(rewritten["clips"][0]["title"], "直播数据抓取踩坑")
        self.assertIn("PCV/CCV", rewritten["clips"][0]["description"])
        self.assertEqual(rewritten["clips"][1]["title"], "不要改我")

    def test_rewrite_distinguishes_similar_agent_titles(self) -> None:
        plan = {
            "clips": [
                {
                    "id": "clip_001",
                    "enabled": True,
                    "title": "Agent 记忆与 Skill 分层",
                    "summary": "讨论 Agent 在记忆、上下文和 skill 管理上的问题。",
                    "description": "旧简介。",
                    "transcript": "Agent 记忆 上下文 skill 分层 经验沉淀",
                },
                {
                    "id": "clip_002",
                    "enabled": True,
                    "title": "Agent 上下文记忆管理",
                    "summary": "讨论 Agent 在记忆、上下文和 skill 管理上的问题。",
                    "description": "旧简介。",
                    "transcript": "Agent 记忆 上下文 清理 管理",
                },
            ]
        }

        rewritten = rewrite_plan_metadata(plan)

        titles = [clip["title"] for clip in rewritten["clips"]]
        self.assertEqual(titles, ["Agent 记忆分层", "Agent 上下文管理"])
        self.assertNotIn("旧简介", rewritten["clips"][0]["description"])
        self.assertIn("Skill 分层", rewritten["clips"][0]["description"])
        self.assertIn("上下文管理", rewritten["clips"][1]["description"])


if __name__ == "__main__":
    unittest.main()
