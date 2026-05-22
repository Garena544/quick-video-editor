# 自动剪辑工作流

## 目标

用本地文件替代飞书入口，复刻“逐字稿挑可分享片段，再用 ffmpeg 自动剪辑”的流程。

## 输入

- `input/meeting.mp4`: Zoom 或其他会议录制视频。
- `input/meeting.srt`: 带时间戳的字幕文件。也支持 WebVTT。

## 流程

1. 解析字幕，把每条字幕变成 `start/end/text`。
2. 默认按分享场景生成完整候选片段，也可以切到关键词短切。
3. 输出 `output/recap.md`、`output/clip_plan.json` 和 `output/review.md` 给人复核。
4. 先看整体复盘和剪辑建议，再关闭不需要的片段，或调整时间戳。
5. 调用 `ffmpeg` 生成 `output/clips/*.mp4`。

## 推荐操作

页面方式：

```bash
python3 scripts/clipper_web.py
```

然后打开 `http://127.0.0.1:8787`，生成候选片段、查看整体复盘和剪辑建议、预览、复核并剪辑。页面会把每次任务写入 `output/web_jobs/`，包括复盘、剪辑计划、成片和标题简介。

命令行方式：

```bash
python3 scripts/zoom_clipper.py plan \
  --subtitles input/meeting.srt \
  --mode share \
  --out output/clip_plan.json \
  --review output/review.md \
  --recap output/recap.md \
  --top 8
```

复核 `output/review.md` 和 `output/clip_plan.json` 后：

```bash
python3 scripts/zoom_clipper.py cut \
  --video input/meeting.mp4 \
  --plan output/clip_plan.json \
  --out-dir output/clips \
  --handle-before 1.5 \
  --handle-after 1.5
```

## 让 Codex/Claude 参与挑选

先导出完整带时间戳文本：

```bash
python3 scripts/zoom_clipper.py transcript \
  --subtitles input/meeting.srt \
  --out output/transcript.md
```

然后让 Codex/Claude 按这个格式返回片段：

```json
[
  {
    "title": "片段标题",
    "start": "00:12:34.000",
    "end": "00:13:20.000",
    "reason": "为什么值得剪"
  }
]
```

把结果填回 `output/clip_plan.json`，再运行 `cut`。

## 常见问题

- 字幕整体慢了：`cut` 时加 `--offset 1.2`。
- 片段开头太突兀：`cut` 时加 `--handle-before 1.5`。
- 片段结尾太紧：`cut` 时加 `--handle-after 1.5`。
- 只有纯文本逐字稿：需要先做音频对齐或重新导出带时间戳字幕。
