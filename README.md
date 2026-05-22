# 自动剪辑视频工作流

一个本地自动剪辑工作流原型：用 Zoom 录制视频和带时间戳的字幕文件，自动生成可分享的完整片段候选，再调用 `ffmpeg` 批量剪辑。

飞书不是必要条件。这个项目只依赖三件事：

- 一份会议视频，例如 `input/meeting.mp4`
- 一份带时间戳的字幕，例如 `input/meeting.srt` 或 `input/meeting.vtt`
- 本机可用的 `ffmpeg`

## 快速开始

把视频和字幕放进 `input/`，然后生成候选片段：

```bash
python3 scripts/zoom_clipper.py plan \
  --subtitles input/meeting.srt \
  --out output/clip_plan.json \
  --review output/review.md \
  --top 8
```

检查并手动调整 `output/clip_plan.json`。如果某个片段不想剪，把它的 `enabled` 改成 `false`。

然后批量剪辑：

```bash
python3 scripts/zoom_clipper.py cut \
  --video input/meeting.mp4 \
  --plan output/clip_plan.json \
  --out-dir output/clips
```

## 本地页面

也可以启动一个本地 Web 工作台：

```bash
python3 scripts/clipper_web.py
```

打开 `http://127.0.0.1:8787` 后，可以上传或填写 `input/` 里的视频、字幕路径，生成高亮候选，先查看整体复盘和剪辑建议，再预览并调整片段，最后批量剪辑。页面默认使用“分享片段”模式，倾向于 60-180 秒、有铺垫和结论的完整观点单元；也可以切到“关键词短切”。剪辑完成后会在结果区生成每条短视频的标题和简介，输出文件默认放在 `output/web_jobs/`。

## 适合的字幕格式

推荐：

- `.srt`
- `.vtt`

不推荐第一版直接用纯文本逐字稿，因为没有时间戳，无法准确定位视频片段。

## 生成给 Claude/Codex 的挑选提示词

如果你想让 Claude/Codex 更细地挑选高亮，可以先导出完整带时间戳文本：

```bash
python3 scripts/zoom_clipper.py transcript \
  --subtitles input/meeting.srt \
  --out output/transcript.md
```

然后把 `output/transcript.md` 给 Claude/Codex，让它按你想要的风格输出片段清单，再填回 `clip_plan.json`。

## 常见参数

生成分享片段候选：

```bash
python3 scripts/zoom_clipper.py plan \
  --subtitles input/meeting.srt \
  --mode share \
  --min-duration 60 \
  --max-duration 180 \
  --recap output/recap.md \
  --top 10
```

生成关键词短切候选：

```bash
python3 scripts/zoom_clipper.py plan \
  --subtitles input/meeting.srt \
  --mode keyword \
  --keywords "重点,关键,痛点,结论,风险,机会,下一步" \
  --min-duration 20 \
  --max-duration 90 \
  --before 2 \
  --after 2 \
  --top 10
```

剪辑时给每段前后多留一点余量：

```bash
python3 scripts/zoom_clipper.py cut \
  --video input/meeting.mp4 \
  --plan output/clip_plan.json \
  --handle-before 1.5 \
  --handle-after 1.5
```

如果字幕时间整体偏移，可以加 `--offset`，单位是秒：

```bash
python3 scripts/zoom_clipper.py cut \
  --video input/meeting.mp4 \
  --plan output/clip_plan.json \
  --offset 1.2
```

## 目录结构

```text
.
├── AGENTS.md
├── docs/
│   └── workflow.md
├── examples/
│   ├── clip_plan.example.json
│   └── sample.srt
├── input/
├── output/
├── scripts/
│   └── zoom_clipper.py
├── src/
│   └── zoom_highlight_cutter/
│       ├── ffmpeg.py
│       ├── highlights.py
│       └── subtitles.py
└── tests/
```

## 验证

```bash
python3 -m unittest discover -s tests
python3 scripts/zoom_clipper.py plan --subtitles examples/sample.srt --out output/sample_clip_plan.json --review output/sample_review.md
```

## 下一步可以加的能力

- 接 OpenAI/Claude API，让模型直接挑选高亮片段
- 自动生成短视频标题、简介、社媒文案
- 接入模型 API，让标题、简介和片段挑选更像人工编辑
- 自动烧录字幕
- 输出竖屏 9:16 版本
- Zoom 云录制自动下载
- 多人说话人识别和按嘉宾筛选
