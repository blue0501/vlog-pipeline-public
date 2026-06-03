"""
MiroFish 推演 → 短视频 驱动器

输入:
  1. MiroFish export JSON (Agent对话原始数据)
  2. manifest.json (剧本清单: 每集的 hook/旁白/配图定义)
  3. [可选] 录屏视频片段

输出:
  每集一个目录，包含:
  - 4张配图 PNG (AI对话卡片 + 水墨场景)
  - TTS 旁白音频
  - 最终视频 (图片轮播 Ken Burns + TTS)

用法:
  python -m mirofish.driver manifest.json [--dry-run] [--no-video]
"""

import json
import os
import subprocess
import sys
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from datetime import datetime

# ── 路径设置 ────────────────────────────────────────────────
APP_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP_DIR))

from core.log import log
from core.tts import generate_narration, get_duration
from mirofish.card_renderer import (
    render_debate_card,
    render_cover,
)

# ink style base prompt — 注入每个水墨场景
INK_STYLE_PREFIX = (
    "Traditional Chinese ink wash painting, shuimo hua, "
    "black ink on rice paper, minimalist brushstrokes, "
    "vast empty space, misty atmosphere, Song dynasty painting style, "
    "no text no watermark. Scene: "
)


# ── 数据加载 ────────────────────────────────────────────────

def load_simulation(json_path: str) -> dict:
    """加载 MiroFish 标准 export JSON (由 MCP sim_export 生成)

    标准格式:
      {
        "simulation_id": "sim_xxx",
        "agent_names": {"0": "曹操", "1": "刘备", ...},
        "posts": [
          {"post_id": 1, "platform": "twitter", "name": "曹操",
           "content": "...", "round": 0,
           "comments": [{"name": "刘备", "content": "..."}]}
        ]
      }
    """
    with open(json_path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    agent_by_id = {int(k): v for k, v in raw.get("agent_names", {}).items()}
    posts = raw.get("posts", [])

    return {
        "simulation_id": raw.get("simulation_id", "unknown"),
        "agents": agent_by_id,
        "posts": posts,
        "posts_by_id": {(p["platform"], p["post_id"]): p for p in posts},
    }


def load_manifest(manifest_path: str) -> dict:
    with open(manifest_path, "r", encoding="utf-8") as f:
        return json.load(f)


# ── 帧生成 ──────────────────────────────────────────────────

def _generate_debate_frame(
    sim_data: dict,
    frame_def: dict,
    output_png: Path,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    """生成 AI 对话卡片帧 (Pillow 直出 PNG)

    优先从推演数据 (sim_data) 取帖子；
    如果没有推演数据，从 slide 的 card_content/card_comments 字段构造帖子。
    """
    posts = []

    # 方式1: 从推演数据按 post_ids 查找
    post_ids = frame_def.get("post_ids", [])
    posts_by_id = sim_data.get("posts_by_id", {})
    for pid in post_ids:
        for platform in ("reddit", "twitter"):
            key = (platform, pid)
            if key in posts_by_id:
                posts.append(posts_by_id[key])
                break
        else:
            keyword = frame_def.get("keyword", "")
            if keyword:
                for p in sim_data.get("posts", []):
                    if keyword in p.get("content", ""):
                        posts.append(p)
                        break

    if not posts and sim_data.get("posts"):
        posts = sim_data["posts"][:3]

    # 清除 [emotion] 标记（只给 TTS 用，卡片不显示）
    import re as _re
    def _clean_emotion(text: str) -> str:
        return _re.sub(r'\[\w+\]', '', text).strip() if text else text

    # 方式2: 没有推演数据时，从 manifest slide 字段构造
    if not posts:
        card_content = _clean_emotion(frame_def.get("card_content", ""))
        card_author = frame_def.get("card_author", "")
        card_comments = frame_def.get("card_comments", [])

        if card_content:
            post = {
                "name": card_author or "旁白",
                "content": card_content,
                "comments": [
                    {"name": c.get("name", ""), "content": _clean_emotion(c.get("content", ""))}
                    for c in card_comments if isinstance(c, dict)
                ] if card_comments else [],
            }
            posts = [post]
        else:
            # 最后兜底：从 narration 提取引号对话
            narr = _clean_emotion(frame_def.get("narration", ""))
            quotes = _re.findall(r'[""「](.+?)[""」]', narr)
            agents = frame_def.get("highlight_agents", ["角色"])
            if quotes:
                posts = [{
                    "name": agents[0] if agents else "角色",
                    "content": quotes[0][:200],
                    "comments": [
                        {"name": agents[min(i+1, len(agents)-1)], "content": q[:100]}
                        for i, q in enumerate(quotes[1:3])
                    ],
                }]
            else:
                # 用 narration 前100字
                posts = [{"name": "旁白", "content": narr[:200], "comments": []}]

    title = _clean_emotion(frame_def.get("card_title", "AI 推演"))
    subtitle = _clean_emotion(frame_def.get("card_subtitle", "平行宇宙推演中..."))

    render_debate_card(
        posts=posts,
        title=title,
        subtitle=subtitle,
        width=width,
        height=height,
        output_path=str(output_png),
    )
    log("MIROFISH", f"debate card → {output_png.name}")
    return output_png



def _soften_prompt(prompt: str) -> str:
    """软化 prompt，去掉可能触发审核的关键词"""
    removals = ["血", "杀", "死", "战争", "燃烧", "火烧", "尸", "刀", "剑", "兵器"]
    for word in removals:
        prompt = prompt.replace(word, "")
    return prompt + "，画面柔和优美，意境悠远"


def _generate_ink_frame(
    frame_def: dict,
    output_png: Path,
    ep_id: str,
    ratio: str = "9:16",
    max_retries: int = 3,
    **kwargs,
) -> Path:
    """
    水墨场景帧 — MiniMax image-01 同步生成 + 重试 + 内容审核软化
    """
    # 已存在就直接用
    if output_png.exists() and output_png.stat().st_size > 0:
        log("MIROFISH", f"ink cached: {output_png.name}")
        return output_png

    api_key = os.environ.get("MINIMAX_API_KEY", "")
    if not api_key:
        log("MIROFISH", "MINIMAX_API_KEY not set, cannot generate ink_scene")
        return None

    prompt = frame_def.get("prompt", "水墨山水")
    aspect = ratio.replace(":", ":")
    current_prompt = f"{INK_STYLE_PREFIX}{prompt}"

    for attempt in range(1, max_retries + 1):
        try:
            r = requests.post(
                "https://api.minimax.io/v1/image_generation",
                headers={"Authorization": f"Bearer {api_key}",
                         "Content-Type": "application/json"},
                json={
                    "model": "image-01",
                    "prompt": current_prompt[:1500],
                    "aspect_ratio": aspect,
                    "response_format": "url",
                    "n": 1,
                },
                timeout=120,
            )
            data = r.json()
            status = data.get("base_resp", {}).get("status_code")

            if status != 0:
                msg = data.get("base_resp", {}).get("status_msg", "unknown")
                if "content" in msg.lower() or "moderation" in msg.lower():
                    log("MIROFISH", f"ink moderation fail ({attempt}/{max_retries}), softening")
                    current_prompt = f"{INK_STYLE_PREFIX}{_soften_prompt(prompt)}"
                else:
                    log("MIROFISH", f"ink failed ({attempt}/{max_retries}): {msg}")
                continue

            urls = data.get("data", {}).get("image_urls", [])
            if urls:
                img_resp = requests.get(urls[0], timeout=60)
                output_png.parent.mkdir(parents=True, exist_ok=True)
                output_png.write_bytes(img_resp.content)
                log("MIROFISH", f"ink → {output_png.name} | {prompt[:40]}")
                return output_png

            log("MIROFISH", f"ink: no image URL ({attempt}/{max_retries})")
        except Exception as e:
            log("MIROFISH", f"ink error ({attempt}/{max_retries}): {e}")
            import time; time.sleep(3)

    log("MIROFISH", f"ink: all {max_retries} attempts failed for {output_png.name}")
    return None

    # 没生成成功，返回 None（主循环会沿用前一张图）
    return None




# ── TTS ─────────────────────────────────────────────────────

def _parse_emotion_segments(text: str, base_voice: str) -> list[dict]:
    """解析带情感标记的文本，返回 [{text, voice}, ...]。

    输入: "[neutral]曹操站起，[angry]好一个孙策！[sad]这一刻没人敢说话。"
    输出: [
      {"text": "曹操站起，", "voice": "minimax:audiobook_male_1:neutral:0"},
      {"text": "好一个孙策！", "voice": "minimax:audiobook_male_1:angry:0"},
      {"text": "这一刻没人敢说话。", "voice": "minimax:audiobook_male_1:sad:0"},
    ]
    """
    import re
    # 提取 base voice 的 voice_id 部分 (如 audiobook_male_1)
    voice_id = "audiobook_male_1"
    if "minimax:" in base_voice:
        parts = base_voice.split(":")
        if len(parts) >= 2:
            voice_id = parts[1]

    VALID_EMOTIONS = {"neutral", "happy", "sad", "angry", "surprised", "fearful", "disgusted"}
    EMOTION_MAP = {
        "laughing": "happy", "excited": "happy", "smug": "happy", "triumphant": "happy",
        "hopeful": "happy", "joyful": "happy", "proud": "happy",
        "furious": "angry", "fierce": "angry", "stern": "angry", "defiant": "angry",
        "menacing": "angry", "cold": "angry", "resentful": "angry",
        "desperate": "fearful", "anxious": "fearful", "worried": "fearful",
        "suspicious": "fearful", "tense": "fearful", "nervous": "fearful",
        "shocked": "surprised", "stunned": "surprised",
        "crying": "sad", "sorrowful": "sad", "bitter": "sad", "resigned": "sad",
        "weary": "sad", "pensive": "sad", "grave": "sad", "regretful": "sad",
        "mocking": "disgusted", "scornful": "disgusted", "contemptuous": "disgusted",
        "calm": "neutral", "serious": "neutral", "confident": "neutral",
        "determined": "neutral", "calculating": "neutral", "commanding": "neutral",
        "thinking": "neutral", "solemn": "neutral", "formal": "neutral",
    }

    # 将非法 emotion 标记映射为合法标记（保留情感意图）
    def _map_tag(m):
        tag = m.group(1)
        mapped = EMOTION_MAP.get(tag)
        return f"[{mapped}]" if mapped else ""
    text = re.sub(r'\[(\w+)\]', lambda m: m.group() if m.group(1) in VALID_EMOTIONS else _map_tag(m), text)

    segments = []
    # 按 [emotion] 标记分割
    pattern = r'\[(neutral|happy|sad|angry|surprised|fearful|disgusted)\]'
    parts = re.split(pattern, text)

    current_emotion = "neutral"
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if part in VALID_EMOTIONS:
            current_emotion = part
        else:
            segments.append({
                "text": part,
                "voice": f"minimax:{voice_id}:{current_emotion}:0",
            })

    # 没有标记的话，整段用 base_voice
    if not segments:
        segments = [{"text": text, "voice": base_voice}]

    return segments


def generate_episode_tts(
    narration_parts: list[dict],
    output_dir: Path,
    voice: str = "zh-CN-YunjianNeural",
) -> list[Path]:
    """
    为一集的所有旁白片段生成 TTS

    narration_parts: [{"id": "slide_0", "text": "...", "voice": "minimax:...(可选)"}]
    支持 [emotion] 标记的情感切换：自动分段生成不同情感的 TTS 再拼接
    """
    from core.tts import concat_audio

    audio_files = []
    for part in narration_parts:
        part_voice = part.get("voice", voice)
        out = output_dir / f"narration_{part['id']}.mp3"
        if out.exists() and out.stat().st_size > 0:
            log("MIROFISH", f"TTS cached: {out.name}")
            audio_files.append(out)
            continue

        text = part["text"]

        # 解析情感标记并分段生成 TTS
        if "[" in text and "]" in text:
            segments = _parse_emotion_segments(text, part_voice)
        else:
            segments = [{"text": text, "voice": part_voice}]

        if len(segments) > 1:
            # 多段情感：分别生成再拼接
            seg_files = []
            for si, seg in enumerate(segments):
                seg_out = output_dir / f"narration_{part['id']}_seg{si}.mp3"
                result = generate_narration(
                    text=seg["text"],
                    voice=seg["voice"],
                    output=seg_out,
                    max_duration=None,
                )
                if result:
                    seg_files.append(result)
                else:
                    log("MIROFISH", f"TTS seg {si} failed for {part['id']}")

            if seg_files:
                concat_audio(seg_files, out)
                # 清理分段音频文件
                for sf in seg_files:
                    sf.unlink(missing_ok=True)
                audio_files.append(out)
                log("MIROFISH", f"TTS multi-emotion: {out.name} ({len(seg_files)} segments)")
                continue

        # 单段：用 segments[0] 的干净文本和 voice（标记已被消费）
        seg = segments[0] if segments else {"text": text, "voice": part_voice}
        result = generate_narration(
            text=seg["text"],
            voice=seg["voice"],
            output=out,
            max_duration=None,
        )
        if result:
            audio_files.append(result)
        else:
            log("MIROFISH", f"TTS failed for {part['id']}")
    return audio_files


# ── FFmpeg 视频合成 ──────────────────────────────────────────

def _zoom_in_clip(image: Path, duration: float, output: Path,
                  fps: int = 30) -> Path:
    """
    缓慢推近（zoom in）— 从全图慢慢推到右下局部
    用 resize(box=float) 实现亚像素精度，零抖动
    """
    from PIL import Image as PILImage

    out_w, out_h = 1080, 1920
    total_frames = int(duration * fps)
    img = PILImage.open(str(image)).convert("RGB")
    src_w, src_h = img.size

    # t=0: 全图 (zoom=1.0)
    # t=1: 推近到右下偏中 (zoom=1.15)
    zoom_start = 1.0
    zoom_end = 1.15

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{out_w}x{out_h}", "-r", str(fps),
        "-i", "pipe:0",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-r", str(fps),
        str(output),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    for frame_i in range(total_frames):
        t = frame_i / max(total_frames - 1, 1)
        t_ease = t * t * (3 - 2 * t)  # ease-in-out
        zoom = zoom_start + (zoom_end - zoom_start) * t_ease

        # 可见区域 (float — 亚像素精度)
        crop_w = src_w / zoom
        crop_h = src_h / zoom

        # 始终居中推近
        left = (src_w - crop_w) / 2
        top = (src_h - crop_h) / 2

        # resize(box=float) — Pillow 内部做亚像素插值，零抖动
        frame = img.resize((out_w, out_h), PILImage.LANCZOS,
                           box=(left, top, left + crop_w, top + crop_h))
        proc.stdin.write(frame.tobytes())

    proc.stdin.close()
    proc.wait()
    return output


def _crossfade_concat(clips: list[Path], output: Path,
                      xfade_dur: float = 0.5) -> Path:
    """多个视频片段交叉淡入淡出拼接"""
    if len(clips) == 1:
        import shutil
        shutil.copy(clips[0], output)
        return output

    # 构建 ffmpeg xfade filter chain
    inputs = []
    for c in clips:
        inputs.extend(["-i", str(c)])

    # xfade chain: [0][1]xfade → [v01]; [v01][2]xfade → [v012]; ...
    filters = []
    prev = "[0:v]"
    for i in range(1, len(clips)):
        out_label = f"[v{i}]"
        offset = sum(
            get_duration(clips[j]) for j in range(i)
        ) - xfade_dur * i
        offset = max(0, offset)
        filters.append(
            f"{prev}[{i}:v]xfade=transition=fade:duration={xfade_dur}:offset={offset:.2f}{out_label}"
        )
        prev = out_label

    cmd = (
        ["ffmpeg", "-y"] + inputs +
        ["-filter_complex", ";".join(filters),
         "-map", prev,
         "-c:v", "libx264", "-pix_fmt", "yuv420p",
         str(output)]
    )
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode != 0:
        # fallback: simple concat
        log("MIROFISH", "xfade failed, using simple concat")
        list_file = output.with_suffix(".txt")
        with open(list_file, "w") as f:
            for c in clips:
                f.write(f"file '{c}'\n")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0",
             "-i", str(list_file), "-c", "copy", str(output)],
            capture_output=True, check=True,
        )
    return output


def _merge_slide_srts(audio_files: list[Path], ep_dir: Path, time_offset: float = 0) -> Path | None:
    """合并各 slide 的 SRT 字幕为一个完整 SRT，加上时间偏移。

    每个 narration_slide_X.mp3 旁边如果有 narration_slide_X.srt，
    就把它们按顺序拼接，时间戳累加。
    """
    srt_files = []
    for audio in audio_files:
        srt = audio.with_suffix(".srt")
        if srt.exists():
            srt_files.append(srt)

    if not srt_files:
        return None

    merged = ep_dir / "_subtitles.srt"
    idx = 1
    current_offset_ms = int(time_offset * 1000)  # 封面时长偏移

    with open(merged, "w", encoding="utf-8") as out:
        for si, srt_file in enumerate(srt_files):
            # 获取对应音频时长，用于计算下一段偏移
            audio = srt_file.with_suffix(".mp3")
            audio_dur_ms = int(get_duration(audio) * 1000) if audio.exists() else 5000

            with open(srt_file, "r", encoding="utf-8") as f:
                content = f.read().strip()

            for block in content.split("\n\n"):
                lines = block.strip().split("\n")
                if len(lines) < 3:
                    continue
                # 解析时间行: 00:00:01,500 --> 00:00:03,200
                time_line = lines[1]
                text = "\n".join(lines[2:])
                try:
                    start_str, end_str = time_line.split(" --> ")
                    start_ms = _srt_to_ms(start_str.strip()) + current_offset_ms
                    end_ms = _srt_to_ms(end_str.strip()) + current_offset_ms
                    out.write(f"{idx}\n")
                    out.write(f"{_ms_to_srt_time(start_ms)} --> {_ms_to_srt_time(end_ms)}\n")
                    out.write(f"{text}\n\n")
                    idx += 1
                except:
                    continue

            current_offset_ms += audio_dur_ms

    return merged if idx > 1 else None


def _srt_to_ms(time_str: str) -> int:
    """SRT 时间 HH:MM:SS,mmm → 毫秒"""
    parts = time_str.replace(",", ":").split(":")
    h, m, s, ms = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
    return h * 3600000 + m * 60000 + s * 1000 + ms


def _ms_to_srt_time(ms: int) -> str:
    """毫秒 → SRT 时间 HH:MM:SS,mmm"""
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    rem = ms % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{rem:03d}"


def _generate_theme_song(manifest: dict, output: Path) -> Path | None:
    """用 MiniMax 生成系列主题曲。已存在则跳过。"""
    if output.exists() and output.stat().st_size > 1000:
        log("MIROFISH", f"theme song exists, skip generation: {output.name}")
        return output

    try:
        scripts_dir = APP_DIR.parent / "scripts"
        sys.path.insert(0, str(scripts_dir))
        from gen_theme_song import generate_lyrics, generate_song

        series = manifest.get("series", "")
        characters = manifest.get("characters", [])
        # 从 episodes 角色推断（如 manifest 没 characters 字段）
        if not characters:
            found = set()
            for ep in manifest.get("episodes", [])[:5]:
                for slide in ep.get("slides", []):
                    author = slide.get("card_author", "").strip()
                    if author and author != "旁白" and len(author) <= 4:
                        found.add(author)
            characters = list(found)[:8]

        pseudo_outline = {"series": series, "characters": characters}

        # 找 bible.md: 优先 output 同级目录
        bible = ""
        bible_candidates = [output.parent / "bible.md", output.parent.parent / "bible.md"]
        for bp in bible_candidates:
            if bp.exists():
                bible = bp.read_text(encoding="utf-8")
                log("MIROFISH", f"theme song using bible: {bp.name}")
                break

        log("MIROFISH", f"generating theme song for: {series}")
        lyrics, style = generate_lyrics(pseudo_outline, bible)
        generate_song(lyrics, style, output)
        # 保存歌词供 MV 合成使用
        lyrics_path = output.with_suffix(".txt")
        lyrics_path.write_text(lyrics, encoding="utf-8")
        log("MIROFISH", f"theme song ready: {output.name}")
        return output
    except Exception as e:
        log("MIROFISH", f"theme song generation failed: {e}")
        return None


def _compose_theme_mv(
    theme_mp3: Path,
    lyrics_txt: Path,  # 保留参数兼容性，已不再使用（无字幕）
    image: Path,
    output_mv: Path,
    width: int = 1920,
    height: int = 1080,
) -> Path | None:
    """用角色图 + 歌曲合成横屏 MV（呼吸缩放 + 粒子效果，无字幕）。"""
    if output_mv.exists() and output_mv.stat().st_size > 10000:
        log("MIROFISH", f"theme MV exists, skip: {output_mv.name}")
        return output_mv

    try:
        scripts_dir = APP_DIR.parent / "scripts"
        sys.path.insert(0, str(scripts_dir))
        from gen_music_video import compose_music_video, get_duration as mv_get_duration

        duration = mv_get_duration(theme_mp3)
        log("MIROFISH", f"composing theme MV (image={image.name}, {duration:.1f}s)")
        compose_music_video(image, theme_mp3, None, output_mv, width, height)
        log("MIROFISH", f"theme MV ready: {output_mv.name}")
        return output_mv
    except Exception as e:
        log("MIROFISH", f"theme MV compose failed: {e}")
        return None


def _pick_first_episode_image(output_dir: Path, manifest: dict) -> Path | None:
    """挑 ep_01 的图作为主题曲 MV 背景：优先 cover.png，回退 slide_0.png。"""
    episodes = manifest.get("episodes", [])
    if not episodes:
        return None
    ep1_id = episodes[0].get("id", "")
    for name in ["cover.png", "slide_0.png", "slide_1.png"]:
        p = output_dir / ep1_id / name
        if p.exists() and p.stat().st_size > 1000:
            return p
    return None


def _generate_theme_portrait(manifest: dict, output: Path) -> Path | None:
    """用 MiniMax image-01 生成专属主题曲角色图（16:9 横图）。已存在则跳过。"""
    if output.exists() and output.stat().st_size > 1000:
        log("MIROFISH", f"theme portrait exists, skip: {output.name}")
        return output

    try:
        import os, requests
        api_key = os.environ.get("MINIMAX_API_KEY", "")
        if not api_key:
            # 从 .env 读
            for env_file in [APP_DIR / ".env", APP_DIR.parent / ".env"]:
                if env_file.exists():
                    for line in env_file.read_text().splitlines():
                        if line.startswith("MINIMAX_API_KEY="):
                            api_key = line.split("=", 1)[1].strip().strip('"')
                            break
                    if api_key:
                        break
        if not api_key:
            log("MIROFISH", "theme portrait: MINIMAX_API_KEY not found")
            return None

        series = manifest.get("series", "")
        characters = manifest.get("characters", [])
        main_char = characters[0] if characters else ""

        # 用 M2.7 生成专属角色英文描述（外貌 + 武器 + 标志）
        try:
            scripts_dir = APP_DIR.parent / "scripts"
            sys.path.insert(0, str(scripts_dir))
            from minimax_client import call_minimax
            desc_prompt = (
                f"用一句英文描述中国历史人物「{main_char}」的外观特征（朝代/武器/服饰/发型/标志性特点）。"
                f"例如吕布: 'Three Kingdoms general Lu Bu, wielding Sky-Piercing Halberd (fang tian hua ji), "
                f"red cape, golden phoenix crown, fierce warrior'。"
                f"只输出一句英文描述，不要任何中文或解释，不要 markdown。"
            )
            char_desc = call_minimax(desc_prompt, max_tokens=196608).strip().strip('"').strip("'")
            if not char_desc or "<think>" in char_desc or len(char_desc) < 20:
                char_desc = f"Chinese historical warrior {main_char}, ancient armor and weapon"
        except Exception as e:
            log("MIROFISH", f"theme portrait: M2.7 desc failed ({e}), using fallback")
            char_desc = f"Chinese historical warrior {main_char}, ancient armor and weapon"

        # 强制 anime 风格 + 帅气 + 无文字
        prompt = (
            f"anime illustration, manga style, cel shading, "
            f"handsome young male anime character, {char_desc}, "
            f"dynamic action pose, dramatic backlight, glowing aura, "
            f"horizontal 16:9 cinematic landscape composition, anime poster, "
            f"vibrant colors, sharp linework, japanese anime style art, "
            f"NOT photorealistic, NOT 3d render, NOT realistic, "
            f"absolutely NO TEXT, NO LETTERS, NO WATERMARK, NO LOGO, NO CAPTIONS, NO SIGNATURE"
        )
        log("MIROFISH", f"generating theme portrait: {main_char or series}")

        r = requests.post(
            "https://api.minimax.io/v1/image_generation",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "image-01",
                "prompt": prompt,
                "aspect_ratio": "16:9",
                "n": 1,
                "response_format": "url",
            },
            timeout=60,
        )
        data = r.json()
        urls = data.get("data", {}).get("image_urls", [])
        if not urls:
            log("MIROFISH", f"theme portrait: no image url returned: {data}")
            return None

        img_resp = requests.get(urls[0], timeout=30)
        if img_resp.status_code != 200:
            log("MIROFISH", f"theme portrait download failed: {img_resp.status_code}")
            return None
        output.write_bytes(img_resp.content)
        log("MIROFISH", f"theme portrait ready: {output.name} ({output.stat().st_size // 1024}KB)")
        return output
    except Exception as e:
        log("MIROFISH", f"theme portrait generation failed: {e}")
        return None


def _append_theme_song(video: Path, theme_mp3: Path):
    """在视频末尾拼接主题曲彩蛋（黑屏 + 歌曲音频）"""
    tmp_black = video.parent / "_theme_black.mp4"
    tmp_concat = video.parent / "_theme_concat.mp4"

    # 获取主题曲时长
    dur = get_duration(theme_mp3)

    # 生成黑屏 + 主题曲音频的视频片段
    subprocess.run([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c=black:s=1080x1920:d={dur}:r=30",
        "-i", str(theme_mp3),
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", str(tmp_black),
    ], capture_output=True, timeout=30)

    # 用 concat 拼接原视频 + 彩蛋
    concat_list = video.parent / "_theme_list.txt"
    concat_list.write_text(f"file '{video.resolve()}'\nfile '{tmp_black.resolve()}'", encoding="utf-8")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(concat_list),
        "-c", "copy", str(tmp_concat),
    ], capture_output=True, timeout=60)

    # 替换原视频
    if tmp_concat.exists() and tmp_concat.stat().st_size > 0:
        video.unlink()
        tmp_concat.rename(video)
        log("MIROFISH", f"theme song appended to {video.name} (+{dur:.1f}s)")

    # 清理
    tmp_black.unlink(missing_ok=True)
    concat_list.unlink(missing_ok=True)


def compose_episode_video(
    frames: list[Path],
    audio_files: list[Path],
    output: Path,
    xfade_dur: float = 0.5,
    narrations: list[str] = None,
    cover_png: Path = None,
    cover_dur: float = 0.5,
) -> Path:
    """
    图片轮播 + TTS + 字幕 + 封面 → 最终视频

    每张图片的时长 = 对应旁白音频的时长
    Ken Burns 效果交替推拉
    """
    output.parent.mkdir(parents=True, exist_ok=True)

    n = len(frames)
    tail_pad = 1.0
    xfade_pad = xfade_dur if n > 1 else 0

    clips = []

    # 封面片段（无音频，纯静态）
    if cover_png and cover_png.exists():
        cover_clip = output.parent / "_clip_cover.mp4"
        _zoom_in_clip(cover_png, cover_dur, cover_clip)
        clips.append(cover_clip)
        log("MIROFISH", f"cover: {cover_png.name} ({cover_dur:.1f}s)")

    # 内容片段
    for i, (frame, audio) in enumerate(zip(frames, audio_files)):
        dur = get_duration(audio) + xfade_pad + tail_pad
        clip = output.parent / f"_clip_{i}.mp4"
        _zoom_in_clip(frame, dur, clip)
        clips.append(clip)

        log("MIROFISH", f"clip {i}: {frame.name} ({dur:.1f}s)")

    # 拼接所有片段
    video_only = output.parent / "_video_only.mp4"
    _crossfade_concat(clips, video_only, xfade_dur)

    # 合并音频（封面无音频，加静音填充）
    from core.tts import concat_audio
    audio_merged = output.parent / "_audio_merged.mp3"
    if cover_png and cover_png.exists():
        # 生成封面时长的静音
        silence = output.parent / "_silence.mp3"
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"anullsrc=r=32000:cl=mono",
            "-t", str(cover_dur),
            "-c:a", "libmp3lame", "-q:a", "9",
            str(silence),
        ], capture_output=True)
        concat_audio([silence] + list(audio_files), audio_merged)
        silence.unlink(missing_ok=True)
    else:
        concat_audio(audio_files, audio_merged)

    # 字幕暂时禁用：MiniMax 返回的分段不够精细，长句无法按语句换行
    # 合并视频 + 音频
    subprocess.run([
        "ffmpeg", "-y",
        "-i", str(video_only),
        "-i", str(audio_merged),
        "-c:v", "copy", "-c:a", "aac",
        "-shortest",
        "-movflags", "+faststart",
        str(output),
    ], capture_output=True, check=True)

    # 清理临时文件
    for c in clips:
        c.unlink(missing_ok=True)
    video_only.unlink(missing_ok=True)
    audio_merged.unlink(missing_ok=True)

    total_dur = get_duration(output)
    size_mb = output.stat().st_size / (1024 * 1024)
    log("MIROFISH", f"✓ {output.name} ({total_dur:.1f}s, {size_mb:.1f}MB)")
    return output


# FFmpeg 字幕路径（Windows 需要转义）
_FONT_PATH_FFMPEG = "C\\:/Windows/Fonts/msyh.ttc"
if not os.path.exists("C:/Windows/Fonts/msyh.ttc"):
    # Linux fallback
    _FONT_PATH_FFMPEG = "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"


def _whisper_timestamps(audio_path: Path) -> list[tuple[float, float]]:
    """用 faster-whisper 从音频获取分段时间戳 [(start, end), ...]。"""
    from faster_whisper import WhisperModel
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(audio_path), language="zh")
    return [(seg.start, seg.end) for seg in segments]


def _split_text_to_chunks(text: str, target_count: int) -> list[str]:
    """将文本按标点切分成 target_count 个片段，用原文简体中文。"""
    import re
    # 先按句号等大标点切
    parts = re.split(r'(?<=[。！？；\n])', text.strip())
    parts = [p.strip() for p in parts if p.strip()]

    # 如果段数不够，再按逗号切
    if len(parts) < target_count:
        expanded = []
        for p in parts:
            subs = re.split(r'(?<=[，、：])', p)
            expanded.extend(s.strip() for s in subs if s.strip())
        parts = expanded

    # 合并或拆分到接近 target_count
    if len(parts) <= target_count:
        return parts

    # 段数多于目标，合并相邻短段
    merged = []
    buf = ""
    chunk_size = len(parts) / target_count
    count = 0.0
    for p in parts:
        buf = (buf + p) if buf else p
        count += 1
        if count >= chunk_size and len(merged) < target_count - 1:
            merged.append(buf)
            buf = ""
            count = 0.0
    if buf:
        merged.append(buf)
    return merged if merged else [text.strip()]


def _whisper_srt(audio_path: Path, text: str, srt_path: Path):
    """Whisper 取时间戳 + manifest 原文 → SRT。"""
    timestamps = _whisper_timestamps(audio_path)

    if not timestamps:
        # Fallback: 单条字幕覆盖全时长
        dur = get_duration(audio_path)
        timestamps = [(0.0, dur)]

    chunks = _split_text_to_chunks(text, len(timestamps))

    with open(srt_path, "w", encoding="utf-8") as f:
        for i, (chunk, (start, end)) in enumerate(
            zip(chunks, timestamps), 1
        ):
            f.write(f"{i}\n")
            f.write(f"{_fmt_srt_time(start)} --> {_fmt_srt_time(end)}\n")
            f.write(f"{chunk}\n\n")

        # 如果文本段多于时间戳，把剩余的追加到最后一段
        if len(chunks) > len(timestamps):
            leftover = "".join(chunks[len(timestamps):])
            last_end = timestamps[-1][1]
            dur = get_duration(audio_path)
            f.write(f"{len(timestamps) + 1}\n")
            f.write(f"{_fmt_srt_time(last_end)} --> {_fmt_srt_time(dur)}\n")
            f.write(f"{leftover}\n\n")


def _fmt_srt_time(seconds: float) -> str:
    """秒数 -> SRT 时间格式 HH:MM:SS,mmm"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _burn_subtitle(input_mp4: Path, text: str, output_mp4: Path,
                   audio_path: Path = None):
    """用 Whisper 识别音频生成 SRT，再烧入视频底部。"""
    if not text or not text.strip():
        import shutil
        shutil.copy2(input_mp4, output_mp4)
        return

    srt_path = input_mp4.parent / f"{input_mp4.stem}.srt"

    # Whisper 取时间戳，用原文做字幕内容
    source = audio_path if audio_path and audio_path.exists() else input_mp4
    _whisper_srt(source, text, srt_path)

    # FFmpeg subtitles 滤镜烧入
    srt_ffmpeg = str(srt_path.resolve()).replace("\\", "/").replace(":", "\\:")
    vf = (
        f"subtitles='{srt_ffmpeg}':"
        f"force_style='FontName=Microsoft YaHei,"
        f"FontSize=12,PrimaryColour=&H00FFFFFF,"
        f"OutlineColour=&H00000000,Outline=1,"
        f"Alignment=2,MarginV=40'"
    )
    subprocess.run([
        "ffmpeg", "-y",
        "-i", str(input_mp4),
        "-vf", vf,
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        str(output_mp4),
    ], capture_output=True)

    srt_path.unlink(missing_ok=True)


# ── 状态追踪 ──────────────────────────────────────────────────

def _write_ep_state(ep_dir: Path, state_dict: dict):
    """Write per-episode state to ep_state.json (best-effort, never crashes pipeline)."""
    try:
        with open(ep_dir / "ep_state.json", "w", encoding="utf-8") as f:
            json.dump(state_dict, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _write_run_state(output_dir: Path, state_dict: dict):
    """Write global run state to run_state.json (best-effort)."""
    try:
        with open(output_dir / "run_state.json", "w", encoding="utf-8") as f:
            json.dump(state_dict, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ── 主驱动器 ────────────────────────────────────────────────

def produce_episode(
    sim_data: dict,
    episode: dict,
    output_dir: Path,
    voice: str = "zh-CN-YunjianNeural",
    ratio: str = "9:16",
    dry_run: bool = False,
    no_video: bool = False,
    **kwargs,
) -> dict:
    """
    生产一集视频

    episode manifest 格式:
    {
      "id": "ep_mf_zhuge_01",
      "title": "AI推演发现——诸葛亮根本拒绝不了刘备",
      "slides": [
        {
          "type": "debate_card|graph|ink_scene|screen_recording",
          "narration": "旁白文字...",
          ... type-specific fields
        },
        ...
      ]
    }
    """
    ep_id = episode["id"]
    title = episode.get("title", "")
    ep_dir = output_dir / ep_id
    ep_dir.mkdir(parents=True, exist_ok=True)

    w, h = (1080, 1920) if ratio == "9:16" else (1920, 1080)

    log("MIROFISH", f"=== Episode: {ep_id} - {title} ===")

    # ── State: generating_frames ──
    _write_ep_state(ep_dir, {
        "id": ep_id, "status": "generating_frames",
        "title": title, "started_at": datetime.utcnow().isoformat() + "Z",
    })

    try:
        slides = episode.get("slides", [])
        frames: list[Path] = []
        narration_parts: list[dict] = []

        # 1a. Pre-generate all ink_scene images concurrently (2 workers)
        if not dry_run:
            ink_tasks = []
            for i, slide in enumerate(slides):
                if slide.get("type", "ink_scene") in ("ink_scene", "screen_recording"):
                    frame_png = ep_dir / f"slide_{i}.png"
                    if not (frame_png.exists() and frame_png.stat().st_size > 0):
                        ink_tasks.append((i, slide, frame_png))

            if ink_tasks:
                log("MIROFISH", f"generating {len(ink_tasks)} ink_scene(s) concurrently...")
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = {
                        pool.submit(_generate_ink_frame, slide, png, ep_id, ratio): (idx, png)
                        for idx, slide, png in ink_tasks
                    }
                    for future in as_completed(futures):
                        idx, png = futures[future]
                        try:
                            future.result()
                        except Exception as e:
                            log("MIROFISH", f"ink slide_{idx} error: {e}")

        # 1b. 生成帧 + 收集旁白
        last_good_frame = None
        for i, slide in enumerate(slides):
            slide_type = slide.get("type", "ink_scene")
            frame_png = ep_dir / f"slide_{i}.png"

            if not dry_run:
                result = None
                if slide_type in ("debate_card", "graph"):
                    result = _generate_debate_frame(sim_data, slide, frame_png, w, h)
                elif slide_type in ("ink_scene", "screen_recording"):
                    # Already pre-generated concurrently, just check
                    if frame_png.exists() and frame_png.stat().st_size > 0:
                        result = frame_png
                    else:
                        result = _generate_ink_frame(slide, frame_png, ep_id, ratio)
                else:
                    result = _generate_ink_frame(slide, frame_png, ep_id, ratio)

                # 生成失败 → 不切换，旁白叠加在前一张图上
                if not result or not frame_png.exists():
                    if last_good_frame:
                        log("MIROFISH", f"slide_{i}: failed, staying on {last_good_frame.name}")
                        frame_png = last_good_frame
                    else:
                        log("MIROFISH", f"slide_{i}: failed, no previous frame, skipping")
                        continue
                else:
                    last_good_frame = frame_png

            frames.append(frame_png)

            narration_text = slide.get("narration", "")
            if narration_text:
                part = {"id": f"slide_{i}", "text": narration_text}
                # slide 级别可以覆盖 voice (不同情感/音调)
                if slide.get("voice"):
                    part["voice"] = slide["voice"]
                narration_parts.append(part)

        # ── State: generating_tts ──
        _write_ep_state(ep_dir, {
            "id": ep_id, "status": "generating_tts",
            "title": title, "started_at": datetime.utcnow().isoformat() + "Z",
            "slides_done": len(frames),
        })

        # 2. 生成 TTS
        audio_files = []
        if not dry_run and narration_parts:
            audio_files = generate_episode_tts(narration_parts, ep_dir, voice)

        # 3. 生成封面
        cover_png = None
        if not dry_run:
            cover_png = ep_dir / "cover.png"
            if not cover_png.exists():
                series_name = kwargs.get("series", "鸡翅AI史官")
                ep_num = kwargs.get("episode_num", 1)
                render_cover(
                    series=series_name,
                    episode_num=ep_num,
                    episode_title=episode.get("title", ""),
                    width=w, height=h,
                    output_path=str(cover_png),
                )
                log("MIROFISH", f"cover → {cover_png.name}")

        # ── State: composing ──
        _write_ep_state(ep_dir, {
            "id": ep_id, "status": "composing",
            "title": title, "started_at": datetime.utcnow().isoformat() + "Z",
            "slides_done": len(frames), "tts_done": len(audio_files),
        })

        # 4. 合成视频（封面 + 字幕）
        final_video = None
        if not dry_run and not no_video and frames and audio_files:
            if len(frames) != len(audio_files):
                log("MIROFISH", f"frames({len(frames)}) != audio({len(audio_files)}), padding")
                while len(audio_files) < len(frames):
                    audio_files.append(audio_files[-1])
                frames = frames[:len(audio_files)]

            # 收集每个 slide 的旁白文字用于字幕
            subtitle_texts = [s.get("narration", "") for s in slides[:len(frames)]]

            final_video = ep_dir / f"{ep_id}.mp4"
            compose_episode_video(
                frames, audio_files, final_video,
                narrations=subtitle_texts,
                cover_png=cover_png,
            )

        result = {
            "episode_id": ep_id,
            "title": episode.get("title", ""),
            "frames": [str(f) for f in frames],
            "audio": [str(a) for a in audio_files],
            "video": str(final_video) if final_video else None,
        }

        # 保存 episode 元数据
        meta_path = ep_dir / "episode_meta.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)

        # ── State: done ──
        done_state = {
            "id": ep_id, "status": "done",
            "title": title, "finished_at": datetime.utcnow().isoformat() + "Z",
            "slides_done": len(frames), "tts_done": len(audio_files),
        }
        if final_video and Path(final_video).exists():
            done_state["video"] = Path(final_video).name
            done_state["duration_sec"] = round(get_duration(Path(final_video)), 1)
            done_state["size_mb"] = round(Path(final_video).stat().st_size / (1024 * 1024), 1)
        _write_ep_state(ep_dir, done_state)

        return result

    except Exception as e:
        log("MIROFISH", f"Episode {ep_id} FAILED: {e}")
        _write_ep_state(ep_dir, {
            "id": ep_id, "status": "failed",
            "title": title, "error": str(e),
            "failed_at": datetime.utcnow().isoformat() + "Z",
        })
        raise


# ── 合并长视频 ──────────────────────────────────────────────

def merge_series_video(
    episode_videos: list[Path],
    series_name: str,
    episode_titles: list[str],
    output: Path,
    cover_dur: float = 1.0,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    """合并所有分集视频为一个完整版长视频（B站用）

    每集之间插入 1s 封面卡片作为章节分隔。
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = output.parent / "_merge_tmp"
    tmp_dir.mkdir(exist_ok=True)

    parts = []
    for i, (ep_mp4, title) in enumerate(zip(episode_videos, episode_titles)):
        if not ep_mp4.exists():
            log("MIROFISH", f"merge skip: {ep_mp4.name} not found")
            continue

        # 1s cover with silent audio
        cover_png = tmp_dir / f"cover_{i+1:02d}.png"
        render_cover(
            series=series_name, episode_num=i + 1, episode_title=title,
            width=width, height=height, output_path=str(cover_png),
        )
        cover_mp4 = tmp_dir / f"cover_{i+1:02d}.mp4"
        subprocess.run([
            "ffmpeg", "-y",
            "-loop", "1", "-i", str(cover_png),
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "44100", "-ac", "2",
            "-t", str(cover_dur), "-r", "30",
            "-vf", f"scale={width}:{height}",
            "-shortest", str(cover_mp4),
        ], capture_output=True)

        # Normalize episode format
        ep_norm = tmp_dir / f"ep_{i+1:02d}.mp4"
        subprocess.run([
            "ffmpeg", "-y", "-i", str(ep_mp4),
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-r", "30", "-vf", f"scale={width}:{height}",
            "-c:a", "aac", "-ar", "44100", "-ac", "2",
            str(ep_norm),
        ], capture_output=True)

        parts.append(cover_mp4)
        parts.append(ep_norm)
        log("MIROFISH", f"merge ep {i+1}: {title[:30]}")

    if not parts:
        log("MIROFISH", "merge: no episodes to merge")
        return None

    # 追加主题曲 MV（优先 theme_mv.mp4，回退 theme_song.mp3 黑屏）
    theme_mv_candidates = [output.parent / "theme_mv.mp4",
                           output.parent / "uploads" / "theme_mv.mp4"]
    theme_audio_candidates = [output.parent / "theme_song.mp3",
                              output.parent / "uploads" / "theme_song.mp3"]

    mv_added = False
    for mv_path in theme_mv_candidates:
        if mv_path.exists():
            try:
                # 归一化格式以便 concat
                theme_norm = tmp_dir / "theme_mv.mp4"
                subprocess.run([
                    "ffmpeg", "-y", "-i", str(mv_path),
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-r", "30", "-vf", f"scale={width}:{height}",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2",
                    str(theme_norm),
                ], capture_output=True, timeout=120)
                if theme_norm.exists():
                    parts.append(theme_norm)
                    log("MIROFISH", f"merge: theme MV appended ({get_duration(theme_norm):.1f}s)")
                    mv_added = True
            except Exception as e:
                log("MIROFISH", f"merge: theme MV failed: {e}")
            break

    if not mv_added:
        for theme_path in theme_audio_candidates:
            if theme_path.exists():
                try:
                    theme_mp4 = tmp_dir / "theme_song.mp4"
                    dur = get_duration(theme_path)
                    subprocess.run([
                        "ffmpeg", "-y",
                        "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:d={dur}:r=30",
                        "-i", str(theme_path),
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-ar", "44100", "-ac", "2",
                        "-shortest", str(theme_mp4),
                    ], capture_output=True, timeout=60)
                    if theme_mp4.exists():
                        parts.append(theme_mp4)
                        log("MIROFISH", f"merge: theme song (audio only) appended ({dur:.1f}s)")
                except Exception as e:
                    log("MIROFISH", f"merge: theme song failed: {e}")
                break

    # Concat
    concat_list = tmp_dir / "concat.txt"
    with open(concat_list, "w") as f:
        for p in parts:
            f.write(f"file '{p.name}'\n")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(concat_list), "-c", "copy",
        "-movflags", "+faststart", str(output),
    ], capture_output=True, cwd=str(tmp_dir))

    # Cleanup
    import shutil
    shutil.rmtree(tmp_dir, ignore_errors=True)

    if output.exists():
        size_mb = output.stat().st_size / (1024 * 1024)
        log("MIROFISH", f"✓ 完整版: {output.name} ({size_mb:.1f}MB)")
        return output
    return None


# ── CLI 入口 ────────────────────────────────────────────────

def main():
    import argparse
    parser = argparse.ArgumentParser(
        description="MiroFish → 短视频 驱动器",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  # 预览结构 (不生成任何文件)
  python -m mirofish.driver manifest.json --dry-run

  # 只生成帧图片 + TTS音频, 不合成视频
  python -m mirofish.driver manifest.json --no-video

  # 完整生成 (帧 + TTS + 视频)
  python -m mirofish.driver manifest.json

  # 指定 MiniMax 语音 + 自定义输出目录
  python -m mirofish.driver manifest.json --voice "minimax:audiobook_male_1:calm:0" --output ./out

  # 只生成某几集 (按 episode id 过滤)
  python -m mirofish.driver manifest.json --episodes ep_mf_zhuge_01,ep_mf_zhuge_02
""")
    parser.add_argument("manifest", help="剧本清单 manifest.json 路径")
    parser.add_argument("--dry-run", action="store_true", help="只生成结构，不调用 API")
    parser.add_argument("--no-video", action="store_true", help="只生成帧+音频，不合成视频")
    parser.add_argument("--voice", default=None, help="TTS voice (默认用 manifest 里的)")
    parser.add_argument("--ratio", default=None, choices=["9:16", "16:9"])
    parser.add_argument("--output", default=None, help="输出目录 (默认: app/data/mirofish/)")
    parser.add_argument("--episodes", default=None, help="只生成指定集 (逗号分隔 id)")
    parser.add_argument("--force", action="store_true", help="强制重新生成已完成的集 (忽略 checkpoint)")
    args = parser.parse_args()

    # 加载环境变量
    sys.path.insert(0, str(APP_DIR))
    try:
        from config import Config  # noqa — triggers .env loading
    except ImportError:
        pass

    manifest = load_manifest(args.manifest)

    # 解析 simulation JSON 路径 (支持绝对路径、相对路径、仅文件名)
    sim_json = manifest.get("simulation_json", "").strip()
    sim_data = {"simulation_id": "none", "agents": {}, "posts": [], "posts_by_id": {}}

    if sim_json:
        manifest_dir = Path(args.manifest).resolve().parent
        uploads_dir = APP_DIR / "data" / "mirofish" / "uploads"
        for candidate in [sim_json, str(manifest_dir / sim_json), str(uploads_dir / sim_json),
                          str(uploads_dir / Path(sim_json).name)]:
            if candidate and Path(candidate).is_file():
                sim_data = load_simulation(candidate)
                log("MIROFISH", f"Loaded sim: {sim_data['simulation_id']} "
                    f"({len(sim_data['agents'])} agents, {len(sim_data['posts'])} posts)")
                break
        else:
            log("MIROFISH", f"Simulation JSON not found: {sim_json}, continuing without sim data")
    else:
        log("MIROFISH", "No simulation data — using manifest-only mode")

    # 参数优先级: CLI > manifest > 默认值
    voice = args.voice or manifest.get("voice", "zh-CN-YunjianNeural")
    ratio = args.ratio or manifest.get("ratio", "9:16")
    output_dir = Path(args.output) if args.output else APP_DIR / "data" / "mirofish"
    output_dir.mkdir(parents=True, exist_ok=True)

    # 过滤指定集
    episodes = manifest.get("episodes", [])
    if args.episodes:
        ep_ids = set(args.episodes.split(","))
        episodes = [ep for ep in episodes if ep["id"] in ep_ids]
        log("MIROFISH", f"Filter: {len(episodes)} episodes selected")

    series_name = manifest.get("series", "鸡翅AI史官")

    # ── Global run state ──
    run_state = {
        "manifest": Path(args.manifest).name,
        "series": series_name,
        "total_episodes": len(episodes),
        "completed": 0,
        "failed": 0,
        "status": "running",
        "started_at": datetime.utcnow().isoformat() + "Z",
        "current_episode": episodes[0]["id"] if episodes else None,
    }
    _write_run_state(output_dir, run_state)

    results = []
    for i, ep in enumerate(episodes):
        ep_id = ep["id"]
        ep_dir = output_dir / ep_id
        run_state["current_episode"] = ep_id
        _write_run_state(output_dir, run_state)

        # ── Resume: skip already-done episodes ──
        if not args.force:
            state_file = ep_dir / "ep_state.json"
            if state_file.exists():
                try:
                    with open(state_file, "r", encoding="utf-8") as f:
                        prev = json.load(f)
                    if prev.get("status") == "done":
                        video_name = prev.get("video")
                        video_path = ep_dir / video_name if video_name else None
                        if video_path and video_path.exists():
                            log("MIROFISH", f"[SKIP] {ep_id} already done")
                            results.append({
                                "episode_id": ep_id,
                                "title": ep.get("title", ""),
                                "frames": [],
                                "audio": [],
                                "video": str(video_path),
                            })
                            run_state["completed"] += 1
                            _write_run_state(output_dir, run_state)
                            continue
                except Exception:
                    pass  # corrupt state file — re-run episode

        try:
            result = produce_episode(
                sim_data=sim_data,
                episode=ep,
                output_dir=output_dir,
                voice=voice,
                ratio=ratio,
                dry_run=args.dry_run,
                no_video=args.no_video,
                series=series_name,
                episode_num=i + 1,
            )
            results.append(result)
            run_state["completed"] += 1
        except Exception as e:
            log("MIROFISH", f"Episode {ep_id} failed: {e}")
            results.append({
                "episode_id": ep_id,
                "title": ep.get("title", ""),
                "frames": [],
                "audio": [],
                "video": None,
            })
            run_state["failed"] += 1

        _write_run_state(output_dir, run_state)

    # ── Final run state ──
    run_state["status"] = "done" if run_state["failed"] == 0 else "failed"
    run_state["finished_at"] = datetime.utcnow().isoformat() + "Z"
    run_state["current_episode"] = None
    _write_run_state(output_dir, run_state)

    # 合并完整版长视频
    if not args.dry_run and not args.no_video:
        ep_videos = [Path(r["video"]) for r in results if r.get("video")]
        ep_titles = [r["title"] for r in results if r.get("video")]
        if len(ep_videos) >= 2:
            # 生成主题曲
            theme_mp3 = output_dir / "theme_song.mp3"
            _generate_theme_song(manifest, theme_mp3)

            # 合成主题曲 MV：用 ep_01 的 cover/slide_0 作为背景图 + 粒子呼吸效果
            if theme_mp3.exists():
                lyrics_txt = theme_mp3.with_suffix(".txt")
                image = _pick_first_episode_image(output_dir, manifest)
                if lyrics_txt.exists() and image:
                    theme_mv = output_dir / "theme_mv.mp4"
                    _compose_theme_mv(theme_mp3, lyrics_txt, image, theme_mv)

            safe_name = series_name.replace(" ", "_").replace("·", "-")
            full_video = output_dir / f"{safe_name}_完整版.mp4"
            merge_series_video(ep_videos, series_name, ep_titles, full_video)

    # 输出汇总
    print(f"\n{'='*50}")
    print(f"MiroFish Driver: {len(results)} 集完成")
    for r in results:
        status = "✓ 视频" if r["video"] else "◻ 仅帧"
        print(f"  {status} {r['episode_id']}: {r['title']}")
        if r["video"]:
            print(f"       → {r['video']}")
    print(f"{'='*50}")


if __name__ == "__main__":
    main()
