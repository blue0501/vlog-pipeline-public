"""
视频下载 & 分发脚本
====================
从 vlog VPS 下载生成好的剧集，自动分类到各平台上传目录。

用法:
  python scripts/distribute.py                              # 交互模式 (推荐)
  python scripts/distribute.py ep_chibi --series "曹操不打赤壁"  # 直接指定
  python scripts/distribute.py --skip-download              # 跳过下载
  python scripts/distribute.py --skip-merge                 # 不合并长视频

流程:
  1. 扫描 VPS，列出可用系列，等待选择
  2. SCP 从 VPS 下载 tar.gz (仅含 MP4)
  3. 解压到本地 BASE_DIR/episodes_{prefix}/
  4. 复制单集 → upload_douyin/pending/
  5. FFmpeg 合并完整版 → upload_bilibili/pending/
  6. 生成 upload_info.json (从 manifest 读取标题/描述)
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

# ── 配置 ─────────────────────────────────────────────────────
BASE_DIR = Path(os.getenv("VLOG_UPLOAD_BASE_DIR", "uploads")).expanduser()
VPS_HOST = os.getenv("VLOG_VPS_TARGET") or (
    f"{os.getenv('VLOG_VPS_USER', 'root')}@{os.getenv('VLOG_VPS_HOST')}"
    if os.getenv("VLOG_VPS_HOST")
    else ""
)
VPS_PEM = os.getenv("VLOG_VPS_PEM", "")
DOCKER_CONTAINER = "vlog-pipeline"
DOCKER_DATA = "/app/data/mirofish"
REMOTE_MANIFEST_DIR = f"{DOCKER_DATA}/uploads"
MANIFEST_DIR = Path(__file__).resolve().parent.parent / "resources" / "mirofish"


def run(cmd, **kwargs):
    """Run a shell command, print it, and return output."""
    print(f"  > {cmd}")
    result = subprocess.run(
        cmd,
        shell=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )
    if result.returncode != 0 and result.stderr:
        print(f"  [WARN] {result.stderr.strip()}")
    return result


# ── Manifest 索引 ─────────────────────────────────────────────


def _load_manifest_index() -> dict:
    """扫描本地 manifest 文件，建立 prefix → {series, manifest_path} 映射。"""
    index = {}
    if not MANIFEST_DIR.exists():
        return index
    for d in MANIFEST_DIR.iterdir():
        if not d.is_dir():
            continue
        for mf in d.glob("manifest*.json"):
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
                eps = data.get("episodes", [])
                if eps:
                    ep_prefix = "_".join(eps[0]["id"].rsplit("_", 1)[:-1])
                    index[ep_prefix] = {
                        "series": data.get("series", d.name),
                        "manifest": mf,
                    }
            except Exception:
                pass
    return index


def _load_remote_manifest_index() -> dict:
    """Scan VPS manifests and build prefix -> metadata mapping."""
    if not VPS_HOST or not VPS_PEM:
        return {}

    cmd = (
        f'ssh -i "{VPS_PEM}" -o StrictHostKeyChecking=no {VPS_HOST} '
        f'"docker exec {DOCKER_CONTAINER} sh -lc '
        f"\'find {REMOTE_MANIFEST_DIR} -maxdepth 1 -type f -name \\\"manifest*.json\\\" | sort\'\""
    )
    r = run(cmd, timeout=30)
    if r.returncode != 0:
        return {}

    index = {}
    for remote_manifest in r.stdout.splitlines():
        remote_manifest = remote_manifest.strip()
        if not remote_manifest:
            continue
        read_cmd = (
            f'ssh -i "{VPS_PEM}" -o StrictHostKeyChecking=no {VPS_HOST} '
            f'"docker exec {DOCKER_CONTAINER} cat {remote_manifest}"'
        )
        read_result = run(read_cmd, timeout=30)
        if read_result.returncode != 0 or not read_result.stdout.strip():
            continue
        try:
            info = json.loads(read_result.stdout)
        except json.JSONDecodeError:
            continue
        episodes = info.get("episodes", [])
        if episodes:
            prefix = "_".join(episodes[0]["id"].rsplit("_", 1)[:-1])
            index[prefix] = {
                "series": info.get("series", ""),
                "remote_manifest": remote_manifest,
            }
    return index


# ── VPS 扫描 ──────────────────────────────────────────────────


def scan_vps_series(max_items: int = 10) -> list[dict]:
    """扫描 VPS 上的系列，返回 [{prefix, count, series, manifest}, ...]。"""
    if not VPS_HOST or not VPS_PEM:
        print("  [ERROR] Set VLOG_VPS_HOST or VLOG_VPS_TARGET, plus VLOG_VPS_PEM, before scanning VPS series.")
        return []

    print(f"Scanning VPS ({VPS_HOST})...\n")
    cmd = (
        f'ssh -i "{VPS_PEM}" -o StrictHostKeyChecking=no {VPS_HOST} '
        f'"docker exec {DOCKER_CONTAINER} bash -c '
        f"'ls -d {DOCKER_DATA}/ep_*/ 2>/dev/null | xargs -I{{}} basename {{}}'"
        f'"'
    )
    r = run(cmd, timeout=30)
    if r.returncode != 0 or not r.stdout.strip():
        print("  VPS 上没有找到任何系列。")
        return []

    # Group by prefix
    folders = r.stdout.strip().split("\n")
    groups = {}
    for f in folders:
        f = f.strip()
        if not f:
            continue
        m = re.match(r"^(ep_.+?)_(\d+)$", f)
        if m:
            prefix = m.group(1)
            if prefix not in groups:
                groups[prefix] = 0
            groups[prefix] += 1

    # Match with local manifests first, then VPS manifests as fallback.
    manifest_index = _load_manifest_index()
    remote_manifest_index = _load_remote_manifest_index()

    result = []
    for prefix, count in sorted(groups.items()):
        info = manifest_index.get(prefix, {})
        remote_info = remote_manifest_index.get(prefix, {})
        result.append(
            {
                "prefix": prefix,
                "count": count,
                "series": info.get("series", "") or remote_info.get("series", ""),
                "manifest": info.get("manifest"),
                "remote_manifest": remote_info.get("remote_manifest"),
            }
        )

    # 最新的排前面 (按集数多的优先，或按名称倒序)
    result.sort(key=lambda x: x["count"], reverse=True)
    return result[:max_items]


def interactive_select(series_list: list[dict]) -> dict:
    """显示编号列表，等待用户选择，返回选中的 series info。"""
    print(f"\n  可用系列 (共 {len(series_list)} 个):\n")
    print(f"  {'#':<4} {'Prefix':<20} {'Episodes':<10} Series")
    print(f"  {'-'*70}")
    for i, s in enumerate(series_list, 1):
        name = s["series"] or "(未匹配 manifest)"
        print(f"  {i:<4} {s['prefix']:<20} {s['count']:<10} {name}")

    print()
    while True:
        try:
            choice = input("  请选择编号 (输入数字): ").strip()
            if not choice:
                continue
            idx = int(choice) - 1
            if 0 <= idx < len(series_list):
                selected = series_list[idx]
                print(
                    f"\n  >> 已选择: {selected['prefix']} ({selected['series'] or selected['prefix']})"
                )
                return selected
            else:
                print(f"  请输入 1-{len(series_list)} 之间的数字")
        except ValueError:
            print("  请输入数字")
        except (KeyboardInterrupt, EOFError):
            print("\n  已取消")
            sys.exit(0)


# ── 下载 & 解压 ──────────────────────────────────────────────


def step_download(prefix: str, base_dir: Path) -> Path:
    """Step 1: SSH into VPS, tar the MP4s, SCP down."""
    tar_name = f"episodes_{prefix}.tar.gz"
    local_tar = base_dir / tar_name
    remote_tar = f"/tmp/{tar_name}"

    print(f"\n{'='*60}")
    print(f"[1] 打包 & 下载  {prefix}")
    print(f"{'='*60}")

    pack_cmd = (
        f'ssh -i "{VPS_PEM}" -o StrictHostKeyChecking=no {VPS_HOST} '
        f'"docker exec {DOCKER_CONTAINER} bash -c '
        f"'cd {DOCKER_DATA} && tar czf /tmp/{tar_name} {prefix}_*/{prefix}_*.mp4' "
        f'&& docker cp {DOCKER_CONTAINER}:/tmp/{tar_name} {remote_tar}"'
    )
    run(pack_cmd, timeout=120)

    print(f"\n  下载中... (大文件可能需要几分钟)")
    dl_cmd = (
        f'scp -i "{VPS_PEM}" -o StrictHostKeyChecking=no '
        f'{VPS_HOST}:{remote_tar} "{local_tar}"'
    )
    run(dl_cmd, timeout=3600)

    if not local_tar.exists():
        print("  [ERROR] 下载失败!")
        sys.exit(1)

    size_mb = local_tar.stat().st_size / 1024 / 1024
    print(f"  下载完成: {local_tar} ({size_mb:.1f} MB)")
    return local_tar


def step_download_manifest(prefix: str, remote_manifest: str, base_dir: Path):
    """Download the matched VPS manifest when it is missing locally."""
    manifest_dir = base_dir / "_downloaded_manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    local_manifest = manifest_dir / f"{prefix}.json"
    remote_copy = f"/tmp/{prefix}_manifest.json"

    print(f"\n{'='*60}")
    print(f"[manifest] 涓嬭浇 VPS manifest  {prefix}")
    print(f"{'='*60}")

    copy_cmd = (
        f'ssh -i "{VPS_PEM}" -o StrictHostKeyChecking=no {VPS_HOST} '
        f'"docker cp {DOCKER_CONTAINER}:{remote_manifest} {remote_copy}"'
    )
    run(copy_cmd, timeout=30)

    dl_cmd = (
        f'scp -i "{VPS_PEM}" -o StrictHostKeyChecking=no '
        f'{VPS_HOST}:{remote_copy} "{local_manifest}"'
    )
    r = run(dl_cmd, timeout=120)
    if r.returncode != 0 or not local_manifest.exists():
        print("  [WARN] manifest 涓嬭浇澶辫触")
        return None

    print(f"  OK manifest -> {local_manifest}")
    return local_manifest


def step_extract(prefix: str, tar_path: Path, base_dir: Path) -> Path:
    """Step 2: Extract tar.gz to episodes dir."""
    out_dir = base_dir / f"episodes_{prefix}"

    print(f"\n{'='*60}")
    print(f"[2] 解压到  {out_dir}")
    print(f"{'='*60}")

    out_dir.mkdir(parents=True, exist_ok=True)

    with tarfile.open(tar_path, "r:gz") as tf:
        for member in tf.getmembers():
            if member.name.endswith(".mp4"):
                member.name = Path(member.name).name
                tf.extract(member, out_dir)

    mp4s = sorted(out_dir.glob(f"{prefix}_*.mp4"))
    print(f"  解压完成: {len(mp4s)} 个视频")
    for f in mp4s:
        print(f"    {f.name}  ({f.stat().st_size / 1024 / 1024:.1f} MB)")

    return out_dir


# ── 分发 ──────────────────────────────────────────────────────


def step_distribute_douyin(prefix: str, episodes_dir: Path, upload_dirs: dict):
    """Step 3: Copy individual episodes to Douyin pending."""
    print(f"\n{'='*60}")
    print(f"[3] 分发短视频 -> 抖音 pending")
    print(f"{'='*60}")

    dest = upload_dirs["douyin"]
    dest.mkdir(parents=True, exist_ok=True)

    mp4s = sorted(episodes_dir.glob(f"{prefix}_*.mp4"))
    for f in mp4s:
        dst = dest / f.name
        if dst.exists():
            print(f"  [skip] {f.name} (已存在)")
            continue
        shutil.copy2(f, dst)
        print(f"  OK {f.name} -> douyin/pending/")

    print(f"  共 {len(mp4s)} 集 -> 抖音")


def step_merge_and_distribute(
    prefix: str, series_name: str, episodes_dir: Path, upload_dirs: dict
):
    """Step 4: FFmpeg concat -> full video -> Bilibili."""
    print(f"\n{'='*60}")
    print(f"[4] 合并完整版 -> B站")
    print(f"{'='*60}")

    mp4s = sorted(episodes_dir.glob(f"{prefix}_*.mp4"))
    if len(mp4s) < 2:
        print("  [skip] 不足2集，无需合并")
        return

    full_name = f"{series_name}_完整版.mp4"

    concat_list = episodes_dir / "concat.txt"
    with open(concat_list, "w", encoding="utf-8") as f:
        for mp4 in mp4s:
            safe_path = str(mp4.resolve()).replace("\\", "/")
            f.write(f"file '{safe_path}'\n")

    full_path = episodes_dir / full_name
    print(f"  合并 {len(mp4s)} 集 -> {full_name}")

    ffmpeg_cmd = (
        f'ffmpeg -y -f concat -safe 0 -i "{concat_list}" ' f'-c copy "{full_path}"'
    )
    run(ffmpeg_cmd, timeout=600)

    if not full_path.exists() or full_path.stat().st_size < 1000:
        print("  [ERROR] 合并失败!")
        return

    size_mb = full_path.stat().st_size / 1024 / 1024
    print(f"  合并完成: {full_name} ({size_mb:.1f} MB)")

    dest = upload_dirs["bilibili"]
    dest.mkdir(parents=True, exist_ok=True)
    dst = dest / full_name
    if dst.exists():
        print(f"  [skip] bilibili: {full_name} (已存在)")
    else:
        shutil.copy2(full_path, dst)
        print(f"  OK {full_name} -> bilibili/pending/")

    concat_list.unlink(missing_ok=True)


# ── Upload Info ──────────────────────────────────────────────


def step_generate_upload_info(
    prefix: str, series_name: str, manifest_path: Path, upload_dirs: dict
):
    """Step 5: Read manifest, generate upload_info.json for each platform."""
    print(f"\n{'='*60}")
    print(f"[5] 生成 upload_info.json")
    print(f"{'='*60}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    episodes = manifest.get("episodes", [])
    series = manifest.get("series", series_name)
    tags = ["三国", "AI推演", "历史", "平行宇宙", series_name]

    # 抖音: 每集一条
    douyin_info = {}
    episode_list_lines = []
    for ep in episodes:
        ep_id = ep["id"]
        filename = f"{ep_id}.mp4"
        title = ep.get("title", ep_id)
        first_narration = ""
        for slide in ep.get("slides", []):
            n = slide.get("narration", "")
            if n:
                first_narration = n[:100]
                break
        douyin_info[filename] = {
            "title": title,
            "description": first_narration,
            "tags": tags,
        }
        ep_num = ep_id.split("_")[-1]
        episode_list_lines.append(f"P{ep_num} {title}")

    info_path = upload_dirs["douyin"] / "upload_info.json"
    upload_dirs["douyin"].mkdir(parents=True, exist_ok=True)
    info_path.write_text(
        json.dumps(douyin_info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"  OK douyin/pending/upload_info.json ({len(douyin_info)} episodes)")

    # B站 & 小红书: 完整版
    full_name = f"{series_name}_完整版.mp4"
    full_desc = (
        f"{series}  |  37个AI角色 {len(episodes)}集完整版\n\n"
        + "\n".join(episode_list_lines)
        + "\n\n#AI推演 #三国 #平行历史"
    )
    long_info = {
        full_name: {
            "title": f"AI推演: {series_name} | 37个AI角色{len(episodes)}集完整版",
            "description": full_desc,
            "tags": tags,
            "episode_count": len(episodes),
        }
    }
    info_path = upload_dirs["bilibili"] / "upload_info.json"
    upload_dirs["bilibili"].mkdir(parents=True, exist_ok=True)
    existing = {}
    if info_path.exists():
        try:
            existing = json.loads(info_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    existing.update(long_info)
    info_path.write_text(
        json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"  OK bilibili/pending/upload_info.json")


# ── Main ─────────────────────────────────────────────────────


def main():
    parser = argparse.ArgumentParser(
        description="视频下载 & 分发 (直接运行进入交互模式)"
    )
    parser.add_argument("prefix", nargs="?", help="剧集前缀 (如 ep_chibi)")
    parser.add_argument("--series", help="系列名称 (如 曹操不打赤壁)")
    parser.add_argument("--manifest", type=Path, help="manifest.json 路径")
    parser.add_argument("--skip-download", action="store_true", help="跳过下载")
    parser.add_argument("--skip-merge", action="store_true", help="跳过合并长视频")
    parser.add_argument("--base-dir", type=Path, default=BASE_DIR, help="基础目录")
    args = parser.parse_args()

    base_dir = args.base_dir
    remote_manifest = None

    # ── 交互模式: 没有指定 prefix ──
    if not args.prefix:
        series_list = scan_vps_series(max_items=10)
        if not series_list:
            sys.exit(1)
        selected = interactive_select(series_list)
        args.prefix = selected["prefix"]
        if not args.series:
            # 从 manifest 取系列名，或用 prefix
            args.series = selected["series"] or args.prefix
        if not args.manifest and selected["manifest"]:
            args.manifest = selected["manifest"]
        remote_manifest = selected.get("remote_manifest")

    if not args.series:
        # 尝试从 manifest index 获取
        idx = _load_manifest_index()
        info = idx.get(args.prefix, {})
        args.series = info.get("series", args.prefix)
        if not args.manifest and info.get("manifest"):
            args.manifest = info["manifest"]

    if not args.manifest or not args.series:
        remote_idx = _load_remote_manifest_index()
        remote_info = remote_idx.get(args.prefix, {})
        if not args.series:
            args.series = remote_info.get("series", args.prefix)
        if not remote_manifest:
            remote_manifest = remote_info.get("remote_manifest")

    upload_dirs = {
        "douyin": base_dir / "upload_douyin" / "pending",
        "bilibili": base_dir / "upload_bilibili" / "pending",
    }

    episodes_dir = base_dir / f"episodes_{args.prefix}"
    tar_path = base_dir / f"episodes_{args.prefix}.tar.gz"

    print(f"\n  Series:  {args.series}")
    print(f"  Prefix:  {args.prefix}")
    print(f"  Output:  {base_dir}")

    # Step 1: Download
    if not args.skip_download:
        tar_path = step_download(args.prefix, base_dir)

    if not args.manifest and remote_manifest:
        downloaded_manifest = step_download_manifest(
            args.prefix, remote_manifest, base_dir
        )
        if downloaded_manifest:
            args.manifest = downloaded_manifest

    # Step 2: Extract
    if tar_path.exists() and not episodes_dir.exists():
        episodes_dir = step_extract(args.prefix, tar_path, base_dir)
    elif episodes_dir.exists():
        mp4s = sorted(episodes_dir.glob(f"{args.prefix}_*.mp4"))
        print(f"\n[2] 使用已有目录: {episodes_dir} ({len(mp4s)} mp4)")
    elif not args.skip_download:
        print(f"[ERROR] 下载或解压失败")
        sys.exit(1)
    else:
        print(f"[ERROR] 找不到 {episodes_dir}")
        sys.exit(1)

    # Step 3: Douyin (short videos)
    step_distribute_douyin(args.prefix, episodes_dir, upload_dirs)

    # Step 4: Merge + Bilibili/Xiaohongshu (long video)
    if not args.skip_merge:
        step_merge_and_distribute(args.prefix, args.series, episodes_dir, upload_dirs)

    # Step 5: Generate upload_info.json
    manifest_path = args.manifest
    if not manifest_path:
        # Auto-detect
        for d in MANIFEST_DIR.iterdir():
            if not d.is_dir():
                continue
            for mf in d.glob("manifest*.json"):
                try:
                    m = json.loads(mf.read_text(encoding="utf-8"))
                    eps = m.get("episodes", [])
                    if eps and eps[0].get("id", "").startswith(args.prefix):
                        manifest_path = mf
                        break
                except Exception:
                    pass
            if manifest_path:
                break

    if not manifest_path and remote_manifest:
        downloaded_manifest = step_download_manifest(
            args.prefix, remote_manifest, base_dir
        )
        if downloaded_manifest:
            manifest_path = downloaded_manifest

    if manifest_path and manifest_path.exists():
        step_generate_upload_info(args.prefix, args.series, manifest_path, upload_dirs)
    else:
        print(f"\n[5] [skip] 未找到 manifest，跳过 upload_info 生成")

    print(f"\n{'='*60}")
    print("Done!")
    print(f"{'='*60}")
    print(f"  抖音:   {upload_dirs['douyin']}")
    print(f"  B站:    {upload_dirs['bilibili']}")


if __name__ == "__main__":
    main()
