"""Heuristic highlight planning for timestamped subtitles."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .subtitles import Cue, format_timestamp


DEFAULT_KEYWORDS = [
    "重点",
    "关键",
    "核心",
    "本质",
    "问题",
    "痛点",
    "结论",
    "决定",
    "建议",
    "风险",
    "机会",
    "增长",
    "客户",
    "用户",
    "数据",
    "方案",
    "下一步",
    "我觉得",
    "我们需要",
    "action",
    "decision",
    "risk",
    "problem",
    "important",
    "key",
    "insight",
]

SHARE_TOPIC_MARKERS = (
    "好，",
    "好。",
    "OK",
    "那下面",
    "接下来",
    "首先",
    "然后这边",
    "然后再来",
    "然后主要",
    "对，我刚刚想说",
    "我可以分享",
    "那我自己",
    "如果总结",
    "总结一下",
    "这边分享",
)

SHARE_WEAK_STARTS = (
    "所以",
    "然后",
    "因为",
    "但是",
    "以及",
    "而且",
    "这个",
    "这些",
    "对，",
    "哦",
)

SHARE_SETUP_SIGNALS = (
    "场景",
    "背景",
    "一开始",
    "首先",
    "我当时",
    "我自己的用法",
    "比如",
    "举例",
    "brief",
)

SHARE_TENSION_SIGNALS = (
    "问题",
    "痛点",
    "困难",
    "障碍",
    "但是",
    "结果",
    "发现",
    "抓不到",
    "不对",
    "失败",
    "崩",
    "错",
    "踩坑",
)

SHARE_RESOLUTION_SIGNALS = (
    "后来",
    "解决",
    "所以",
    "最后",
    "总结",
    "learning",
    "机制",
    "流程",
    "方法",
    "架构",
    "可以",
    "能够",
    "我就",
)

SHARE_TOPIC_SIGNALS = (
    "学习点",
    "踩坑",
    "方法论",
    "经验",
    "建议",
    "重要",
    "及时性",
    "告警",
    "三权分立",
    "上下文",
    "记忆",
    "制度",
    "Agent",
    "agent",
    "Codex",
    "skill",
    "QA",
    "竞品",
    "监控",
    "PCV",
    "CCV",
)

QNA_NOISE_SIGNALS = (
    "谢谢大家",
    "有没有什么问题",
    "问题想交流",
    "我想问个问题",
    "今天分享就到这里",
    "哈哈",
    "拜拜",
)

SHARE_HARD_BOUNDARY_STARTS = (
    "看看在场",
    "我想问个问题",
    "哎，刚才线上有个问题",
)

TITLE_DISCOURSE_PREFIXES = (
    "好。",
    "好，",
    "OK？",
    "OK。",
    "OK，",
    "然后",
    "所以",
    "但是",
    "这个",
    "对，",
    "啊，",
    "哦，",
)


def parse_keywords(raw: str) -> list[str]:
    return [item.strip() for item in re.split(r"[,，\n]", raw) if item.strip()]


def score_cue(cue: Cue, keywords: list[str]) -> float:
    text = cue.text.lower()
    score = 0.0
    for keyword in keywords:
        key = keyword.lower()
        if key and key in text:
            score += 3.0 + text.count(key)

    if "?" in cue.text or "？" in cue.text:
        score += 1.0
    if any(marker in text for marker in ("so ", "therefore", "because", "因为", "所以", "但是")):
        score += 0.8
    if 20 <= len(cue.text) <= 160:
        score += 0.5
    return score


def build_highlight_plan(
    cues: list[Cue],
    source_subtitles: str,
    keywords: list[str],
    top_n: int,
    min_duration: float,
    max_duration: float,
    context_before: float,
    context_after: float,
) -> dict[str, Any]:
    scored = [(index, score_cue(cue, keywords)) for index, cue in enumerate(cues)]
    scored.sort(key=lambda item: item[1], reverse=True)

    if scored and scored[0][1] <= 0:
        scored = sorted(
            [(index, max(0.1, len(cue.text) / 100.0)) for index, cue in enumerate(cues)],
            key=lambda item: item[1],
            reverse=True,
        )

    clips: list[dict[str, Any]] = []
    for index, score in scored:
        if len(clips) >= top_n:
            break
        segment = segment_around_cue(
            cues=cues,
            anchor_index=index,
            min_duration=min_duration,
            max_duration=max_duration,
            context_before=context_before,
            context_after=context_after,
        )
        if any(overlap_ratio(segment, existing) > 0.45 for existing in clips):
            continue

        clip_number = len(clips) + 1
        transcript = segment_transcript(cues, segment["start_seconds"], segment["end_seconds"])
        clips.append(
            {
                "id": f"clip_{clip_number:03d}",
                "enabled": True,
                "title": make_title(cues[index].text),
                "start": format_timestamp(segment["start_seconds"]),
                "end": format_timestamp(segment["end_seconds"]),
                "duration_seconds": round(segment["end_seconds"] - segment["start_seconds"], 3),
                "score": round(score, 3),
                "reason": "命中高亮信号词或语义转折，建议人工复核后剪辑。",
                "transcript": transcript,
            }
        )

    clips.sort(key=lambda clip: clip["start"])
    for number, clip in enumerate(clips, start=1):
        clip["id"] = f"clip_{number:03d}"

    return {
        "version": 1,
        "source_subtitles": source_subtitles,
        "settings": {
            "keywords": keywords,
            "top_n": top_n,
            "min_duration": min_duration,
            "max_duration": max_duration,
            "context_before": context_before,
            "context_after": context_after,
        },
        "clips": clips,
    }


def build_share_highlight_plan(
    cues: list[Cue],
    source_subtitles: str,
    top_n: int,
    min_duration: float = 60.0,
    max_duration: float = 180.0,
    pause_threshold: float = 1.5,
) -> dict[str, Any]:
    """Build complete, reviewable clips for internal sharing and learning recaps."""

    candidates = share_candidate_segments(
        cues=cues,
        min_duration=min_duration,
        max_duration=max_duration,
        pause_threshold=pause_threshold,
    )
    scored = sorted(
        ((candidate, score_share_segment(cues, candidate)) for candidate in candidates),
        key=lambda item: item[1],
        reverse=True,
    )

    clips: list[dict[str, Any]] = []
    for candidate, score in scored:
        if len(clips) >= top_n:
            break
        if any(overlap_ratio(candidate, existing) > 0.12 for existing in clips):
            continue

        transcript = segment_transcript(cues, candidate["start_seconds"], candidate["end_seconds"])
        clip_number = len(clips) + 1
        clips.append(
            {
                "id": f"clip_{clip_number:03d}",
                "enabled": True,
                "type": classify_share_segment(transcript),
                "title": make_share_title(transcript),
                "summary": make_share_summary(transcript),
                "start": format_timestamp(candidate["start_seconds"]),
                "end": format_timestamp(candidate["end_seconds"]),
                "duration_seconds": round(candidate["end_seconds"] - candidate["start_seconds"], 3),
                "score": round(score, 3),
                "reason": share_reason(transcript),
                "transcript": transcript,
            }
        )

    clips.sort(key=lambda clip: clip["start"])
    for number, clip in enumerate(clips, start=1):
        clip["id"] = f"clip_{number:03d}"

    return {
        "version": 1,
        "mode": "share",
        "source_subtitles": source_subtitles,
        "settings": {
            "top_n": top_n,
            "min_duration": min_duration,
            "max_duration": max_duration,
            "pause_threshold": pause_threshold,
        },
        "clips": clips,
    }


def share_candidate_segments(
    cues: list[Cue],
    min_duration: float,
    max_duration: float,
    pause_threshold: float,
) -> list[dict[str, Any]]:
    if not cues:
        return []

    boundaries = share_boundaries(cues, pause_threshold)
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[int, int]] = set()

    for start_pos, start_index in enumerate(boundaries[:-1]):
        for end_index in boundaries[start_pos + 1 :]:
            start = cues[start_index].start
            end = cues[end_index - 1].end
            duration = end - start
            if duration < min_duration:
                continue
            if duration > max_duration:
                break
            if starts_hard_share_boundary(cues[start_index].text):
                continue
            if crosses_hard_share_boundary(cues, start_index, end_index):
                continue
            key = (start_index, end_index)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(
                {
                    "start_seconds": start,
                    "end_seconds": end,
                    "start_index": float(start_index),
                    "end_index": float(end_index - 1),
                }
            )

    if candidates:
        return candidates

    # Fallback for very short files: create one cue-aligned candidate.
    end_index = len(cues)
    while end_index > 1 and cues[end_index - 1].end - cues[0].start > max_duration:
        end_index -= 1
    return [
        {
            "start_seconds": cues[0].start,
            "end_seconds": cues[end_index - 1].end,
            "start_index": 0.0,
            "end_index": float(end_index - 1),
        }
    ]


def share_boundaries(cues: list[Cue], pause_threshold: float) -> list[int]:
    boundaries = {0, len(cues)}
    previous_end = cues[0].end
    for index, cue in enumerate(cues[1:], start=1):
        gap = cue.start - previous_end
        text = cue.text.strip()
        previous_text = cues[index - 1].text.strip()
        strong_marker = text.startswith(SHARE_TOPIC_MARKERS)
        hard_boundary = starts_hard_share_boundary(text)
        section_shift = strong_marker and gap >= 0.2
        if gap >= pause_threshold or section_shift or hard_boundary:
            boundaries.add(index)
        if previous_text.endswith(("谢谢。", "OK。", "OK", "这样。")) and gap >= 0.6:
            boundaries.add(index)
        previous_end = cue.end
    return sorted(boundaries)


def starts_hard_share_boundary(text: str) -> bool:
    return text.strip().startswith(SHARE_HARD_BOUNDARY_STARTS)


def crosses_hard_share_boundary(cues: list[Cue], start_index: int, end_index: int) -> bool:
    return any(starts_hard_share_boundary(cues[index].text) for index in range(start_index + 1, end_index))


def score_share_segment(cues: list[Cue], segment: dict[str, Any]) -> float:
    start = float(segment["start_seconds"])
    end = float(segment["end_seconds"])
    duration = end - start
    transcript = segment_transcript(cues, start, end)
    text = transcript.lower()
    first_twenty_seconds = segment_transcript(cues, start, min(end, start + 20.0)).lower()
    start_text = next((cue.text.strip() for cue in cues if cue.end >= start and cue.start <= end), "")
    end_text = next((cue.text.strip() for cue in reversed(cues) if cue.end >= start and cue.start <= end), "")

    score = 0.0
    score += duration_fit_score(duration)
    score += signal_count(text, SHARE_TOPIC_SIGNALS) * 2.0
    setup = signal_count(text, SHARE_SETUP_SIGNALS)
    tension = signal_count(text, SHARE_TENSION_SIGNALS)
    resolution = signal_count(text, SHARE_RESOLUTION_SIGNALS)
    score += min(setup, 3) * 1.3
    score += min(tension, 5) * 1.5
    score += min(resolution, 5) * 1.4
    if setup and tension and resolution:
        score += 5.0
    if tension and resolution:
        score += 2.0
    if starts_strongly(start_text):
        score += 2.5
    if starts_weakly(start_text):
        score -= 4.0
    if ends_weakly(end_text):
        score -= 1.5
    score -= signal_count(text, QNA_NOISE_SIGNALS) * 2.2
    if signal_count(first_twenty_seconds, QNA_NOISE_SIGNALS) or starts_like_qna_tail(start_text):
        score -= 7.0
    if not setup and not tension:
        score -= 5.0
    if "谢谢大家" in text and duration < 90:
        score -= 4.0
    return score


def duration_fit_score(duration: float) -> float:
    if 75 <= duration <= 150:
        return 7.0
    if 60 <= duration < 75 or 150 < duration <= 180:
        return 5.0
    if 45 <= duration < 60 or 180 < duration <= 210:
        return 2.0
    return -2.0


def signal_count(text: str, signals: tuple[str, ...]) -> int:
    lowered = text.lower()
    return sum(lowered.count(signal.lower()) for signal in signals if signal)


def starts_weakly(text: str) -> bool:
    stripped = text.strip()
    if stripped.startswith(("好，", "好。", "那下面", "接下来", "首先", "OK", "对，我刚刚想说")):
        return False
    return stripped.startswith(SHARE_WEAK_STARTS)


def starts_strongly(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith(
        (
            "好，那下面",
            "好，今天",
            "那我自己",
            "好。然后痛点",
            "然后，这边分享",
            "然后再来讲",
            "对，我刚刚想说",
            "我可以分享",
            "那我自己",
            "如果总结",
            "我可以分享",
            "那我自己在做",
        )
    )


def starts_like_qna_tail(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith(("要钱", "钱是", "谢谢", "可以看大家", "看看在场", "我想问个问题", "来。", "啊。", "哦。", "对，"))


def ends_weakly(text: str) -> bool:
    stripped = text.strip(" ，,。.!！?？")
    return stripped.endswith(("然后", "因为", "比如", "这个", "就是", "以及", "但是"))


def classify_share_segment(transcript: str) -> str:
    text = transcript.lower()
    if any(signal.lower() in text for signal in ("三权分立", "上下文", "记忆", "制度", "skill", "agent")):
        return "方法论"
    if any(signal.lower() in text for signal in ("kol", "pcv", "ccv", "竞品", "监控", "告警")):
        return "案例分享"
    if any(signal.lower() in text for signal in ("踩坑", "问题", "错误", "不对", "失败", "崩")):
        return "踩坑复盘"
    if any(signal.lower() in text for signal in ("方法", "流程", "机制", "架构", "三权分立", "制度", "skill")):
        return "方法论"
    if any(signal.lower() in text for signal in ("竞品", "监控", "KOL".lower(), "PCV".lower(), "CCV".lower())):
        return "案例分享"
    if "?" in transcript or "？" in transcript:
        return "Q&A"
    return "观点分享"


def share_reason(transcript: str) -> str:
    parts = []
    text = transcript.lower()
    if signal_count(text, SHARE_SETUP_SIGNALS):
        parts.append("有场景铺垫")
    if signal_count(text, SHARE_TENSION_SIGNALS):
        parts.append("包含问题或踩坑")
    if signal_count(text, SHARE_RESOLUTION_SIGNALS):
        parts.append("给出做法或结论")
    if not parts:
        parts.append("形成相对完整的观点单元")
    return "、".join(parts) + "，适合作为分享片段人工复核。"


def make_share_title(transcript: str) -> str:
    text = transcript.lower()
    if "三权分立" in transcript:
        return "三权分立式 Agent 工作流"
    if any(signal in text for signal in ("记忆", "memory", "上下文")) and "skill" in text:
        return "Agent 记忆与 Skill 分层"
    if any(signal in text for signal in ("记忆", "memory", "上下文")):
        return "Agent 上下文记忆管理"
    if "agent" in text and any(signal in text for signal in ("经验", "判断", "汇总", "平台", "skill")):
        return "Agent 经验沉淀复用"
    if any(signal in text for signal in ("codex", "claude", "cloud session", "subagent")):
        return "多模型协作开发工作流"
    if any(signal in text for signal in ("ccv", "pcv", "youtube", "tiktok")):
        return "直播数据抓取踩坑"
    if any(signal in text for signal in ("kol", "监控", "告警")):
        return "KOL 内容监控告警"
    if any(signal in text for signal in ("ppt", "imagine")):
        return "AI 做 PPT 的实践坑"

    def sentence_score(sentence: str) -> float:
        text = sentence.lower()
        value = 0.0
        value += signal_count(text, SHARE_TOPIC_SIGNALS) * 2.0
        value += signal_count(text, SHARE_TENSION_SIGNALS) * 1.4
        value += signal_count(text, SHARE_RESOLUTION_SIGNALS) * 1.2
        length = len(sentence)
        if 14 <= length <= 42:
            value += 3.0
        elif length <= 70:
            value += 1.0
        if starts_weakly(sentence):
            value -= 1.0
        return value

    sentences = split_share_sentences(transcript)
    if not sentences:
        return "分享片段"

    title = max(sentences, key=sentence_score)
    return make_title(clean_title(title), max_chars=22)


def make_share_summary(transcript: str) -> str:
    text = transcript.lower()
    if "三权分立" in transcript:
        return "介绍把 Agent 拆成策划、执行和审计角色的工作流，用角色制衡降低上下文混乱。"
    if any(signal in text for signal in ("记忆", "memory", "上下文", "skill")):
        return "讨论 Agent 在记忆、上下文和 skill 管理上的问题，并给出分层沉淀和清理的做法。"
    if "agent" in text and any(signal in text for signal in ("经验", "判断", "汇总", "平台", "skill")):
        return "讨论如何把个人 Agent 里的业务经验、判断标准和 skill 沉淀成可复用的平台能力。"
    if any(signal in text for signal in ("codex", "claude", "cloud session", "subagent")):
        return "分享多模型协作开发的分工方式，强调规划、执行、测试和清理上下文的节奏。"
    if any(signal in text for signal in ("ccv", "pcv", "youtube", "tiktok")):
        return "说明直播数据在不同平台上的抓取限制，以及如何让 Agent 校验 PCV/CCV 数据。"
    if any(signal in text for signal in ("kol", "监控", "告警")):
        return "总结 KOL 内容监控从人工追踪到自动告警的做法，并保留平台数据抓取中的关键坑点。"
    if any(signal in text for signal in ("ppt", "imagine")):
        return "复盘用 AI 制作 PPT 的流程，重点是先生成风格方案和 spec，再让工具落地。"

    sentences = [clean_title(sentence) for sentence in split_share_sentences(transcript)]
    sentences = [sentence for sentence in sentences if sentence and not starts_weakly(sentence)]
    if not sentences:
        sentences = [clean_title(sentence) for sentence in split_share_sentences(transcript)]
    summary = "。".join(sentences[:2]).strip("。")
    if not summary:
        return "概括一个相对完整的分享片段，建议预览后再决定是否剪出。"
    return make_title(summary, max_chars=72)


def split_share_sentences(text: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", text).strip()
    if not normalized:
        return []
    pieces = re.split(r"(?<=[。！？!?])\s*|[；;]\s*", normalized)
    return [piece.strip(" ，,。.!！?？") for piece in pieces if piece.strip(" ，,。.!！?？")]


def segment_around_cue(
    cues: list[Cue],
    anchor_index: int,
    min_duration: float,
    max_duration: float,
    context_before: float,
    context_after: float,
) -> dict[str, float]:
    start_index = anchor_index
    end_index = anchor_index
    start = max(0.0, cues[anchor_index].start - context_before)
    end = cues[anchor_index].end + context_after

    left = anchor_index - 1
    right = anchor_index + 1
    take_left_next = True
    while end - start < min_duration and (left >= 0 or right < len(cues)):
        if take_left_next and left >= 0:
            start_index = left
            start = cues[left].start
            left -= 1
        elif right < len(cues):
            end_index = right
            end = cues[right].end
            right += 1
        elif left >= 0:
            start_index = left
            start = cues[left].start
            left -= 1
        take_left_next = not take_left_next

    duration = end - start
    if duration > max_duration:
        anchor_mid = (cues[anchor_index].start + cues[anchor_index].end) / 2.0
        start = max(0.0, anchor_mid - max_duration / 2.0)
        end = start + max_duration

    return {
        "start_seconds": start,
        "end_seconds": end,
        "start_index": float(start_index),
        "end_index": float(end_index),
    }


def overlap_ratio(candidate: dict[str, Any], existing: dict[str, Any]) -> float:
    candidate_start = candidate.get("start_seconds")
    candidate_end = candidate.get("end_seconds")
    if candidate_start is None:
        candidate_start = timestamp_seconds(candidate["start"])
        candidate_end = timestamp_seconds(candidate["end"])

    existing_start = timestamp_seconds(existing["start"])
    existing_end = timestamp_seconds(existing["end"])
    overlap = max(0.0, min(candidate_end, existing_end) - max(candidate_start, existing_start))
    shortest = max(0.001, min(candidate_end - candidate_start, existing_end - existing_start))
    return overlap / shortest


def timestamp_seconds(value: str) -> float:
    hours, minutes, rest = value.split(":")
    seconds, millis = rest.replace(",", ".").split(".")
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000


def segment_transcript(cues: list[Cue], start: float, end: float) -> str:
    selected = [cue.text for cue in cues if cue.end >= start and cue.start <= end]
    return " ".join(selected).strip()


def clean_title(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text).strip(" ，,。.!！?？")
    changed = True
    while changed:
        changed = False
        for prefix in TITLE_DISCOURSE_PREFIXES:
            if normalized.startswith(prefix):
                normalized = normalized[len(prefix) :].strip(" ，,。.!！?？")
                changed = True
    return normalized


def make_title(text: str, max_chars: int = 34) -> str:
    normalized = re.sub(r"\s+", " ", text).strip()
    if len(normalized) <= max_chars:
        return normalized
    return normalized[:max_chars].rstrip("，,。.!！?？ ") + "..."


def write_review_markdown(plan: dict[str, Any], path: Path) -> None:
    lines = [
        "# Clip Plan Review",
        "",
        "检查下面的片段。如果不想剪某段，把 `clip_plan.json` 里对应的 `enabled` 改成 `false`。",
        "",
    ]
    for clip in plan.get("clips", []):
        lines.extend(
            [
                f"## {clip['id']} - {clip['title']}",
                "",
                f"- Time: `{clip['start']}` -> `{clip['end']}` ({clip['duration_seconds']}s)",
                f"- Score: `{clip['score']}`",
                f"- Reason: {clip['reason']}",
                "",
                clip["transcript"],
                "",
            ]
        )
    path.write_text("\n".join(lines), encoding="utf-8")
