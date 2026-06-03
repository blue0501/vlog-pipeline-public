# AI History Video Pipeline — Architecture & Workflow

> Auto-generated from codebase as of 2026-04-05

---

## Overview

Fully automated production pipeline for short history videos (45s, 3 acts x 15s).
Images and videos generated via Dreamina (Seedance 2.0), narration embedded in video prompt, final merge with FFmpeg.

**Platforms:** Douyin (Chinese) / TikTok (English)
**Styles:** Chibi (Q版动漫) · Epic (史诗电影) · Mythic (国风玄幻) · Ink (水墨动画)

---

## Pipeline Flow

```mermaid
flowchart TD
    A["pipeline.py<br/>--style chibi --lang cn"] --> B["Researcher<br/>load stories + generate outlines"]
    B --> C["RelayProducer.produce()"]

    C --> D["Act Loop (3 acts)"]

    D --> E["generate_act_script()<br/>LLM writes per-act script"]
    E --> F["FrameGenerator<br/>image relay: img→img→img"]
    F --> G["submit video<br/>Dreamina multimodal2video"]
    G --> H["poll result + download clip"]
    H --> I{more acts?}
    I -->|yes| D
    I -->|no| J["FFmpeg concat<br/>clip_1 + clip_2 + clip_3"]
    J --> K["Telegram notify<br/>send final video to Blue"]

    style A fill:#1e293b,stroke:#6366f1,color:#e2e8f0
    style B fill:#1e293b,stroke:#22d3ee,color:#e2e8f0
    style E fill:#1e293b,stroke:#22d3ee,color:#e2e8f0
    style F fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style G fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style J fill:#1e293b,stroke:#10b981,color:#e2e8f0
    style K fill:#1e293b,stroke:#10b981,color:#e2e8f0
```

---

## Act Script Generation (Detail)

```mermaid
flowchart LR
    subgraph "Per-Act Context Chain"
        A1["Act 1 script<br/>prev_ending: (开篇)<br/>prev_narration: (无)"]
        A1 -->|ending_state + narration_cn| A2["Act 2 script<br/>prev_ending: act1 ending<br/>prev_narration: act1 旁白"]
        A2 -->|ending_state + narration_cn| A3["Act 3 script<br/>prev_ending: act2 ending<br/>prev_narration: act2 旁白"]
    end

    style A1 fill:#1e293b,stroke:#6366f1,color:#e2e8f0
    style A2 fill:#1e293b,stroke:#6366f1,color:#e2e8f0
    style A3 fill:#1e293b,stroke:#6366f1,color:#e2e8f0
```

Each act script outputs:

| Field | Description |
|-------|-------------|
| `scene_desc_cn` | Vivid scene description for video |
| `video_prompt_cn` | Video generation prompt (motion, effects, camera) |
| `audio_desc` | Ambient + music description |
| `narration_cn` | Chinese voiceover (60-80 chars) |
| `narration_en` | English voiceover (40-60 words) |
| `ending_state` | Scene state for next act continuity |
| `frame_prompts[]` | 3 keyframe image prompts |

---

## Image Relay

```mermaid
flowchart LR
    P1["frame_prompt_1"] --> T2I["text2image"] --> IMG1["frame1.png"]
    IMG1 --> I2I1["image2image"] --> IMG2["frame2.png"]
    IMG2 --> I2I2["image2image"] --> IMG3["frame3.png"]

    style T2I fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style I2I1 fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style I2I2 fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
```

- First frame: `text2image` (no reference)
- Subsequent frames: `image2image` (previous frame as reference)
- ~3 credits/image, instant generation
- FrameReviewer scores each frame (MiniMax vision)

---

## Video Relay

```mermaid
flowchart LR
    subgraph "Act 1"
        F1["frames 1-3"] --> V1["multimodal2video<br/>15s clip_1.mp4"]
    end
    subgraph "Act 2"
        V1 -->|"tail frame<br/>as @Image1"| F2["frames 4-6"]
        F2 --> V2["multimodal2video<br/>15s clip_2.mp4"]
    end
    subgraph "Act 3"
        V2 -->|"tail frame<br/>as @Image1"| F3["frames 7-9"]
        F3 --> V3["multimodal2video<br/>15s clip_3.mp4"]
    end

    V3 --> FF["FFmpeg concat → 45s final.mp4"]

    style V1 fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style V2 fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style V3 fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style FF fill:#1e293b,stroke:#10b981,color:#e2e8f0
```

**Continuity strategy:** Extract last frame of previous clip → pass as first `@Image` to next act.
No video reference passed (avoids Dreamina content review issues).

---

## Video Prompt Structure (PromptBuilder)

```
@Image1 作为首帧，承接上一段画面。     ← tail frame (act 2+)
@Image2 作为开场画面，建立场景氛围。   ← keyframe 1
@Image3 作为场景过渡画面。             ← keyframe 2
@Image4 作为本段高潮画面。             ← keyframe 3

[scene_desc_cn — vivid scene description]

[video_prompt_cn — motion/effects/camera]

[audio_desc — ambient + music]

旁白（年轻活泼的男声旁白，语气轻快有趣）：[narration_cn]
```

Voice hint is auto-selected by **style + language**:

| Style | Chinese | English |
|-------|---------|---------|
| Chibi | YunxiNeural (活泼男声) | GuyNeural (energetic) |
| Epic / Mythic / Ink | YunjianNeural (低沉男声) | RyanNeural (BBC style) |

---

## Story Sources

```mermaid
flowchart TD
    subgraph "app/stories/*.json"
        S1["01_创世神话 (6 stories)"]
        S2["02_上古战争 (4 stories)"]
        S3["03_英雄传说 (6 stories)"]
        S4["04_奇兽异闻 (5 stories)"]
        S5["10_史前时期 (3 stories)"]
        S6["11_夏商周 ..."]
    end

    S1 & S2 & S3 & S4 & S5 & S6 --> R["Researcher.load_all_stories()"]
    R --> F["filter out produced titles"]
    F --> O["generate_outlines()"]

    style R fill:#1e293b,stroke:#22d3ee,color:#e2e8f0
```

Story JSON fields:

```json
{
  "story": "山顶洞人·最早的爱美之心",
  "era": "史前时期·约3万年前",
  "characters": ["元谋人", "北京人", "山顶洞人"],
  "source": { "textbook": "七年级上册", "unit": 1, "lesson": 1 },
  "knowledge_points": ["考点1", "考点2"],
  "hook": "前3秒抓眼文案",
  "act1_summary": "...",
  "act2_summary": "...",
  "act3_summary": "..."
}
```

---

## Error Recovery

```mermaid
flowchart TD
    FAIL["Video generation failed"] --> CLS["_retry_strategy()"]
    CLS --> MAT{material error?}
    MAT -->|yes| RA["regen_all:<br/>clear cache → new script → new frames"]
    MAT -->|no| PRM{prompt error?}
    PRM -->|yes| RP["regen_prompt:<br/>delete script cache → new script"]
    PRM -->|no| RT["retry: wait and resubmit"]

    style FAIL fill:#1e293b,stroke:#ef4444,color:#e2e8f0
    style RA fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style RP fill:#1e293b,stroke:#f59e0b,color:#e2e8f0
    style RT fill:#1e293b,stroke:#6366f1,color:#e2e8f0
```

- Frame prompt softening: LLM rewrites prompt to be content-safe on retry
- Per-act caching: script + frames + clips independently cached, resume from any point

---

## Directory Structure

```
app/
├── pipeline.py                 # Entry: --style --lang --dry-run --story --resume
├── config.py                   # Env vars, paths, tokens
├── core/
│   ├── researcher.py           # Story loading + LLM script generation
│   ├── generator.py            # Image relay (text2image → image2image chain)
│   ├── prompt_builder.py       # Build structured video prompt (@Image + voice)
│   ├── relay.py                # Video relay + FFmpeg concat
│   ├── dreamina_client.py      # Dreamina CLI wrapper
│   ├── reviewer.py             # Frame quality scoring (MiniMax)
│   ├── polling.py              # Async poll for generation results
│   ├── recovery.py             # Resume pending tasks on restart
│   ├── state.py                # Real-time pipeline state (JSON)
│   ├── llm_client.py           # LLM abstraction (ZAI / Volcengine)
│   ├── notifier.py             # Telegram notifications
│   └── logger.py               # Episode logging (JSONL)
├── prompts/
│   ├── __init__.py             # Style enum + prompt registry
│   ├── chibi.py                # Q版3D anime prompts
│   ├── epic.py                 # Cinematic epic prompts
│   ├── mythic.py               # Eastern concept art prompts
│   └── ink.py                  # Chinese ink painting prompts
├── stories/                    # Story JSON files (source material)
├── dashboard/
│   ├── app.py                  # FastAPI dashboard server
│   ├── scheduler.py            # Cron job scheduler
│   └── static/index.html       # Web UI
├── resources/
│   └── textbooks/history/      # Downloaded textbook PDFs (gitignored)
└── data/                       # Runtime data (gitignored)
    ├── YYYY-MM-DD/
    │   ├── frames/ep_xxx/      # Keyframe PNGs + act scripts
    │   ├── clips/ep_xxx/       # Per-act MP4 clips
    │   └── output/             # Final merged videos
    └── logs/
        ├── pipeline.log
        ├── episodes.jsonl
        └── era_progress.json
```

---

## CLI Usage

```bash
# Basic run (1 episode, chibi style, Chinese narration)
python pipeline.py 1 --style chibi

# English narration
python pipeline.py 1 --style epic --lang en

# Dry run (scripts + frames only, no video)
python pipeline.py 1 --style mythic --dry-run

# Specific story
python pipeline.py 1 --style chibi --story "山顶洞人·最早的爱美之心"

# Resume from previous date
python pipeline.py 1 --style epic --resume 2026-04-03

# Custom LLM
python pipeline.py 1 --style epic --provider volcengine --model deepseek-v3.2
```

---

## Dashboard

Web UI at `http://localhost:8000` (FastAPI + vanilla JS).

**Controls:** Style, Provider, Model, Video Model, Language → Run / Dry Run / Stop / Resume
**Views:** Pipeline state, episode history, media browser (frames/clips/output), logs, cron jobs, story library

---

## Credits Estimate

| Item | Per Episode | Credits |
|------|------------|---------|
| Keyframes (3 acts x 3 frames) | 9 images | ~27 |
| Rework (~30%) | 3 images | ~9 |
| Video generation (3 x 15s) | 3 clips | ~150 |
| **Total per episode** | | **~186** |
| **Daily (3 episodes)** | | **~558** |

---

_Blue x Claude · 2026-04-05_
