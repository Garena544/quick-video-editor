"""Metadata generation for finished highlight clips."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any


TITLE_MAX_CHARS = 34
DESCRIPTION_MAX_CHARS = 140
PUBLISH_TITLE_MAX_CHARS = 18
PUBLISH_SUMMARY_MAX_CHARS = 72
PUBLISH_DESCRIPTION_MAX_CHARS = 120

SIGNAL_WORDS = (
    "核心",
    "关键",
    "重点",
    "本质",
    "问题",
    "痛点",
    "结论",
    "风险",
    "机会",
    "下一步",
    "客户",
    "用户",
    "数据",
    "方案",
    "because",
    "therefore",
    "problem",
    "risk",
    "insight",
    "decision",
)


def generate_clip_metadata(clip: dict[str, Any], index: int = 1) -> dict[str, str]:
    """Create a short title and description from a clip plan entry."""

    transcript = normalize_text(str(clip.get("transcript", "")))
    existing_title = normalize_text(str(clip.get("title", "")))
    existing_summary = normalize_text(str(clip.get("summary", "")))
    existing_description = normalize_text(str(clip.get("description", "")))
    title_source = existing_title or best_sentence(transcript) or f"高亮片段 {index:02d}"
    title = trim_text(title_source, TITLE_MAX_CHARS)

    description_source = existing_description or existing_summary or build_description_source(transcript, existing_title, title)
    description = trim_text(description_source, DESCRIPTION_MAX_CHARS)

    return {
        "title": title,
        "description": description,
    }


def rewrite_plan_metadata(plan: dict[str, Any]) -> dict[str, Any]:
    """Rewrite enabled clip titles and descriptions for sharing."""

    rewritten = deepcopy(plan)
    clips = list(rewritten.get("clips", []))
    selected = [clip for clip in clips if clip.get("enabled", True)]
    for index, clip in enumerate(selected, start=1):
        clip.update(rewrite_clip_metadata(clip, index))
    ensure_unique_titles(selected)
    return rewritten


def rewrite_clip_metadata(clip: dict[str, Any], index: int = 1) -> dict[str, str]:
    """Create concise, publish-ready title and summary copy for one clip."""

    title = publish_title(clip) or f"精选片段 {index:02d}"
    summary = publish_summary(clip, title)
    description = publish_description(clip, summary)
    return {
        "title": trim_text(title, PUBLISH_TITLE_MAX_CHARS),
        "summary": trim_text(summary, PUBLISH_SUMMARY_MAX_CHARS),
        "description": trim_text(description, PUBLISH_DESCRIPTION_MAX_CHARS),
    }


def publish_title(clip: dict[str, Any]) -> str:
    existing_title = clean_title(str(clip.get("title") or ""))
    existing_lower = existing_title.lower()
    text = metadata_text(clip).lower()

    if has_any(text, "直播", "pcv", "ccv", "抓取"):
        return "直播数据抓取踩坑"
    if "三权分立" in text:
        return "三权分立 Agent 工作流"
    if "多模型" in text:
        return "多模型协作开发流"
    if "kol" in text and has_any(text, "监控", "告警"):
        return "KOL 内容监控告警"
    if "上下文" in existing_title:
        return "Agent 上下文管理"
    if "skill" in existing_lower:
        return "Agent 记忆分层"
    if has_any(existing_title, "经验沉淀", "沉淀复用", "复用"):
        return "Agent 经验沉淀复用"
    if "skill" in text and "记忆" in text:
        return "Agent 记忆分层"
    if "上下文" in text and has_any(text, "清理", "管理", "context"):
        return "Agent 上下文管理"
    if has_any(text, "经验沉淀", "沉淀复用", "复用"):
        return "Agent 经验沉淀复用"
    if existing_title:
        return existing_title
    return clean_title(best_sentence(str(clip.get("transcript") or "")))


def publish_summary(clip: dict[str, Any], title: str) -> str:
    existing_title = clean_title(str(clip.get("title") or ""))
    existing_lower = existing_title.lower()
    text = metadata_text(clip).lower()
    if "直播" in text and has_any(text, "pcv", "ccv", "抓取"):
        return "说明直播数据在不同平台的抓取限制，以及如何用 Agent 校验 PCV/CCV。"
    if "三权分立" in text:
        return "介绍把 Agent 拆成策划、执行和审计角色，用角色制衡降低上下文混乱。"
    if "多模型" in text:
        return "总结多模型协作开发的分工方式，强调规划、执行、测试和清理上下文的节奏。"
    if "kol" in text and has_any(text, "监控", "告警"):
        return "用 KOL 内容监控案例说明如何及时发现异常，并把告警同步到协作流程。"
    if "上下文" in existing_title:
        return "说明 Agent 上下文管理的常见问题，以及如何清理、沉淀和复用关键信息。"
    if "skill" in existing_lower:
        return "总结 Agent 记忆、上下文和 Skill 分层沉淀的做法，帮助经验复用。"
    if "skill" in text and "记忆" in text:
        return "总结 Agent 记忆、上下文和 Skill 分层沉淀的做法，帮助经验复用。"
    if "上下文" in text:
        return "说明 Agent 上下文管理的常见问题，以及如何清理、沉淀和复用关键信息。"
    if has_any(text, "经验沉淀", "沉淀复用", "复用"):
        return "说明如何把 Agent 使用经验沉淀成可复用资产，减少重复沟通和上下文浪费。"

    existing_summary = clean_summary(str(clip.get("summary") or ""))
    if existing_summary:
        return existing_summary
    transcript = normalize_text(str(clip.get("transcript") or ""))
    source = best_sentence(transcript) or title
    return f"总结“{source}”这一段的核心观点。"


def publish_description(clip: dict[str, Any], summary: str) -> str:
    return summary


def ensure_unique_titles(clips: list[dict[str, Any]]) -> None:
    used: set[str] = set()
    for clip in clips:
        base = trim_text(str(clip.get("title") or ""), PUBLISH_TITLE_MAX_CHARS)
        title = base
        if title in used:
            modifier = title_modifier(clip)
            candidate = trim_text(f"{base}：{modifier}", PUBLISH_TITLE_MAX_CHARS)
            title = candidate if candidate not in used else trim_text(f"{base} {len(used) + 1}", PUBLISH_TITLE_MAX_CHARS)
        clip["title"] = title
        used.add(title)


def title_modifier(clip: dict[str, Any]) -> str:
    text = metadata_text(clip).lower()
    if "skill" in text:
        return "Skill 分层"
    if "上下文" in text:
        return "上下文清理"
    if has_any(text, "经验沉淀", "沉淀"):
        return "经验沉淀"
    if "三权分立" in text:
        return "角色分工"
    return "补充"


def metadata_text(clip: dict[str, Any]) -> str:
    return normalize_text(
        " ".join(
            [
                str(clip.get("title") or ""),
                str(clip.get("summary") or ""),
                str(clip.get("description") or ""),
                str(clip.get("transcript") or ""),
            ]
        )
    )


def clean_title(value: str) -> str:
    title = normalize_text(value)
    title = re.sub(r"^clip[_-]?\d+\s*", "", title, flags=re.IGNORECASE)
    title = re.sub(r"^(这个|然后|所以|关于|分享)\s*", "", title)
    return title.strip(" ，,。.!！?？:：")


def clean_summary(value: str) -> str:
    sentences = split_sentences(value)
    if not sentences:
        return normalize_text(value)
    deduped: list[str] = []
    seen: set[str] = set()
    for sentence in sentences:
        key = normalize_text(sentence)
        if key and key not in seen:
            seen.add(key)
            deduped.append(key)
    return "。".join(deduped).strip("。") + ("。" if deduped else "")


def has_any(text: str, *words: str) -> bool:
    return any(word.lower() in text for word in words)


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def split_sentences(text: str) -> list[str]:
    normalized = normalize_text(text)
    if not normalized:
        return []

    pieces = re.split(r"(?<=[。！？!?])\s*|[；;]\s*", normalized)
    return [piece.strip(" ，,。.!！?？") for piece in pieces if piece.strip(" ，,。.!！?？")]


def best_sentence(text: str) -> str:
    sentences = split_sentences(text)
    if not sentences:
        return ""

    def score(sentence: str) -> float:
        lowered = sentence.lower()
        value = 0.0
        for word in SIGNAL_WORDS:
            if word.lower() in lowered:
                value += 3.0
        length = len(sentence)
        if 10 <= length <= 42:
            value += 2.0
        elif length <= 70:
            value += 1.0
        if "我觉得" in sentence or "我们需要" in sentence:
            value += 1.0
        return value

    return max(sentences, key=score)


def build_description_source(transcript: str, existing_title: str, title: str) -> str:
    sentences = split_sentences(transcript)
    if not sentences:
        return existing_title or title

    primary = best_sentence(transcript)
    secondary = next((sentence for sentence in sentences if sentence != primary), "")
    if secondary:
        return f"{primary}。{secondary}。"
    return f"{primary}。"


def trim_text(text: str, max_chars: int) -> str:
    normalized = normalize_text(text).strip(" ，,。.!！?？")
    if len(normalized) <= max_chars:
        return normalized
    return normalized[: max_chars - 3].rstrip(" ，,。.!！?？") + "..."
