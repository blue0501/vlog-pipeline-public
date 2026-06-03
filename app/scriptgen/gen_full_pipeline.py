"""
全流程 Pipeline — 给一个标题，生成完整 manifest
=====================================================

串接 4 个阶段:
  1. gen_outline        — 生成 20 集 beats
  2. gen_bible (+judge) — 生成 Story Bible（含自审）
  3. enrich_outline     — 逐集生成 state_before/after
  4. gen_manifest       — 三段式生成 + iterative + global judge

任一阶段失败就停，支持从任意阶段续跑。

用法:
  python gen_full_pipeline.py "岳飞多活十年" --output-dir /app/data/scriptgen/12_yuefei
  python gen_full_pipeline.py "岳飞多活十年" --output-dir /app/data/scriptgen/12_yuefei --era 南宋 --characters 10
  python gen_full_pipeline.py "岳飞多活十年" --output-dir /app/data/scriptgen/12_yuefei --skip-outline  # 从 bible 开始
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


SCRIPTGEN_DIR = Path(__file__).resolve().parent


def _run_stage(name: str, cmd: list, log_path: Path = None) -> bool:
    """运行一个阶段，返回 True/False"""
    print(f"\n{'='*60}")
    print(f"[PIPELINE] Stage: {name}")
    print(f"[PIPELINE] Cmd: {' '.join(cmd)}")
    print(f"{'='*60}\n")

    start = time.time()
    try:
        # 实时输出到 stdout，同时写入 log（如果指定）
        if log_path:
            with open(log_path, "a", encoding="utf-8") as logf:
                logf.write(f"\n=== {name} ===\n")
                logf.write(f"cmd: {' '.join(cmd)}\n")
                logf.flush()
                result = subprocess.run(cmd, stdout=logf, stderr=subprocess.STDOUT,
                                        check=False)
        else:
            result = subprocess.run(cmd, check=False)

        elapsed = time.time() - start
        if result.returncode == 0:
            print(f"\n[PIPELINE] {name} OK ({elapsed:.1f}s)")
            return True
        else:
            print(f"\n[PIPELINE] {name} FAILED (exit {result.returncode}, {elapsed:.1f}s)")
            return False
    except Exception as e:
        print(f"\n[PIPELINE] {name} ERROR: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description="全流程 Pipeline: 标题 → manifest")
    parser.add_argument("topic", help='主题，如 "岳飞多活十年"')
    parser.add_argument("--output-dir", type=Path, required=True,
                        help="输出目录，所有中间和最终文件都存在此")
    parser.add_argument("--era", default="", help="时代 (如 南宋、三国)")
    parser.add_argument("--characters", type=int, default=10, help="角色数")
    parser.add_argument("--episodes", type=int, default=20, help="集数")
    # 跳过阶段（用于续跑）
    parser.add_argument("--skip-outline", action="store_true", help="跳过 outline 生成")
    parser.add_argument("--skip-bible", action="store_true", help="跳过 bible 生成")
    parser.add_argument("--skip-enrich", action="store_true", help="跳过 enrich")
    parser.add_argument("--skip-manifest", action="store_true", help="跳过 manifest")
    # 参数传递
    parser.add_argument("--global-fix-rounds", type=int, default=2)
    parser.add_argument("--max-fix-rounds", type=int, default=3)
    args = parser.parse_args()

    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    # 文件路径
    outline_path = output_dir / "outline.json"
    bible_path = output_dir / "bible.md"
    enriched_path = output_dir / "outline_enriched.json"
    manifest_path = output_dir / "manifest.json"
    pipeline_log = output_dir / "pipeline.log"

    print(f"\n{'='*60}")
    print(f"Full Pipeline: {args.topic}")
    print(f"Output: {output_dir}")
    print(f"{'='*60}")

    # ── Stage 1: Outline ──
    if not args.skip_outline and not outline_path.exists():
        cmd = [sys.executable, str(SCRIPTGEN_DIR / "gen_outline.py"),
               args.topic,
               "--episodes", str(args.episodes),
               "--characters", str(args.characters),
               "--output", str(outline_path)]
        if args.era:
            cmd.extend(["--era", args.era])
        if not _run_stage("1. Outline", cmd, pipeline_log):
            sys.exit(1)
    elif outline_path.exists():
        print(f"\n[SKIP 1] Outline exists: {outline_path}")
    else:
        print(f"\n[SKIP 1] --skip-outline specified")
        if not outline_path.exists():
            print(f"ERROR: outline.json missing and --skip-outline set")
            sys.exit(1)

    # ── Stage 2: Bible ──
    if not args.skip_bible and not bible_path.exists():
        cmd = [sys.executable, str(SCRIPTGEN_DIR / "gen_bible.py"),
               str(outline_path),
               "--output", str(bible_path)]
        if not _run_stage("2. Bible (with judge)", cmd, pipeline_log):
            sys.exit(1)
    elif bible_path.exists():
        print(f"\n[SKIP 2] Bible exists: {bible_path}")
    else:
        print(f"\n[SKIP 2] --skip-bible specified")

    # ── Stage 3: Enrich ──
    if not args.skip_enrich and not enriched_path.exists():
        cmd = [sys.executable, str(SCRIPTGEN_DIR / "enrich_outline.py"),
               str(outline_path),
               "--bible", str(bible_path),
               "--output", str(enriched_path)]
        if not _run_stage("3. Enrich (sequential)", cmd, pipeline_log):
            sys.exit(1)
    elif enriched_path.exists():
        print(f"\n[SKIP 3] Enriched exists: {enriched_path}")
    else:
        print(f"\n[SKIP 3] --skip-enrich specified")

    # ── Stage 4: Manifest ──
    if not args.skip_manifest:
        cmd = [sys.executable, str(SCRIPTGEN_DIR / "gen_manifest.py"),
               str(enriched_path),
               "--bible", str(bible_path),
               "--iterative",
               "--global-judge",
               "--global-fix-rounds", str(args.global_fix_rounds),
               "--max-fix-rounds", str(args.max_fix_rounds),
               "--output", str(manifest_path)]
        if manifest_path.exists():
            cmd.append("--resume")
            print(f"\n[RESUME 4] Manifest exists, resuming from saved episodes")
        if not _run_stage("4. Manifest (iterative + global)", cmd, pipeline_log):
            print(f"[PIPELINE] Manifest stage failed but partial may be saved")
            sys.exit(1)
    else:
        print(f"\n[SKIP 4] --skip-manifest specified")

    # ── Done ──
    print(f"\n{'='*60}")
    print(f"Pipeline DONE!")
    print(f"  Outline:  {outline_path}")
    print(f"  Bible:    {bible_path}")
    print(f"  Enriched: {enriched_path}")
    print(f"  Manifest: {manifest_path}")
    print(f"  Log:      {pipeline_log}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
