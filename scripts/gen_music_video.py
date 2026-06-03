"""
音乐视频生成器 — 角色图片 + 粒子特效 + 歌词字幕 + 歌曲
=======================================================
将主题曲合成为完整 MV，作为系列完整版的片尾 extra。

输入: 角色图片 + 歌曲mp3 + 歌词文本
输出: theme_mv.mp4

用法:
  python scripts/gen_music_video.py --image character.png --audio song.mp3 --lyrics lyrics.txt --output mv.mp4
  python scripts/gen_music_video.py --image character.png --audio song.mp3 --srt subtitles.srt --output mv.mp4
"""

import argparse
import subprocess
import re
from pathlib import Path


def lyrics_to_srt(lyrics: str, duration: float, output_srt: Path):
    """将歌词文本按行均匀分配时间，生成 SRT 字幕。"""
    # 去掉结构标签 [Verse] [Chorus] 等，保留纯歌词
    lines = []
    for line in lyrics.splitlines():
        line = line.strip()
        if not line or re.match(r'^\[.*\]$', line) or line.startswith('('):
            continue
        lines.append(line)

    if not lines:
        return

    # 均匀分配时间
    time_per_line = duration / len(lines)

    with open(output_srt, "w", encoding="utf-8") as f:
        for i, line in enumerate(lines):
            start = i * time_per_line
            end = (i + 1) * time_per_line
            f.write(f"{i + 1}\n")
            f.write(f"{_fmt_srt(start)} --> {_fmt_srt(end)}\n")
            f.write(f"{line}\n\n")

    print(f"  SRT generated: {len(lines)} lines, {time_per_line:.1f}s each")


def _fmt_srt(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int(seconds % 3600 // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def get_duration(audio_path: Path) -> float:
    """用 ffprobe 获取音频时长。"""
    r = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
        capture_output=True, text=True, timeout=10,
    )
    return float(r.stdout.strip() or "0")


def compose_music_video(
    image: Path,
    audio: Path,
    srt: Path | None,
    output: Path,
    width: int = 1920,
    height: int = 1080,
):
    """合成 MV: 角色图片(Ken Burns) + 粒子特效 + 歌词字幕 + 歌曲音频。"""
    duration = get_duration(audio)
    print(f"  Duration: {duration:.1f}s")

    # 单一滤镜链（静态图 + 粒子 + 暗角，无字幕无缩放）
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"fps=30,"
        f"eq=contrast=1.05:saturation=1.1,"
        # 流动粒子感：低强度噪点
        f"noise=alls=8:allf=t,"
        f"vignette=PI/4"
    )

    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(image),
        "-i", str(audio),
        "-vf", vf,
        "-af", "volume=0.5",  # 主题曲音量降至 50%
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-maxrate", "3M", "-bufsize", "6M",
        "-c:a", "aac", "-b:a", "192k",
        "-pix_fmt", "yuv420p",
        "-shortest",
        "-movflags", "+faststart",
        str(output),
    ]

    print(f"  Composing MV...")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        print(f"  FFmpeg error: {result.stderr[-500:]}")
        raise RuntimeError("FFmpeg failed")

    size_mb = output.stat().st_size / (1024 * 1024)
    print(f"  Done: {output.name} ({duration:.0f}s, {size_mb:.1f}MB)")


def main():
    parser = argparse.ArgumentParser(description="主题曲 MV 生成器")
    parser.add_argument("--image", type=Path, required=True, help="角色图片")
    parser.add_argument("--audio", type=Path, required=True, help="歌曲 mp3")
    parser.add_argument("--lyrics", type=Path, help="歌词文本文件")
    parser.add_argument("--srt", type=Path, help="已有的 SRT 字幕文件（优先于 --lyrics）")
    parser.add_argument("--output", type=Path, default=Path("theme_mv.mp4"), help="输出视频")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    args = parser.parse_args()

    if not args.image.exists():
        raise FileNotFoundError(f"Image not found: {args.image}")
    if not args.audio.exists():
        raise FileNotFoundError(f"Audio not found: {args.audio}")

    # 字幕已不再使用，参数保留兼容性
    compose_music_video(
        args.image, args.audio, None, args.output,
        args.width, args.height,
    )


if __name__ == "__main__":
    main()
