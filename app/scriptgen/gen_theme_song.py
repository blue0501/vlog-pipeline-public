"""
主题曲生成器 — 用 MiniMax Music-2.6 生成古诗文歌曲
===================================================
为每个系列生成一首主题曲，作为第1集片尾彩蛋。

用法:
  python scripts/gen_theme_song.py outline.json
  python scripts/gen_theme_song.py outline.json --output theme_song.mp3
  python scripts/gen_theme_song.py --lyrics "力拔山兮气盖世" --prompt "ancient Chinese epic"
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import requests

from minimax_client import get_api_key


def generate_lyrics(outline: dict, bible: str = "") -> tuple[str, str]:
    """用 MiniMax Lyrics Generation API 生成歌词 + M2.7 生成风格描述。

    如果传入 bible，歌词会根据剧情主线/角色弧线精确对应剧集内容。
    """
    import requests
    from minimax_client import get_api_key, call_minimax

    series = outline.get("series", "")
    characters = outline.get("characters", [])

    api_key = get_api_key()
    if not api_key:
        raise ValueError("MINIMAX_API_KEY not found")

    # 用 M2.7 从 bible 提取歌词创作简报（核心冲突 + 3-5 个关键剧情点）
    song_brief = ""
    if bible:
        brief_prompt = f"""根据以下 Story Bible，为一首系列主题曲提炼创作简报。

Bible:
{bible[:6000]}

要求：
1. 核心冲突（1句，15字内）
2. 主角和他的欲望（1句，20字内）
3. 3-5 个关键剧情意象（每个 5-10 字，来自 Timeline 里最戏剧性的事件）
4. 情感基调（悲壮/惋惜/豪迈/无奈 等 1-2 词）

输出格式（每行一个要点，不要 markdown，不要序号）:
核心冲突: ...
主角欲望: ...
关键意象: xxx, xxx, xxx
情感基调: ..."""
        try:
            song_brief = call_minimax(brief_prompt, max_tokens=196608).strip()
            if "<think>" in song_brief or len(song_brief) < 30:
                song_brief = ""
            else:
                print(f"  Song brief:\n    {song_brief[:400]}")
        except Exception as e:
            print(f"  [WARN] brief extraction failed: {e}")

    # 1. 用 Lyrics Generation API 生成歌词
    char_names = "、".join(characters[:5])
    if song_brief:
        lyrics_prompt = (
            f"为系列「{series}」写一首国风主题曲，歌词要严格对应剧情主线。\n\n"
            f"主要角色: {char_names}\n\n"
            f"创作简报（必须 follow）:\n{song_brief}\n\n"
            f"要求:\n"
            f"1. 歌词中必须体现「核心冲突」和「关键意象」中的元素\n"
            f"2. 主歌 Verse 叙事，副歌 Chorus 点题主线\n"
            f"3. 融合经典古诗文和现代白话，古风韵味\n"
            f"4. 情感基调与简报一致\n"
            f"5. 4 分钟内能唱完"
        )
    else:
        lyrics_prompt = f"一首关于{series}的国风歌曲，主要角色有{char_names}。融合经典古诗文和现代白话，有古风韵味，适合作为历史短视频系列的片尾主题曲。"

    print(f"  Generating lyrics (prompt {len(lyrics_prompt)} chars)...")
    r = requests.post(
        "https://api.minimax.io/v1/lyrics_generation",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"mode": "write_full_song", "prompt": lyrics_prompt},
        timeout=60,
    )
    data = r.json()
    status = data.get("base_resp", {}).get("status_code", -1)
    if status != 0:
        raise RuntimeError(f"Lyrics API failed: {data.get('base_resp', {})}")

    lyrics = data.get("lyrics", "") or data.get("data", {}).get("lyrics", "")
    if not lyrics:
        raise RuntimeError(f"Lyrics API returned empty lyrics. Response keys: {list(data.keys())}")
    title = data.get("song_title", "")
    tags = data.get("style_tags", "")

    # 去掉 [Intro] 段（通常是空的，会导致长前奏）
    import re
    lyrics = re.sub(r'\[Intro\]\s*\n?', '', lyrics, flags=re.IGNORECASE).strip()
    # 去掉 [Break] 段（纯器乐间奏）
    lyrics = re.sub(r'\[Break\]\s*\n?', '', lyrics, flags=re.IGNORECASE).strip()

    print(f"  Song: {title} | Tags: {tags}")
    print(f"  Lyrics: {len(lyrics)} chars (intro/break removed)")

    # 2. 用 M2.7 根据歌词和剧情生成英文音乐风格描述
    style_prompt = f"""根据以下歌词和系列主题，用一句英文描述最适合的古风流行 (ancient style pop) 音乐风格。
必须以古风流行为基础（不要 hip-hop / rap / trap），可加入 guzheng/bamboo flute/erhu 等中国乐器和柔和女声。

系列: {series}
歌词前几行: {lyrics[:100]}

只输出英文风格描述，不要其他内容。"""

    style = call_minimax(style_prompt, max_tokens=196608)
    if not style or "<think>" in style or len(style) < 20:
        style = "ancient Chinese style pop, guzheng melody, soft female vocals harmonies, gentle bamboo flute, cinematic emotional, elegant ballad"
    style = style.strip().strip('"').strip("'")
    print(f"  Style: {style}")

    return lyrics, style


def generate_song(lyrics: str, prompt: str, output: Path) -> Path:
    """调用 MiniMax Music-2.6 生成歌曲。3次重试。"""
    import time
    api_key = get_api_key()
    if not api_key:
        raise ValueError("MINIMAX_API_KEY not found")

    print(f"  Generating song...")
    print(f"  Lyrics: {lyrics[:60]}...")
    print(f"  Style: {prompt[:60]}...")

    data = None
    for attempt in range(3):
        try:
            r = requests.post(
                "https://api.minimax.io/v1/music_generation",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": "music-2.6",
                    "prompt": prompt,
                    "lyrics": lyrics,
                    "audio_setting": {"sample_rate": 44100, "bitrate": 256000, "format": "mp3"},
                },
                timeout=600,
            )
            data = r.json()
            break
        except requests.exceptions.Timeout:
            print(f"  Timeout, retry {attempt+1}/3...")
            time.sleep(5)
    if data is None:
        raise RuntimeError("Music API timed out 3 times")

    status = data.get("base_resp", {}).get("status_code", -1)
    if status != 0:
        raise RuntimeError(f"Music API failed: {data.get('base_resp', {})}")

    audio_hex = data.get("data", {}).get("audio", "")
    if not audio_hex:
        raise RuntimeError("No audio in response")

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(bytes.fromhex(audio_hex))

    duration_ms = data.get("extra_info", {}).get("music_duration", 0)
    size_kb = len(audio_hex) // 2 // 1024
    print(f"  Song: {duration_ms / 1000:.1f}s, {size_kb}KB")

    # [Outro] 结构通常自然控制在 20-30 秒，无需裁剪

    return output


def main():
    parser = argparse.ArgumentParser(description="MiniMax Music-2.6 主题曲生成器")
    parser.add_argument("outline", type=Path, nargs="?", help="系列大纲 JSON")
    parser.add_argument("--lyrics", help="直接指定歌词")
    parser.add_argument("--prompt", help="直接指定音乐风格")
    parser.add_argument("--output", type=Path, help="输出 mp3 路径")
    parser.add_argument("--bible", type=Path, help="Story Bible markdown (可选，自动从 outline 同目录加载 bible.md)")
    args = parser.parse_args()

    if args.lyrics and args.prompt:
        lyrics, prompt = args.lyrics, args.prompt
    elif args.outline:
        outline = json.loads(args.outline.read_text(encoding="utf-8"))
        print(f"Series: {outline.get('series', '?')}")
        bible = ""
        bible_path = args.bible or args.outline.parent / "bible.md"
        if bible_path.exists():
            bible = bible_path.read_text(encoding="utf-8")
            print(f"Bible: {bible_path.name} ({len(bible)} chars) — lyrics will match plot")
        lyrics, prompt = generate_lyrics(outline, bible)
    else:
        parser.error("需要 outline 或 --lyrics + --prompt")

    print(f"\nLyrics:\n{lyrics}\n")

    output = args.output
    if not output and args.outline:
        output = args.outline.parent / "theme_song.mp3"
    elif not output:
        output = Path("theme_song.mp3")

    generate_song(lyrics, prompt, output)
    # 同时保存歌词为 .txt，供 MV 生成使用
    lyrics_path = output.with_suffix(".txt")
    lyrics_path.write_text(lyrics, encoding="utf-8")
    print(f"  Lyrics saved: {lyrics_path.name}")
    print(f"\nDone! {output}")


if __name__ == "__main__":
    main()
