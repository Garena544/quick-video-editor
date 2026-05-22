"""Overall recap and editing advice for a generated clip plan."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .subtitles import Cue, format_timestamp


THEME_SIGNALS = {
    "KOL/内容监控": ("kol", "监控", "告警", "pcv", "ccv", "直播", "youtube", "tiktok", "facebook"),
    "Agent 工作流": ("agent", "codex", "cloud", "subagent", "上下文", "记忆", "skill", "三权分立"),
    "踩坑复盘": ("问题", "踩坑", "失败", "错误", "不对", "崩", "事故", "幻觉"),
    "方法论沉淀": ("方法", "机制", "流程", "总结", "learning", "经验", "制度", "判断"),
}

WEAK_TITLE_PREFIXES = ("然后", "所以", "但是", "这个", "啊", "哦", "对，")


def build_plan_recap(cues: list[Cue], plan: dict[str, Any]) -> dict[str, Any]:
    """Create a human-readable recap before the user starts cutting clips."""

    clips = list(plan.get("clips", []))
    full_text = normalize_text(" ".join(cue.text for cue in cues))
    duration_seconds = (cues[-1].end - cues[0].start) if cues else 0.0
    themes = detect_themes(full_text, clips)
    recommended = recommend_clips(clips)
    cautious = cautious_clips(clips)
    similar = similar_clip_groups(clips)

    return {
        "title": "整体复盘与剪辑建议",
        "overview": build_overview(duration_seconds, clips, themes, recommended),
        "stats": {
            "source_duration": format_timestamp(max(0.0, duration_seconds)),
            "candidate_count": len(clips),
            "recommended_count": len([item for item in recommended if item["priority"] == "优先剪"]),
        },
        "themes": themes,
        "editing_advice": build_editing_advice(clips, recommended, cautious, similar),
        "recommended_clips": recommended,
        "cautious_clips": cautious,
        "similar_clips": similar,
    }


def apply_default_clip_selection(plan: dict[str, Any], recap: dict[str, Any]) -> None:
    """Enable the strongest recommendation set and leave other candidates available."""

    selected_ids = {
        str(clip.get("id") or "")
        for clip in recap.get("recommended_clips", [])
        if clip.get("priority") == "优先剪"
    }
    if not selected_ids:
        selected_ids = {str(clip.get("id") or "") for clip in list(plan.get("clips", []))[:3]}
    for clip in plan.get("clips", []):
        clip["enabled"] = str(clip.get("id") or "") in selected_ids


def build_transcript_segments(cues: list[Cue], clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return cue-level transcript rows annotated with overlapping clip ids."""

    clip_ranges = []
    for clip in clips:
        clip_ranges.append(
            {
                "id": str(clip.get("id") or ""),
                "start": timestamp_seconds(str(clip.get("start") or "")),
                "end": timestamp_seconds(str(clip.get("end") or "")),
            }
        )

    rows: list[dict[str, Any]] = []
    for cue in cues:
        clip_ids = [
            item["id"]
            for item in clip_ranges
            if item["id"] and max(cue.start, item["start"]) < min(cue.end, item["end"])
        ]
        rows.append(
            {
                "start": format_timestamp(cue.start),
                "end": format_timestamp(cue.end),
                "text": cue.text,
                "clip_ids": clip_ids,
            }
        )
    return rows


def detect_themes(full_text: str, clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    text = full_text.lower()
    rows: list[dict[str, Any]] = []
    for name, signals in THEME_SIGNALS.items():
        score = sum(text.count(signal.lower()) for signal in signals)
        clip_count = sum(1 for clip in clips if name_matches_clip(name, clip))
        total = score + clip_count * 3
        if total > 0:
            rows.append(
                {
                    "name": name,
                    "weight": total,
                    "summary": theme_summary(name),
                }
            )

    rows.sort(key=lambda row: row["weight"], reverse=True)
    return rows[:3]


def name_matches_clip(theme_name: str, clip: dict[str, Any]) -> bool:
    clip_type = str(clip.get("type") or "")
    transcript = normalize_text(str(clip.get("transcript") or "")).lower()
    if theme_name == "KOL/内容监控":
        return clip_type == "案例分享" or any(word in transcript for word in ("kol", "pcv", "ccv", "监控", "告警"))
    if theme_name == "Agent 工作流":
        return any(word in transcript for word in ("agent", "codex", "cloud", "上下文", "记忆", "skill"))
    if theme_name == "踩坑复盘":
        return clip_type == "踩坑复盘" or any(word in transcript for word in ("踩坑", "问题", "失败", "崩"))
    if theme_name == "方法论沉淀":
        return clip_type == "方法论"
    return False


def theme_summary(name: str) -> str:
    summaries = {
        "KOL/内容监控": "偏业务案例，适合作为开场或场景说明。",
        "Agent 工作流": "偏实践经验，适合剪成内部复用的方法段。",
        "踩坑复盘": "冲突感强，适合保留问题和解决过程。",
        "方法论沉淀": "可迁移性强，适合作为最终 takeaway。",
    }
    return summaries.get(name, "适合作为补充片段。")


def recommend_clips(clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranked = sorted(clips, key=clip_priority_score, reverse=True)
    selected = ranked[: min(5, len(ranked))]
    priority_by_id = {str(clip.get("id") or ""): ("优先剪" if index < 3 else "备选") for index, clip in enumerate(selected)}
    selected.sort(key=lambda clip: timestamp_seconds(str(clip.get("start") or "00:00:00.000")))

    rows: list[dict[str, Any]] = []
    for clip in selected:
        clip_id = str(clip.get("id") or "")
        priority = priority_by_id.get(clip_id, "备选")
        rows.append(
            {
                "id": clip_id,
                "title": str(clip.get("title") or "未命名片段"),
                "summary": str(clip.get("summary") or ""),
                "type": str(clip.get("type") or "候选片段"),
                "start": str(clip.get("start") or ""),
                "end": str(clip.get("end") or ""),
                "duration_seconds": round(float(clip.get("duration_seconds") or 0.0), 3),
                "score": float(clip.get("score") or 0.0),
                "priority": priority,
                "why": recommendation_reason(clip),
                "suggested_edit": suggested_edit(clip),
            }
        )
    return rows


def cautious_clips(clips: list[dict[str, Any]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for clip in clips:
        transcript = normalize_text(str(clip.get("transcript") or ""))
        title = normalize_text(str(clip.get("title") or ""))
        score = float(clip.get("score") or 0.0)
        reasons = []
        if score < 38:
            reasons.append("分数偏低")
        if title.startswith(WEAK_TITLE_PREFIXES):
            reasons.append("标题或开头偏口语")
        if any(marker in transcript[:80] for marker in ("我想问个问题", "看看在场", "谢谢大家")):
            reasons.append("可能夹带 Q&A 过渡")
        if reasons:
            rows.append(
                {
                    "id": str(clip.get("id") or ""),
                    "title": title or "未命名片段",
                    "reason": "、".join(reasons),
                }
            )
    return rows[:4]


def similar_clip_groups(clips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Find candidate clips that likely cover the same idea."""

    if len(clips) < 2:
        return []

    pairs: list[tuple[str, str, float]] = []
    by_id = {str(clip.get("id") or ""): clip for clip in clips}
    for left_index, left in enumerate(clips):
        left_id = str(left.get("id") or "")
        for right in clips[left_index + 1 :]:
            right_id = str(right.get("id") or "")
            score = clip_similarity(left, right)
            if score >= 0.34 or are_nearby_related(left, right, score):
                pairs.append((left_id, right_id, score))

    groups = connected_clip_groups(pairs)
    rows: list[dict[str, Any]] = []
    for group_ids in groups:
        group_clips = [by_id[clip_id] for clip_id in group_ids if clip_id in by_id]
        if len(group_clips) < 2:
            continue
        group_clips.sort(key=lambda clip: timestamp_seconds(str(clip.get("start") or "")))
        best = max(group_clips, key=clip_priority_score)
        start = min(timestamp_seconds(str(clip.get("start") or "")) for clip in group_clips)
        end = max(timestamp_seconds(str(clip.get("end") or "")) for clip in group_clips)
        time_span = end - start
        action = "建议二选一" if time_span > 420 else "可以合并"
        rows.append(
            {
                "ids": [str(clip.get("id") or "") for clip in group_clips],
                "titles": [str(clip.get("title") or "未命名片段") for clip in group_clips],
                "theme": dominant_group_theme(group_clips),
                "reason": similar_group_reason(group_clips),
                "suggestion": build_group_suggestion(group_clips, best, action),
                "action": action,
                "preferred_clip_id": str(best.get("id") or ""),
                "order": [str(clip.get("id") or "") for clip in group_clips],
            }
        )

    rows.sort(key=lambda row: (len(row["ids"]), row["ids"][0]), reverse=True)
    return rows[:4]


def clip_similarity(left: dict[str, Any], right: dict[str, Any]) -> float:
    left_tokens = topic_tokens(left)
    right_tokens = topic_tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    overlap = len(left_tokens & right_tokens)
    union = len(left_tokens | right_tokens)
    score = overlap / union if union else 0.0
    if str(left.get("type") or "") == str(right.get("type") or ""):
        score += 0.05
    if normalize_text(str(left.get("summary") or "")) == normalize_text(str(right.get("summary") or "")):
        score += 0.35
    return min(score, 1.0)


def topic_tokens(clip: dict[str, Any]) -> set[str]:
    text = normalize_text(
        " ".join(
            [
                str(clip.get("title") or ""),
                str(clip.get("summary") or ""),
                str(clip.get("transcript") or "")[:260],
            ]
        )
    ).lower()
    tokens = set(re.findall(r"[a-z0-9][a-z0-9_-]{1,}", text))
    chinese = re.findall(r"[\u4e00-\u9fff]+", text)
    for chunk in chinese:
        if len(chunk) == 1:
            tokens.add(chunk)
        else:
            tokens.update(chunk[index : index + 2] for index in range(len(chunk) - 1))
    stop_tokens = {
        "这个",
        "就是",
        "然后",
        "我们",
        "他们",
        "一个",
        "可以",
        "因为",
        "所以",
        "进行",
        "讨论",
        "说明",
        "分享",
        "介绍",
    }
    return {token for token in tokens if token not in stop_tokens and len(token) > 1}


def are_nearby_related(left: dict[str, Any], right: dict[str, Any], score: float) -> bool:
    if str(left.get("type") or "") != str(right.get("type") or ""):
        return False
    left_start = timestamp_seconds(str(left.get("start") or ""))
    right_start = timestamp_seconds(str(right.get("start") or ""))
    return abs(left_start - right_start) <= 360 and score >= 0.22


def connected_clip_groups(pairs: list[tuple[str, str, float]]) -> list[list[str]]:
    neighbors: dict[str, set[str]] = {}
    for left, right, _score in pairs:
        neighbors.setdefault(left, set()).add(right)
        neighbors.setdefault(right, set()).add(left)

    seen: set[str] = set()
    groups: list[list[str]] = []
    for clip_id in sorted(neighbors):
        if clip_id in seen:
            continue
        stack = [clip_id]
        group: list[str] = []
        seen.add(clip_id)
        while stack:
            current = stack.pop()
            group.append(current)
            for next_id in neighbors.get(current, set()):
                if next_id not in seen:
                    seen.add(next_id)
                    stack.append(next_id)
        if len(group) >= 2:
            groups.append(sorted(group))
    return groups


def dominant_group_theme(clips: list[dict[str, Any]]) -> str:
    phrase_scores: dict[str, int] = {}
    phrase_signals = {
        "Agent": ("agent",),
        "记忆": ("记忆",),
        "上下文": ("上下文",),
        "Skill": ("skill",),
        "经验沉淀": ("经验沉淀", "沉淀"),
        "三权分立": ("三权分立",),
        "内容监控": ("监控", "告警"),
    }
    for clip in clips:
        text = normalize_text(
            " ".join(
                [
                    str(clip.get("title") or ""),
                    str(clip.get("summary") or ""),
                    str(clip.get("transcript") or ""),
                ]
            )
        ).lower()
        for phrase, signals in phrase_signals.items():
            if any(signal.lower() in text for signal in signals):
                phrase_scores[phrase] = phrase_scores.get(phrase, 0) + 1
    top_phrases = [
        phrase
        for phrase, _score in sorted(phrase_scores.items(), key=lambda item: item[1], reverse=True)[:3]
    ]
    if top_phrases:
        return " / ".join(top_phrases)

    words: dict[str, int] = {}
    for clip in clips:
        for token in topic_tokens(clip):
            if len(token) >= 3 or token in {"记忆", "上下文", "skill", "agent"}:
                words[token] = words.get(token, 0) + 1
    top = [word for word, _count in sorted(words.items(), key=lambda item: item[1], reverse=True)[:3]]
    if top:
        return " / ".join(top)
    clip_type = str(clips[0].get("type") or "")
    return clip_type or "相似主题"


def similar_group_reason(clips: list[dict[str, Any]]) -> str:
    types = {str(clip.get("type") or "") for clip in clips if clip.get("type")}
    summaries = {normalize_text(str(clip.get("summary") or "")) for clip in clips if clip.get("summary")}
    if len(summaries) == 1 and summaries:
        return "摘要高度相近，可能是在讲同一组方法或经验。"
    if len(types) == 1:
        return f"都属于{next(iter(types))}，主题词重叠较多。"
    return "标题、摘要或逐字稿主题词重叠较多。"


def build_group_suggestion(clips: list[dict[str, Any]], best: dict[str, Any], action: str) -> str:
    best_id = str(best.get("id") or "")
    if action == "建议二选一":
        return f"{action}：优先预览 {best_id}，如果它的结论完整，就不要重复保留整组。"
    order = " -> ".join(str(clip.get("id") or "") for clip in clips)
    return f"{action}：可以按时间顺序 {order} 串成一个连续片段，或保留 {best_id} 作为主片段。"


def clip_priority_score(clip: dict[str, Any]) -> float:
    score = float(clip.get("score") or 0.0)
    duration = float(clip.get("duration_seconds") or 0.0)
    clip_type = str(clip.get("type") or "")
    transcript = normalize_text(str(clip.get("transcript") or ""))

    if 90 <= duration <= 260:
        score += 8.0
    elif 60 <= duration < 90 or 260 < duration <= 360:
        score += 4.0
    else:
        score -= 3.0
    if clip_type in {"案例分享", "踩坑复盘", "方法论"}:
        score += 3.0
    if "所以" in transcript or "总结" in transcript or "learning" in transcript.lower():
        score += 2.0
    if normalize_text(str(clip.get("title") or "")).startswith(WEAK_TITLE_PREFIXES):
        score -= 1.5
    return score


def recommendation_reason(clip: dict[str, Any]) -> str:
    parts = []
    clip_type = str(clip.get("type") or "")
    reason = str(clip.get("reason") or "")
    if clip_type:
        parts.append(f"{clip_type}定位清楚")
    if reason:
        parts.append(reason.replace("，适合作为分享片段人工复核。", ""))
    if not parts:
        parts.append("信息密度较高，值得预览确认")
    return "；".join(parts)


def suggested_edit(clip: dict[str, Any]) -> str:
    duration = float(clip.get("duration_seconds") or 0.0)
    title = normalize_text(str(clip.get("title") or ""))
    if duration > 260:
        return "先预览中段转折，必要时拆成两个片段。"
    if title.startswith(WEAK_TITLE_PREFIXES):
        return "建议检查开头 5-10 秒，必要时向后微调到观点句。"
    if duration < 90:
        return "片段较短，适合做精华补充。"
    return "建议保留完整结构，只微调片头片尾停顿。"


def build_overview(
    duration_seconds: float,
    clips: list[dict[str, Any]],
    themes: list[dict[str, Any]],
    recommended: list[dict[str, Any]],
) -> str:
    theme_names = "、".join(theme["name"] for theme in themes) or "多个分享主题"
    if recommended:
        first = recommended[0]
        lead = f"建议先从 {first['id']} 开始预览，它的主题是“{first['title']}”。"
    else:
        lead = "建议先从分数最高的片段开始预览。"
    return (
        f"这场素材约 {format_timestamp(max(0.0, duration_seconds))}，主要围绕 {theme_names} 展开。"
        f"当前生成了 {len(clips)} 个候选片段，适合先筛成 3-5 个可独立分享的段落。{lead}"
    )


def build_editing_advice(
    clips: list[dict[str, Any]],
    recommended: list[dict[str, Any]],
    cautious: list[dict[str, str]],
    similar: list[dict[str, Any]],
) -> list[str]:
    total_recommended_duration = sum(float(item.get("duration_seconds") or 0.0) for item in recommended[:3])
    advice = [
        "先看“优先剪”的 3 条，确认每条是否有完整的背景、问题和结论。",
        f"如果只做内部分享，建议首轮成片总时长控制在 {format_minutes(total_recommended_duration)} 左右。",
        "每条片段剪之前预览开头和结尾各 10 秒，重点修掉主持语、重复确认和明显口癖。",
    ]
    types = {str(clip.get("type") or "") for clip in clips}
    if {"案例分享", "方法论"} <= types:
        advice.append("组合顺序可以用“业务案例 -> 方法论 -> 踩坑/问答补充”，观众更容易跟上。")
    if similar:
        advice.append("检测到主题相似片段，先按“二选一/合并”建议处理，避免成片内容重复。")
    if cautious:
        advice.append("谨慎片段不要直接批量剪，先确认开头是不是进入观点，而不是会议过渡。")
    return advice


def write_recap_markdown(recap: dict[str, Any], path: Path) -> None:
    lines = [
        "# 整体复盘与剪辑建议",
        "",
        str(recap.get("overview") or ""),
        "",
        "## 主题",
        "",
    ]
    for theme in recap.get("themes", []):
        lines.append(f"- {theme['name']}: {theme['summary']}")
    lines.extend(["", "## 剪辑建议", ""])
    for item in recap.get("editing_advice", []):
        lines.append(f"- {item}")
    lines.extend(["", "## 推荐片段", ""])
    for clip in recap.get("recommended_clips", []):
        lines.extend(
            [
                f"### {clip['priority']} - {clip['id']} {clip['title']}",
                "",
                f"- Time: `{clip['start']}` -> `{clip['end']}` ({clip['duration_seconds']}s)",
                f"- Type: {clip['type']}",
                f"- Why: {clip['why']}",
                f"- Summary: {clip.get('summary') or '暂无摘要'}",
                f"- Edit: {clip['suggested_edit']}",
                "",
            ]
        )
    cautious = recap.get("cautious_clips", [])
    if cautious:
        lines.extend(["## 谨慎片段", ""])
        for clip in cautious:
            lines.append(f"- {clip['id']} {clip['title']}: {clip['reason']}")
    similar = recap.get("similar_clips", [])
    if similar:
        lines.extend(["", "## 相似片段与组合建议", ""])
        for group in similar:
            lines.append(
                f"- {', '.join(group['ids'])}: {group['action']}。{group['suggestion']} "
                f"原因：{group['reason']}"
            )
    path.write_text("\n".join(lines), encoding="utf-8")


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def timestamp_seconds(value: str) -> float:
    parts = value.replace(",", ".").split(":")
    if len(parts) != 3:
        return 0.0
    hours, minutes, rest = parts
    seconds, _, millis = rest.partition(".")
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int((millis or "0").ljust(3, "0")[:3]) / 1000


def format_minutes(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} 分钟"
