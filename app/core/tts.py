"""
TTS 旁白生成 — 支持自然语速（TTS先行）+ 精确时长控制

支持两种引擎：
  - Edge TTS（免费）：voice = "zh-CN-YunjianNeural" 等
  - MiniMax（付费，情感丰富）：voice = "minimax:audiobook_male_1:sad:-2" 等

MiniMax voice 格式: "minimax:{voice_id}:{emotion}:{pitch}"

TTS先行模式（max_duration=None）：
  - 以自然语速生成旁白，不做任何压缩
  - 返回实际时长，由 relay 决定视频分段策略
"""
import asyncio
import os
import subprocess
from pathlib import Path

import edge_tts
import requests

from core.log import log

MAX_AUDIO_SECONDS = 15
DURATION_TOLERANCE = 0.8  # seconds

# Default voice config (云健 低沉纪录片)
DEFAULT_VOICE = "zh-CN-YunjianNeural"
DEFAULT_PITCH = "-4Hz"


# ── Subtitle helper ──────────────────────────────────────────

def _write_srt(subtitles: list, srt_path: Path):
    """将 MiniMax 返回的 subtitle 数据写入 SRT 文件。

    subtitles 格式: [{"text": "你好", "start_time": 0, "end_time": 500}, ...]
    时间单位: 毫秒
    """
    with open(srt_path, "w", encoding="utf-8") as f:
        for i, seg in enumerate(subtitles, 1):
            start_ms = seg.get("start_time", 0)
            end_ms = seg.get("end_time", start_ms + 1000)
            text = seg.get("text", "").strip()
            if not text:
                continue
            f.write(f"{i}\n")
            f.write(f"{_ms_to_srt(start_ms)} --> {_ms_to_srt(end_ms)}\n")
            f.write(f"{text}\n\n")


def _write_srt_from_file(sub_data: list, srt_path: Path):
    """将 subtitle_file 下载的数据写入 SRT 文件。

    sub_data 格式: [{"text": "你好", "time_begin": 0.0, "time_end": 5995.23}, ...]
    时间单位: 毫秒 (float)
    """
    with open(srt_path, "w", encoding="utf-8") as f:
        for i, seg in enumerate(sub_data, 1):
            start_ms = int(seg.get("time_begin", 0))
            end_ms = int(seg.get("time_end", start_ms + 1000))
            text = seg.get("text", "").strip()
            if not text:
                continue
            f.write(f"{i}\n")
            f.write(f"{_ms_to_srt(start_ms)} --> {_ms_to_srt(end_ms)}\n")
            f.write(f"{text}\n\n")


def _ms_to_srt(ms: int) -> str:
    """毫秒 → SRT 时间格式 HH:MM:SS,mmm"""
    h = ms // 3600000
    m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000
    rem = ms % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{rem:03d}"


# ── Duration probe ───────────────────────────────────────────

def get_duration(path: Path) -> float:
    """Get audio/video duration in seconds using ffprobe."""
    r = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    val = r.stdout.strip()
    if not val:
        log("TTS", f"ffprobe returned empty for {path}, defaulting to 5s")
        return 5.0
    return float(val)


# ── Audio splitting ──────────────────────────────────────────

def split_audio(input_path: Path, segment_durations: list[int],
                output_dir: Path) -> list[Path]:
    """Split audio file into segments at boundaries defined by durations.

    Example: split_audio(narr.mp3, [9, 9], dir) → [narr_seg1.mp3, narr_seg2.mp3]
    """
    parts = []
    offset = 0.0
    stem = input_path.stem
    for i, dur in enumerate(segment_durations):
        part_path = output_dir / f"{stem}_seg{i+1}.mp3"
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(input_path),
             "-ss", str(offset), "-t", str(dur),
             "-c", "copy", str(part_path)],
            capture_output=True,
        )
        if part_path.exists() and part_path.stat().st_size > 0:
            parts.append(part_path)
        else:
            log("TTS", f"split_audio segment {i+1} failed")
            parts.append(input_path)  # fallback: use full audio
        offset += dur
    return parts


def concat_audio(parts: list[Path], output: Path) -> Path:
    """Concatenate multiple audio files into one using ffmpeg."""
    if len(parts) == 1:
        import shutil
        shutil.copy(parts[0], output)
        return output

    # Build ffmpeg concat filter
    inputs = []
    for p in parts:
        inputs.extend(["-i", str(p)])

    # Simple concat (no crossfade between narration acts — pause is natural)
    filter_parts = "".join(f"[{i}:a]" for i in range(len(parts)))
    filter_complex = f"{filter_parts}concat=n={len(parts)}:v=0:a=1[out]"

    cmd = (
        ["ffmpeg", "-y"] + inputs +
        ["-filter_complex", filter_complex,
         "-map", "[out]", str(output)]
    )
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode == 0 and output.exists():
        return output

    # Fallback: just use first part
    log("TTS", f"concat_audio failed, using first part")
    import shutil
    shutil.copy(parts[0], output)
    return output


# ── Edge TTS ──────────────────────────────────────────────

async def _edge_generate(text: str, voice: str, output: Path,
                         rate: str = "+0%", pitch: str = DEFAULT_PITCH):
    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await communicate.save(str(output))


def _generate_edge(text: str, voice: str, output: Path,
                   max_duration: float | None, pitch: str) -> Path | None:
    """Edge TTS. If max_duration is None, use natural speed (no adjustment)."""
    # Pass 1: default speed (natural)
    asyncio.run(_edge_generate(text, voice, output, pitch=pitch))
    if not output.exists() or output.stat().st_size == 0:
        return None

    # Pass 2: rate adjustment — only if max_duration is specified
    if max_duration is not None:
        natural_dur = get_duration(output)
        if abs(natural_dur - max_duration) > DURATION_TOLERANCE:
            rate_pct = ((natural_dur / max_duration) - 1.0) * 100
            rate_pct = max(-50, min(50, rate_pct))
            rate_str = f"+{rate_pct:.0f}%" if rate_pct >= 0 else f"{rate_pct:.0f}%"
            log("TTS", f"{output.name} natural={natural_dur:.1f}s, target={max_duration}s, rate={rate_str}")
            asyncio.run(_edge_generate(text, voice, output, rate=rate_str, pitch=pitch))
            if not output.exists() or output.stat().st_size == 0:
                return None

    return output


# ── MiniMax TTS ───────────────────────────────────────────

def _minimax_tts_request(api_key: str, text: str, voice_id: str,
                         emotion: str, pitch: int, speed: float,
                         subtitle: bool = True) -> dict:
    """Send TTS request to MiniMax, return parsed JSON response.
    When subtitle=True, response includes subtitle timestamps."""
    return requests.post(
        "https://api.minimax.io/v1/t2a_v2",
        headers={"Authorization": f"Bearer {api_key}",
                 "Content-Type": "application/json"},
        json={
            "model": "speech-2.8-hd",
            "text": text,
            "stream": False,
            "subtitle_enable": False,  # 字幕暂时禁用
            "voice_setting": {
                "voice_id": voice_id,
                "speed": speed,
                "emotion": emotion,
                "pitch": pitch,
            },
            "audio_setting": {
                "sample_rate": 32000,
                "bitrate": 128000,
                "format": "mp3",
            },
        },
        timeout=60,
    ).json()


def _generate_minimax(text: str, voice_id: str, emotion: str,
                      pitch: int, output: Path,
                      max_duration: float | None, speed: float = 1.0) -> Path | None:
    """MiniMax TTS with auto-fallback: Token Plan → pay-as-you-go → Edge TTS."""
    # Try Token Plan key first, then fall back to pay-as-you-go
    keys = [
        ("MINIMAX_API_KEY", "Token Plan"),
        ("MINIMAX_AUDIO_API_KEY", "pay-as-you-go"),
    ]

    data = None
    for env_var, label in keys:
        api_key = os.environ.get(env_var, "")
        if not api_key:
            continue

        data = _minimax_tts_request(api_key, text, voice_id, emotion, pitch, speed)
        status = data.get("base_resp", {}).get("status_code", -1)

        if status == 0:
            log("TTS", f"MiniMax ({label}) ok")
            break
        else:
            msg = data.get("base_resp", {}).get("status_msg", "unknown error")
            # Quota/limit errors → try next key
            if status == 2061 or "limit" in msg.lower() or "quota" in msg.lower() or "exceed" in msg.lower():
                log("TTS", f"MiniMax ({label}) quota exhausted ({status}: {msg}), trying next key")
                data = None
                continue
            else:
                log("TTS", f"MiniMax ({label}) failed: {status} {msg}")
                data = None
                continue  # 也继续尝试下一个 key，不要直接 return

    if not data or data.get("base_resp", {}).get("status_code") != 0:
        log("TTS", "MiniMax all keys failed, falling back to Edge TTS")
        return None

    audio_hex = data.get("data", {}).get("audio", "")
    if not audio_hex:
        return None

    audio_bytes = bytes.fromhex(audio_hex)
    with open(output, "wb") as f:
        f.write(audio_bytes)

    # 字幕暂时禁用：MiniMax 分段不够精细，长句无法按语句换行显示

    # Check duration, retry with adjusted speed — only if max_duration specified
    if max_duration is not None:
        dur = get_duration(output)
        if abs(dur - max_duration) > DURATION_TOLERANCE:
            new_speed = round(dur / max_duration, 2)
            new_speed = max(0.5, min(2.0, new_speed))
            log("TTS", f"{output.name} dur={dur:.1f}s, target={max_duration}s, retry speed={new_speed}")
            data = _minimax_tts_request(api_key, text, voice_id, emotion, pitch, new_speed)
            if data.get("base_resp", {}).get("status_code") == 0:
                audio_bytes = bytes.fromhex(data["data"]["audio"])
                with open(output, "wb") as f:
                    f.write(audio_bytes)

    return output


# ── Common ────────────────────────────────────────────────

def _adjust_tempo(path: Path, target_sec: float):
    """Use ffmpeg atempo to stretch/compress audio to exact target duration."""
    current = get_duration(path)
    if abs(current - target_sec) < DURATION_TOLERANCE:
        return
    ratio = current / target_sec
    if ratio < 0.5 or ratio > 2.0:
        return
    tmp = path.with_suffix(".tempo.mp3")
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(path),
         "-filter:a", f"atempo={ratio:.4f}",
         str(tmp)],
        capture_output=True,
    )
    if tmp.exists() and tmp.stat().st_size > 0:
        tmp.replace(path)


def parse_voice(voice: str) -> dict:
    """Parse voice string into engine config.

    Edge TTS: "zh-CN-YunjianNeural"
    MiniMax:  "minimax:audiobook_male_1:sad:-2"
    """
    if voice.startswith("minimax:"):
        parts = voice.split(":")
        return {
            "engine": "minimax",
            "voice_id": parts[1] if len(parts) > 1 else "audiobook_male_1",
            "emotion": parts[2] if len(parts) > 2 else "calm",
            "pitch": int(parts[3]) if len(parts) > 3 else 0,
        }
    # Edge TTS — optional pitch suffix e.g. "zh-CN-YunjianNeural:-8Hz"
    if ":" in voice:
        voice_name, pitch = voice.split(":", 1)
        return {"engine": "edge", "voice": voice_name, "pitch": pitch}
    return {"engine": "edge", "voice": voice}


def generate_narration(text: str, voice: str, output: Path,
                       max_duration: float | None = MAX_AUDIO_SECONDS,
                       pitch: str = DEFAULT_PITCH) -> Path | None:
    """Generate narration audio.

    max_duration=None → TTS先行模式：自然语速，不压缩。
    max_duration=15   → 传统模式：精确适配到指定时长。
    """
    if not text or not text.strip():
        return None

    output.parent.mkdir(parents=True, exist_ok=True)

    try:
        cfg = parse_voice(voice)

        if cfg["engine"] == "minimax":
            result = _generate_minimax(
                text, cfg["voice_id"], cfg["emotion"], cfg["pitch"],
                output, max_duration,
            )
            # Fallback to Edge TTS if MiniMax fails
            if not result:
                log("TTS", "MiniMax failed, falling back to Edge TTS")
                result = _generate_edge(text, DEFAULT_VOICE, output, max_duration, pitch)
        else:
            edge_pitch = cfg.get("pitch", pitch)
            result = _generate_edge(text, cfg["voice"], output, max_duration, edge_pitch)

        if not result or not output.exists() or output.stat().st_size == 0:
            return None

        # Final atempo fine-tune — only if max_duration specified
        if max_duration is not None:
            dur = get_duration(output)
            if abs(dur - max_duration) > DURATION_TOLERANCE:
                _adjust_tempo(output, max_duration)
                dur = get_duration(output)

        dur = get_duration(output)
        size_kb = output.stat().st_size / 1024
        mode = "natural" if max_duration is None else f"target={max_duration}s"
        log("TTS", f"{output.name} ({size_kb:.0f}KB, {dur:.1f}s, {mode}, voice={voice})")
        return output
    except Exception as e:
        log("TTS", f"failed: {e}")

    return None
