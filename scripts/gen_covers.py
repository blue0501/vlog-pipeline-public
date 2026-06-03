"""
批量生成系列封面
================
为每个系列生成横版封面 (1280x720)，用于 B站/小红书完整版视频。

用法:
  python scripts/gen_covers.py                        # 扫描所有系列
  python scripts/gen_covers.py --series "秦始皇多活十年"  # 指定系列
"""

import json
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
sys.path.insert(0, str(APP_DIR))

from mirofish.card_renderer import render_series_cover


def main():
    import argparse
    parser = argparse.ArgumentParser(description="生成系列封面")
    parser.add_argument("--series", help="指定系列名")
    args = parser.parse_args()

    resources = Path(__file__).resolve().parent.parent / "resources" / "mirofish"
    generated = 0

    for d in sorted(resources.iterdir()):
        if not d.is_dir():
            continue
        for mf in d.glob("manifest*.json"):
            m = json.loads(mf.read_text(encoding="utf-8"))
            series = m.get("series", "")
            eps = m.get("episodes", [])
            if not series or not eps:
                continue

            if args.series and args.series not in series:
                continue

            # 提取核心主题
            topic = series
            for prefix in ["三国平行宇宙 · ", "三国平行宇宙·", "鸡翅AI史官 · ", "鸡翅AI史官·"]:
                topic = topic.replace(prefix, "")
            topic = topic.strip()

            cover_path = d / "cover_series.png"
            render_series_cover(
                title=topic,
                subtitle=f"{len(eps)}集完整版",
                episode_count=len(eps),
                output_path=str(cover_path),
            )
            print(f"  {cover_path.name} <- {topic} ({len(eps)}集)")
            generated += 1

    print(f"\nDone! {generated} covers generated.")


if __name__ == "__main__":
    main()
