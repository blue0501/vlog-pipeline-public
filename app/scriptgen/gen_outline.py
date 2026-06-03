"""
大纲生成器 — 用 MiniMax M2.7 生成系列大纲
==========================================
输入: 主题 + 集数
输出: outline.json (系列名、角色、20集节拍)

用法:
  python scripts/gen_outline.py "如果刘备三顾茅庐被拒绝" --episodes 20
  python scripts/gen_outline.py "如果赵云在长坂坡战死" --episodes 10 --era 三国
  python scripts/gen_outline.py "如果秦始皇多活十年" --era 秦朝 --characters 8
"""

import argparse
import json
import re
import sys
from pathlib import Path

from minimax_client import call_minimax


SYSTEM_PROMPT = """你是一个历史架空短视频策划大师。你的任务是根据一个"如果"命题，设计一个完整的短视频系列大纲。

要求：
1. 8-12个核心角色，每个角色有明确的立场、性格和目标
2. 剧情分5个阶段：起因(1-4集) → 博弈(5-8集) → 转折(9-12集) → 高潮(13-16集) → 结局(17-20集)
3. 每集的节拍(beat)要具体，必须包含：谁对谁说了什么关键台词、冲突是什么、悬念是什么。对话是核心！
4. 角色之间要有对立关系、联盟关系、暗中博弈
5. 要有意外反转，不能按套路走
6. 系列名格式固定为"鸡翅AI史官 · 核心主题"，如"鸡翅AI史官 · 秦始皇多活十年"

输出严格JSON格式，不要markdown包裹：
{
  "series": "鸡翅AI史官 · 核心主题",
  "prefix": "ep_xxx",
  "voice": "minimax:audiobook_male_1:neutral:0",
  "characters": ["角色1", "角色2", ...],
  "character_profiles": {
    "角色1": {"立场": "...", "性格": "...", "目标": "..."},
    ...
  },
  "episodes": [
    {"num": 1, "beat": "具体剧情节拍，40-60字"},
    ...
  ]
}"""


def main():
    parser = argparse.ArgumentParser(description="MiniMax 大纲生成器")
    parser.add_argument("topic", help='主题，如 "如果刘备三顾茅庐被拒绝"')
    parser.add_argument("--episodes", type=int, default=20, help="集数 (默认20)")
    parser.add_argument("--era", default="", help="时代背景 (如 三国、秦朝、唐朝)")
    parser.add_argument("--characters", type=int, default=10, help="核心角色数 (默认10)")
    parser.add_argument("--output", type=Path, help="输出路径")
    args = parser.parse_args()

    prompt = f"""主题: {args.topic}
时代: {args.era or '自动判断'}
集数: {args.episodes}
核心角色数: {args.characters}

请设计完整的短视频系列大纲。"""

    print(f"Generating outline for: {args.topic}")
    print(f"  Episodes: {args.episodes}, Characters: {args.characters}")

    raw = call_minimax(prompt, system=SYSTEM_PROMPT)

    # Extract JSON
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    m = re.search(r'\{.*\}', raw, re.DOTALL)
    if m:
        raw = m.group()

    try:
        outline = json.loads(raw)
    except json.JSONDecodeError:
        print(f"[ERROR] JSON parse failed. Raw output saved to outline_raw.txt")
        Path("outline_raw.txt").write_text(raw, encoding="utf-8")
        sys.exit(1)

    # 自动修正 prefix: 必须是 ep_xxx 格式，不能是空的 ep_ 或 ep
    prefix = outline.get("prefix", "")
    if not prefix or prefix in ("ep_", "ep"):
        # 从输出路径或主题生成一个合理的 prefix
        if args.output:
            # outline_sunce.json → ep_sunce
            stem = args.output.stem.replace("outline_", "").replace("manifest_", "")
            prefix = f"ep_{stem}"
        else:
            # 从主题提取关键词的拼音首字母
            import hashlib
            short = hashlib.md5(args.topic.encode()).hexdigest()[:6]
            prefix = f"ep_{short}"
        outline["prefix"] = prefix
        print(f"  Auto-fixed prefix: {prefix}")

    # Output path
    if args.output:
        out = args.output
    else:
        out = Path(f"outline_{prefix}.json")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\nSeries: {outline.get('series', '?')}")
    print(f"Characters: {', '.join(outline.get('characters', []))}")
    print(f"Episodes: {len(outline.get('episodes', []))}")
    print(f"\nSaved to: {out}")


if __name__ == "__main__":
    main()
