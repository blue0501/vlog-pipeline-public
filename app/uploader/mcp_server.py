"""
Video Uploader MCP Server
==========================
Upload videos to social platforms (Bilibili, Douyin, etc.)
via Playwright browser automation.

Tools:
  upload_list       — List pending videos
  upload_bilibili   — Upload a video to Bilibili
  upload_douyin     — Upload a video to Douyin (TODO)
  upload_status     — Check upload history
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from fastmcp import FastMCP

# ── Constants ────────────────────────────────────────────────

BASE_DIR = Path(os.getenv("VLOG_UPLOAD_BASE_DIR", "uploads")).expanduser()
COOKIE_DIR = Path.home() / ".video-uploader"
VPS_HOST = os.getenv("VLOG_VPS_TARGET") or (
    f"{os.getenv('VLOG_VPS_USER', 'root')}@{os.getenv('VLOG_VPS_HOST')}"
    if os.getenv("VLOG_VPS_HOST")
    else ""
)
VPS_PEM = os.getenv("VLOG_VPS_PEM", "")
DOCKER_CONTAINER = "vlog-pipeline"
REMOTE_MANIFEST_DIR = "/app/data/mirofish/uploads"

_CN_NUM = {
    1: "一", 2: "二", 3: "三", 4: "四", 5: "五",
    6: "六", 7: "七", 8: "八", 9: "九", 10: "十",
    11: "十一", 12: "十二", 13: "十三", 14: "十四", 15: "十五",
    16: "十六", 17: "十七", 18: "十八", 19: "十九", 20: "二十",
}

# Platform-specific dirs
PLATFORMS = {
    "bilibili": {
        "pending": BASE_DIR / "upload_bilibili" / "pending",
        "done": BASE_DIR / "upload_bilibili" / "done",
    },
    "douyin": {
        "pending": BASE_DIR / "upload_douyin" / "pending",
        "done": BASE_DIR / "upload_douyin" / "done",
    },
    "xiaohongshu": {
        "pending": BASE_DIR / "upload_xiaohongshu" / "pending",
        "done": BASE_DIR / "upload_xiaohongshu" / "done",
    },
    "youtube": {
        "pending": BASE_DIR / "upload_youtube" / "pending",
        "done": BASE_DIR / "upload_youtube" / "done",
    },
}

# Ensure dirs exist
COOKIE_DIR.mkdir(parents=True, exist_ok=True)
for p in PLATFORMS.values():
    p["pending"].mkdir(parents=True, exist_ok=True)
    p["done"].mkdir(parents=True, exist_ok=True)

mcp = FastMCP("uploader")


# ── Helpers ──────────────────────────────────────────────────


def _move_to_done(video_path: Path, platform: str):
    """Move uploaded video to upload_{platform}/done/YYYY-MM-DD/"""
    date_str = datetime.now().strftime("%Y-%m-%d")
    dest_dir = PLATFORMS[platform]["done"] / date_str
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / video_path.name
    shutil.move(str(video_path), str(dest))
    return dest


def _log_upload(
    video_name: str, platform: str, title: str, success: bool, error: str = ""
):
    """Append upload record to history log"""
    log_file = BASE_DIR / "upload_history.jsonl"
    record = {
        "ts": datetime.now().isoformat(),
        "video": video_name,
        "platform": platform,
        "title": title,
        "success": success,
        "error": error,
    }
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _get_bili_cookies() -> list:
    """Load bilibili cookies"""
    cookie_file = COOKIE_DIR / "bili_cookies.json"
    if not cookie_file.exists():
        # Try project root fallback
        fallback = Path(__file__).resolve().parent.parent.parent / "bili_cookies.json"
        if fallback.exists():
            shutil.copy(str(fallback), str(cookie_file))
        else:
            return []
    with open(cookie_file, encoding="utf-8") as f:
        return json.load(f)


def _run(cmd: str, timeout: int = 30) -> subprocess.CompletedProcess:
    """Run a shell command and capture utf-8 output."""
    return subprocess.run(
        cmd,
        shell=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _load_manifest_titles(manifest_file: Path) -> tuple[dict, str]:
    """Load episode title mapping and series name from a manifest."""
    with open(manifest_file, encoding="utf-8") as f:
        manifest = json.load(f)

    ep_titles = {}
    for i, ep in enumerate(manifest.get("episodes", [])):
        ep_id = ep.get("id", "")
        ep_titles[ep_id] = ep.get("title", f"第{i+1}集")
    return ep_titles, manifest.get("series", "")


def _infer_prefix_from_files(files: list[Path]) -> str:
    """Infer series prefix from pending filenames like ep_xxx_01.mp4."""
    for vf in files:
        m = re.match(r"^(ep_.+?)_(\d+)$", vf.stem)
        if m:
            return m.group(1)
    return ""


def _download_remote_manifest(prefix: str) -> Path | None:
    """Download the matching manifest from VPS into _downloaded_manifests."""
    if not VPS_HOST or not VPS_PEM:
        return None

    list_cmd = (
        f'ssh -i "{VPS_PEM}" -o StrictHostKeyChecking=no {VPS_HOST} '
        f'"docker exec {DOCKER_CONTAINER} sh -lc '
        f"\'find {REMOTE_MANIFEST_DIR} -maxdepth 1 -type f -name \\\"manifest*.json\\\" | sort\'\""
    )
    result = _run(list_cmd, timeout=30)
    if result.returncode != 0:
        return None

    matched_remote = None
    for remote_manifest in result.stdout.splitlines():
        remote_manifest = remote_manifest.strip()
        if not remote_manifest:
            continue
        read_cmd = (
            f'ssh -i "{VPS_PEM}" -o StrictHostKeyChecking=no {VPS_HOST} '
            f'"docker exec {DOCKER_CONTAINER} cat {remote_manifest}"'
        )
        read_result = _run(read_cmd, timeout=30)
        if read_result.returncode != 0 or not read_result.stdout.strip():
            continue
        try:
            manifest = json.loads(read_result.stdout)
        except json.JSONDecodeError:
            continue
        episodes = manifest.get("episodes", [])
        if not episodes:
            continue
        remote_prefix = "_".join(episodes[0]["id"].rsplit("_", 1)[:-1])
        if remote_prefix == prefix:
            matched_remote = remote_manifest
            break

    if not matched_remote:
        return None

    local_dir = BASE_DIR / "_downloaded_manifests"
    local_dir.mkdir(parents=True, exist_ok=True)
    local_path = local_dir / f"{prefix}.json"
    remote_copy = f"/tmp/{prefix}_manifest.json"

    copy_cmd = (
        f'ssh -i "{VPS_PEM}" -o StrictHostKeyChecking=no {VPS_HOST} '
        f'"docker cp {DOCKER_CONTAINER}:{matched_remote} {remote_copy}"'
    )
    copy_result = _run(copy_cmd, timeout=30)
    if copy_result.returncode != 0:
        return None

    dl_cmd = (
        f'scp -i "{VPS_PEM}" -o StrictHostKeyChecking=no '
        f'{VPS_HOST}:{remote_copy} "{local_path}"'
    )
    dl_result = _run(dl_cmd, timeout=120)
    if dl_result.returncode != 0 or not local_path.exists():
        return None
    return local_path


def _resolve_manifest_path(manifest_path: str, files: list[Path]) -> Path | None:
    """Resolve a usable manifest path from explicit path, local cache, or VPS."""
    if manifest_path:
        explicit = Path(manifest_path)
        if explicit.exists():
            return explicit

    prefix = _infer_prefix_from_files(files)
    if not prefix:
        return None

    local_download = BASE_DIR / "_downloaded_manifests" / f"{prefix}.json"
    if local_download.exists():
        return local_download

    return _download_remote_manifest(prefix)


# ── Tools ────────────────────────────────────────────────────


@mcp.tool()
async def upload_list() -> str:
    """List pending videos for all platforms."""
    lines = []
    for platform, dirs in PLATFORMS.items():
        files = sorted(dirs["pending"].glob("*.mp4"))
        if files:
            lines.append(f"\n{platform} pending ({len(files)}):")
            for f in files:
                size_mb = f.stat().st_size / (1024 * 1024)
                lines.append(f"  {f.name} ({size_mb:.0f}MB)")

    if not lines:
        return "No pending videos. Put mp4 files in:\n  E:\\blue\\三国\\upload_bilibili\\pending\\\n  E:\\blue\\三国\\upload_douyin\\pending\\"
    return "\n".join(lines)


@mcp.tool()
async def upload_bilibili(
    video_path: str,
    title: str,
    description: str = "",
    tags: str = "三国,AI推演,平行宇宙",
    auto_submit: bool = True,
) -> str:
    """Upload a video to Bilibili using browser automation.

    Args:
        video_path: Full path to the mp4 file, or filename in pending/ folder
        title: Video title (max 80 chars)
        description: Video description
        tags: Comma-separated tags
        auto_submit: If True, auto-click publish. If False, keep browser open for review.
    """
    # Resolve video path: full path > bilibili/pending/ > base dir search
    vp = Path(video_path)
    if not vp.exists():
        vp = PLATFORMS["bilibili"]["pending"] / video_path
    if not vp.exists():
        # Search in base dir
        matches = list(BASE_DIR.glob(f"**/{video_path}"))
        if matches:
            vp = matches[0]
        else:
            return f"[ERROR] Video not found: {video_path}"

    cookies = _get_bili_cookies()
    if not cookies:
        return "[ERROR] No Bilibili cookies found. Run upload_bili_login first."

    size_mb = vp.stat().st_size / (1024 * 1024)
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]

    # Run Playwright upload in a thread (sync API)
    result = await asyncio.to_thread(
        _bili_upload_sync, str(vp), title, description, tag_list, cookies, auto_submit
    )

    debug = "\n".join(result.get("debug", []))
    if result.get("success"):
        dest = _move_to_done(vp, "bilibili")
        _log_upload(vp.name, "bilibili", title, True)
        return f"Uploaded to Bilibili!\n  Video: {vp.name} ({size_mb:.0f}MB)\n  Title: {title}\n  Moved to: {dest}\n\nDebug:\n{debug}"
    else:
        _log_upload(vp.name, "bilibili", title, False, result.get("error", ""))
        return f"[ERROR] Upload failed: {result.get('error', 'unknown')}\n\nDebug:\n{debug}"


@mcp.tool()
async def upload_batch(
    platform: str = "bilibili",
    manifest_path: str = "",
    series_desc: str = "",
    tags: str = "三国,AI推演,平行宇宙",
    auto_submit: bool = True,
) -> str:
    """Batch upload all pending videos for a platform, auto-matching titles from manifest.

    Scans the platform's pending/ folder, matches each filename (e.g. ep_chibi_01.mp4)
    to the manifest to find the correct title for each episode.

    Args:
        platform: "bilibili" or "douyin"
        manifest_path: Path to manifest JSON (for auto-matching episode titles)
        series_desc: Shared description for all episodes (appended to each)
        tags: Comma-separated tags
        auto_submit: If True, auto-publish each video
    """
    if platform not in PLATFORMS:
        supported = "', '".join(sorted(PLATFORMS))
        return f"[ERROR] Unknown platform: {platform}. Use '{supported}'"

    pending_dir = PLATFORMS[platform]["pending"]
    files = sorted(pending_dir.glob("*.mp4"))
    if not files:
        return f"No pending videos in {pending_dir}"

    # Load manifest for title matching
    ep_titles = {}
    series_name = ""
    resolved_manifest = _resolve_manifest_path(manifest_path, files)
    if resolved_manifest and resolved_manifest.exists():
        ep_titles, series_name = _load_manifest_titles(resolved_manifest)

    results = []
    for vf in files:
        ep_id = vf.stem
        title = ep_titles.get(ep_id, vf.stem)

        # 集数：从文件名提取数字
        try:
            ep_num = int(ep_id.rsplit("_", 1)[-1])
        except ValueError:
            ep_num = len(results) + 1
        cn_num = _CN_NUM.get(ep_num, str(ep_num))

        # 短标题: 鸡翅AI史官 · 秦始皇多活十年（二）
        # 从 series_name 提取核心主题（去掉"三国平行宇宙·"等前缀）
        topic = series_name
        for prefix in ["鸡翅AI史官 · ", "鸡翅AI史官·", "三国平行宇宙 · ", "三国平行宇宙·", "《", "》"]:
            topic = topic.replace(prefix, "")
        topic = topic.strip()

        if topic:
            full_title = f"鸡翅AI史官 · {topic}（{cn_num}）"
        else:
            full_title = f"鸡翅AI史官 · {title}（{cn_num}）"
        full_title = full_title[:55]  # 抖音限制55字

        # 描述：每集标题 + 系列描述 + 互动引导
        ep_desc = title if title != vf.stem else ""
        desc = ep_desc
        if series_desc:
            desc = f"{ep_desc}\n{series_desc}" if ep_desc else series_desc
        desc += "\n你觉得历史会怎么走？评论区聊聊👇"

        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        sync_fn = {
            "bilibili": _bili_upload_sync,
            "douyin": _douyin_upload_sync,
            "xiaohongshu": _xhs_upload_sync,
        }.get(platform)

        if sync_fn:
            cookies = []
            cookie_files = {
                "bilibili": COOKIE_DIR / "bili_cookies.json",
                "douyin": COOKIE_DIR / "douyin_cookies.json",
                "xiaohongshu": COOKIE_DIR / "xhs_cookies.json",
            }
            cf = cookie_files.get(platform)
            if cf and cf.exists():
                with open(cf, encoding="utf-8") as f:
                    cookies = json.load(f)

            r = await asyncio.to_thread(
                sync_fn, str(vf), full_title, desc, tag_list, cookies, auto_submit
            )
            debug = " | ".join(r.get("debug", [])[-3:])  # 最后3条 debug
            if r.get("success"):
                dest = _move_to_done(vf, platform)
                _log_upload(vf.name, platform, full_title, True)
                result = f"OK -> {dest.name} [{debug}]"
            else:
                _log_upload(vf.name, platform, full_title, False, r.get("error", ""))
                result = f"[ERROR] {r.get('error', 'unknown')[:40]} [{debug}]"
        else:
            result = f"[SKIP] {platform} upload not yet implemented"

        results.append(f"{vf.name}: {result}")

    return f"Batch upload ({len(files)} videos):\n" + "\n".join(results)


def _bili_upload_sync(
    video_path: str,
    title: str,
    description: str,
    tags: list,
    cookies: list,
    auto_submit: bool,
) -> dict:
    """Synchronous Playwright upload to Bilibili"""
    try:
        from playwright.sync_api import sync_playwright
        import time

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                str(COOKIE_DIR / "chrome_profile"),
                headless=False,
                channel="chrome",
                viewport={"width": 1280, "height": 900},
            )
            page = context.pages[0] if context.pages else context.new_page()

            debug_log = []

            page.goto("https://member.bilibili.com/platform/upload/video/frame")
            time.sleep(5)
            debug_log.append("1. page loaded")

            # Upload file
            file_input = page.locator('input[type="file"]').first
            file_input.set_input_files(video_path)
            debug_log.append("2. file selected")
            time.sleep(10)

            # Fill title
            try:
                title_input = page.locator('input[placeholder="请输入稿件标题"]').first
                title_input.wait_for(timeout=120000)
                time.sleep(2)
                title_input.clear()
                title_input.fill(title[:80])
                debug_log.append(f"3. title filled: {title[:30]}")
            except Exception as e:
                debug_log.append(f"3. title FAILED: {e}")
                context.close()
                return {"success": False, "error": f"Title field: {e}", "debug": debug_log}

            # 勾选"自制"
            try:
                page.evaluate("""() => {
                    const labels = document.querySelectorAll('label, span, div');
                    for (const el of labels) {
                        if (el.textContent.trim() === '自制') {
                            el.click();
                            return true;
                        }
                    }
                    return false;
                }""")
                time.sleep(1)
                debug_log.append("3.5 自制 checked")
            except:
                debug_log.append("3.5 自制 skipped")

            # Fill description
            try:
                desc_el = page.locator('.ql-editor').first
                if desc_el.is_visible():
                    desc_el.click()
                    desc_el.fill(description)
                    debug_log.append("4. description filled")
            except:
                debug_log.append("4. description skipped")

            # Add tags
            try:
                tag_input = page.locator('input[placeholder="按回车键Enter创建标签"]').first
                if tag_input.is_visible():
                    for tag in tags[:5]:
                        tag_input.fill(tag)
                        tag_input.press("Enter")
                        time.sleep(0.5)
                    debug_log.append(f"5. tags added: {tags[:5]}")
            except:
                debug_log.append("5. tags skipped")

            if auto_submit:
                try:
                    # 等视频上传完成，点"立即投稿"
                    clicked = False
                    for wait_round in range(120):  # max 10 min
                        time.sleep(5)
                        try:
                            btn = page.locator('span.submit-add').first
                            if btn.is_visible() and btn.is_enabled():
                                btn.scroll_into_view_if_needed()
                                time.sleep(2)
                                btn.click()
                                clicked = True
                                debug_log.append(f"6. submit clicked (waited {wait_round * 5}s)")
                                break
                        except:
                            pass

                    if not clicked:
                        debug_log.append("6. submit TIMEOUT")
                        context.close()
                        return {"success": False, "error": "Submit button not found", "debug": debug_log}

                    # 点击投稿后，等用户手动关闭浏览器或页面跳转（最长30分钟）
                    click_url = page.url
                    for i in range(360):  # 最长30分钟 = 360 x 5s
                        time.sleep(5)

                        if i % 12 == 0:  # 每60秒记录一次
                            try:
                                debug_log.append(f"7.{i} url={page.url[:60]}")
                            except:
                                pass

                        # 检查页面跳转或"稿件投递成功"
                        try:
                            current_url = page.url
                            if current_url != click_url:
                                debug_log.append(f"8. REDIRECT -> {current_url[:80]}")
                                time.sleep(3)
                                context.close()
                                return {"success": True, "debug": debug_log}
                            # 精确匹配成功页面文字
                            if page.locator('text=稿件投递成功').first.is_visible():
                                debug_log.append("8. 稿件投递成功")
                                time.sleep(3)
                                context.close()
                                return {"success": True, "debug": debug_log}
                        except:
                            pass

                        # 检查浏览器是否被手动关闭
                        try:
                            if page.is_closed():
                                debug_log.append("8. browser closed by user")
                                return {"success": True, "debug": debug_log}
                        except:
                            debug_log.append("8. browser closed")
                            return {"success": True, "debug": debug_log}

                    debug_log.append("9. TIMEOUT 30min - uncertain")
                    context.close()
                    return {"success": False, "error": "Upload timeout (30min), check B站 manually", "debug": debug_log}
                except Exception as e:
                    debug_log.append(f"ERROR: {e}")
                    context.close()
                    return {"success": False, "error": f"Submit failed: {e}", "debug": debug_log}

            else:
                # auto_submit=false: 保持浏览器打开5分钟
                for _ in range(30):
                    time.sleep(10)
                    try:
                        if page.is_closed():
                            break
                    except:
                        break
                try:
                    context.close()
                except:
                    pass
                return {"success": True, "debug": debug_log}

    except Exception as e:
        return {"success": False, "error": str(e)}


@mcp.tool()
async def upload_bili_login() -> str:
    """Open browser to login to Bilibili and save cookies."""
    result = await asyncio.to_thread(_bili_login_sync)
    return result


def _bili_login_sync() -> str:
    """Open browser for Bilibili login"""
    try:
        from playwright.sync_api import sync_playwright
        import time

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            context = browser.new_context()
            page = context.new_page()
            page.goto("https://www.bilibili.com")

            for i in range(60):
                time.sleep(5)
                cookies = context.cookies()
                sessdata = [c for c in cookies if c["name"] == "SESSDATA"]
                if sessdata:
                    bili_cookies = [
                        c for c in cookies if "bilibili" in c.get("domain", "")
                    ]
                    cookie_file = COOKIE_DIR / "bili_cookies.json"
                    with open(cookie_file, "w") as f:
                        json.dump(bili_cookies, f, indent=2)
                    context.close()
                    return f"Login success! Saved {len(bili_cookies)} cookies to {cookie_file}"
            context.close()
            return "[ERROR] Login timeout (5 minutes)"
    except Exception as e:
        return f"[ERROR] {e}"


@mcp.tool()
async def upload_douyin(
    video_path: str,
    title: str,
    description: str = "",
    tags: str = "三国,AI推演,平行宇宙",
    auto_submit: bool = True,
) -> str:
    """Upload a video to Douyin using browser automation.

    Args:
        video_path: Full path to the mp4 file, or filename in douyin/pending/ folder
        title: Video title
        description: Video description / 作品简介
        tags: Comma-separated tags (added as #hashtags in description)
        auto_submit: If True, auto-click publish. If False, keep browser open for review.
    """
    vp = Path(video_path)
    if not vp.exists():
        vp = PLATFORMS["douyin"]["pending"] / video_path
    if not vp.exists():
        matches = list(BASE_DIR.glob(f"**/{video_path}"))
        if matches:
            vp = matches[0]
        else:
            return f"[ERROR] Video not found: {video_path}"

    cookie_file = COOKIE_DIR / "douyin_cookies.json"
    if not cookie_file.exists():
        return "[ERROR] No Douyin cookies. Run upload_douyin_login first."
    with open(cookie_file, encoding="utf-8") as f:
        cookies = json.load(f)

    size_mb = vp.stat().st_size / (1024 * 1024)
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]

    result = await asyncio.to_thread(
        _douyin_upload_sync, str(vp), title, description, tag_list, cookies, auto_submit
    )

    debug = "\n".join(result.get("debug", []))

    if result.get("success"):
        dest = _move_to_done(vp, "douyin")
        _log_upload(vp.name, "douyin", title, True)
        return f"Uploaded to Douyin!\n  Video: {vp.name} ({size_mb:.0f}MB)\n  Title: {title}\n  Moved to: {dest}\n\nDebug:\n{debug}"
    else:
        _log_upload(vp.name, "douyin", title, False, result.get("error", ""))
        return f"[ERROR] Upload failed: {result.get('error', 'unknown')}\n\nDebug:\n{debug}"


def _douyin_upload_sync(
    video_path: str,
    title: str,
    description: str,
    tags: list,
    cookies: list,
    auto_submit: bool,
) -> dict:
    """Synchronous Playwright upload to Douyin Creator"""
    try:
        from playwright.sync_api import sync_playwright
        import time

        debug_log = []

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                str(COOKIE_DIR / "chrome_profile"),
                headless=False,
                channel="chrome",
                viewport={"width": 1280, "height": 900},
            )
            page = context.pages[0] if context.pages else context.new_page()

            page.goto("https://creator.douyin.com/creator-micro/content/upload")
            time.sleep(5)
            debug_log.append("1. page loaded")

            # Upload file
            file_input = page.locator('input[type="file"]').first
            file_input.set_input_files(video_path)
            time.sleep(8)
            debug_log.append("2. file selected")

            # Fill title
            try:
                title_input = page.locator('input[placeholder*="作品标题"]').first
                title_input.wait_for(timeout=120000)
                time.sleep(2)
                title_input.clear()
                title_input.fill(title[:55])
                debug_log.append(f"3. title filled: {title[:30]}")
            except Exception as e:
                debug_log.append(f"3. title FAILED: {e}")
                return {"success": False, "error": f"Title field: {e}", "debug": debug_log}

            # Fill description with hashtags
            try:
                desc_text = description
                if tags:
                    hashtags = " ".join(f"#{t}" for t in tags)
                    desc_text = (
                        f"{description}\n\n{hashtags}" if description else hashtags
                    )

                desc_editor = page.locator(
                    '[contenteditable="true"][data-placeholder*="简介"]'
                ).first
                desc_editor.click()
                desc_editor.fill(desc_text)
                debug_log.append("4. description filled")
            except:
                debug_log.append("4. description skipped")

            # 保存权限 → 点"不允许"
            try:
                page.evaluate(
                    """() => {
                    const labels = document.querySelectorAll('label, span');
                    for (const el of labels) {
                        if (el.textContent.trim() === '不允许') {
                            el.click();
                            return;
                        }
                    }
                }"""
                )
                debug_log.append("5. save permission: disabled")
                time.sleep(1)
            except:
                debug_log.append("5. save permission skipped")

            if auto_submit:
                try:
                    # 先等视频上传完成（检测上传进度消失）
                    debug_log.append("6. waiting for video upload...")
                    for wait_round in range(120):  # max 10 min
                        time.sleep(5)
                        try:
                            upload_status = page.evaluate("""() => {
                                // 查找所有文本节点，检测上传相关状态
                                const allText = document.body.innerText;
                                if (allText.includes('上传中') || allText.includes('uploading'))
                                    return 'uploading';
                                if (allText.includes('处理中') || allText.includes('processing'))
                                    return 'processing';
                                // 检查进度条
                                const bars = document.querySelectorAll('[class*="progress"], [role="progressbar"]');
                                for (const b of bars) {
                                    const w = b.style.width || b.getAttribute('aria-valuenow');
                                    if (w && w !== '100%' && w !== '100') return 'progress:' + w;
                                }
                                return 'ready';
                            }""")
                            if upload_status == 'ready':
                                debug_log.append(f"6. video upload ready (waited {wait_round * 5}s)")
                                break
                            if wait_round % 6 == 0:
                                debug_log.append(f"6.{wait_round}: {upload_status}")
                        except:
                            pass
                    else:
                        debug_log.append("6. upload wait timeout, proceeding anyway")

                    time.sleep(3)  # 额外等几秒确保完成

                    # 智能章节 — 暂时禁用，手动操作
                    # TODO: 研究完流程后启用 (试试吧 → 智能生成 → 知道了)
                    debug_log.append("6.5 smart chapters skipped (disabled)")

                    # 点发布按钮（JS 精确匹配 textContent === '发布'）
                    clicked = False
                    for wait_round in range(24):  # max 2 min
                        time.sleep(5)
                        try:
                            result = page.evaluate("""() => {
                                const btns = document.querySelectorAll('button');
                                for (const b of btns) {
                                    if (b.textContent.trim() === '发布') {
                                        b.click();
                                        return 'clicked';
                                    }
                                }
                                return 'not_found';
                            }""")
                            if result == 'clicked':
                                clicked = True
                                debug_log.append(f"7. publish clicked")
                                break
                        except:
                            pass

                    if not clicked:
                        debug_log.append("7. publish button TIMEOUT")
                        context.close()
                        return {"success": False, "error": "Publish button not found", "debug": debug_log}

                    # 等"发布成功"弹窗或页面跳转
                    upload_url = page.url
                    for i in range(60):  # max 5 min
                        time.sleep(5)
                        try:
                            # 检查"发布成功"弹窗
                            success_text = page.evaluate("""() => {
                                const els = document.querySelectorAll('div, span, p');
                                for (const el of els) {
                                    if (el.textContent.trim().includes('发布成功')) return true;
                                }
                                return false;
                            }""")
                            if success_text:
                                debug_log.append("8. '发布成功' popup detected")
                                time.sleep(3)
                                context.close()
                                return {"success": True, "debug": debug_log}

                            # 检查页面跳转
                            if page.url != upload_url:
                                debug_log.append(f"8. redirect -> {page.url[:60]}")
                                time.sleep(3)
                                context.close()
                                return {"success": True, "debug": debug_log}
                        except:
                            pass
                        if i % 6 == 0:
                            debug_log.append(f"8.{i}: waiting for success...")

                    debug_log.append("9. timeout 5min, assuming success")
                    context.close()
                    return {"success": True, "debug": debug_log}
                except Exception as e:
                    debug_log.append(f"ERROR: {e}")
                    context.close()
                    return {"success": False, "error": f"Submit failed: {e}", "debug": debug_log}
            else:
                for _ in range(30):
                    time.sleep(10)
                    try:
                        if page.is_closed():
                            break
                    except:
                        break
                try:
                    context.close()
                except:
                    pass
                return {"success": True}

    except Exception as e:
        return {"success": False, "error": str(e)}


@mcp.tool()
async def upload_douyin_login() -> str:
    """Open browser to login to Douyin Creator and save cookies."""
    result = await asyncio.to_thread(_douyin_login_sync)
    return result


def _douyin_login_sync() -> str:
    """Open browser for Douyin login"""
    try:
        from playwright.sync_api import sync_playwright
        import time

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            context = browser.new_context()
            page = context.new_page()
            page.goto("https://creator.douyin.com")

            for i in range(60):
                time.sleep(5)
                cookies = context.cookies()
                session = [
                    c for c in cookies if c["name"] in ("sessionid", "sessionid_ss")
                ]
                if session:
                    dy_cookies = [
                        c
                        for c in cookies
                        if any(
                            d in c.get("domain", "")
                            for d in ["douyin.com", "bytedance"]
                        )
                    ]
                    cookie_file = COOKIE_DIR / "douyin_cookies.json"
                    with open(cookie_file, "w") as f:
                        json.dump(dy_cookies, f, indent=2)
                    context.close()
                    return f"Login success! Saved {len(dy_cookies)} cookies to {cookie_file}"
            context.close()
            return "[ERROR] Login timeout (5 minutes)"
    except Exception as e:
        return f"[ERROR] {e}"


@mcp.tool()
async def upload_xiaohongshu(
    video_path: str,
    title: str,
    description: str = "",
    tags: str = "三国,AI推演,平行宇宙",
    auto_submit: bool = True,
) -> str:
    """Upload a video to Xiaohongshu using browser automation.

    Args:
        video_path: Full path to mp4, or filename in xiaohongshu/pending/
        title: Video title (max 20 chars for XHS)
        description: Video description
        tags: Comma-separated tags (added as #hashtags)
        auto_submit: If True, auto-publish
    """
    vp = Path(video_path)
    if not vp.exists():
        vp = PLATFORMS["xiaohongshu"]["pending"] / video_path
    if not vp.exists():
        matches = list(BASE_DIR.glob(f"**/{video_path}"))
        if matches:
            vp = matches[0]
        else:
            return f"[ERROR] Video not found: {video_path}"

    cookie_file = COOKIE_DIR / "xhs_cookies.json"
    if not cookie_file.exists():
        return "[ERROR] No XHS cookies. Run upload_xhs_login first."
    with open(cookie_file, encoding="utf-8") as f:
        cookies = json.load(f)

    size_mb = vp.stat().st_size / (1024 * 1024)
    tag_list = [t.strip() for t in tags.split(",") if t.strip()]

    result = await asyncio.to_thread(
        _xhs_upload_sync, str(vp), title, description, tag_list, cookies, auto_submit
    )

    if result.get("success"):
        dest = _move_to_done(vp, "xiaohongshu")
        _log_upload(vp.name, "xiaohongshu", title, True)
        return f"Uploaded to Xiaohongshu!\n  Video: {vp.name} ({size_mb:.0f}MB)\n  Title: {title}\n  Moved to: {dest}"
    else:
        _log_upload(vp.name, "xiaohongshu", title, False, result.get("error", ""))
        return f"[ERROR] Upload failed: {result.get('error', 'unknown')}"


def _xhs_upload_sync(
    video_path: str,
    title: str,
    description: str,
    tags: list,
    cookies: list,
    auto_submit: bool,
) -> dict:
    """Synchronous Playwright upload to Xiaohongshu"""
    try:
        from playwright.sync_api import sync_playwright
        import time

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                str(COOKIE_DIR / "chrome_profile"),
                headless=False,
                channel="chrome",
                viewport={"width": 1280, "height": 900},
            )
            page = context.pages[0] if context.pages else context.new_page()

            page.goto("https://creator.xiaohongshu.com/publish/publish")
            time.sleep(5)

            # Upload file
            file_input = page.locator('input[type="file"]').first
            file_input.set_input_files(video_path)
            time.sleep(8)

            # Fill title
            try:
                title_input = page.locator('input[placeholder*="填写标题"]').first
                title_input.wait_for(timeout=120000)
                time.sleep(2)
                title_input.clear()
                title_input.fill(title[:20])
            except Exception as e:
                return {"success": False, "error": f"Title field: {e}"}

            # Fill description with hashtags
            try:
                desc_text = description
                if tags:
                    hashtags = " ".join(f"#{t}" for t in tags)
                    desc_text = (
                        f"{description}\n\n{hashtags}" if description else hashtags
                    )

                desc_editor = page.locator('[contenteditable="true"]').first
                desc_editor.click()
                desc_editor.fill(desc_text)
            except:
                pass

            if auto_submit:
                try:
                    for _ in range(120):  # max 10 min
                        time.sleep(5)
                        btn = page.locator('button:has-text("发布")').first
                        if btn.is_visible() and btn.is_enabled():
                            time.sleep(2)
                            btn.click()
                            time.sleep(5)
                            context.close()
                            return {"success": True}
                    context.close()
                    return {
                        "success": False,
                        "error": "Publish button never became enabled (timeout 10min)",
                    }
                except Exception as e:
                    context.close()
                    return {"success": False, "error": f"Submit failed: {e}"}
            else:
                for _ in range(30):
                    time.sleep(10)
                    try:
                        if page.is_closed():
                            break
                    except:
                        break
                try:
                    context.close()
                except:
                    pass
                return {"success": True}

    except Exception as e:
        return {"success": False, "error": str(e)}


@mcp.tool()
async def upload_xhs_login() -> str:
    """Open browser to login to Xiaohongshu Creator and save cookies."""
    result = await asyncio.to_thread(_xhs_login_sync)
    return result


def _xhs_login_sync() -> str:
    try:
        from playwright.sync_api import sync_playwright
        import time

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=False)
            context = browser.new_context()
            page = context.new_page()
            page.goto("https://creator.xiaohongshu.com/publish/publish")

            for i in range(60):
                time.sleep(5)
                cookies = context.cookies()
                xhs = [c for c in cookies if "xiaohongshu.com" in c.get("domain", "")]
                xhs_session = [
                    c
                    for c in xhs
                    if c["name"] in ("web_session", "a1", "customerClientId")
                ]
                if len(xhs_session) >= 1:
                    cookie_file = COOKIE_DIR / "xhs_cookies.json"
                    with open(cookie_file, "w") as f:
                        json.dump(xhs, f, indent=2)
                    context.close()
                    return f"Login success! Saved {len(xhs)} cookies to {cookie_file}"
            context.close()
            return "[ERROR] Login timeout (5 minutes)"
    except Exception as e:
        return f"[ERROR] {e}"


@mcp.tool()
async def upload_status(limit: int = 20) -> str:
    """Show recent upload history.

    Args:
        limit: Max entries to show (default 20)
    """
    log_file = BASE_DIR / "upload_history.jsonl"
    if not log_file.exists():
        return "No upload history yet"

    lines = log_file.read_text(encoding="utf-8").strip().split("\n")
    recent = lines[-limit:]

    output = [f"Upload history (last {len(recent)}):"]
    for line in reversed(recent):
        r = json.loads(line)
        status = "✓" if r["success"] else "✗"
        output.append(
            f"  {status} [{r['ts'][:16]}] {r['platform']}: {r['video']} - {r['title'][:40]}"
        )
    return "\n".join(output)


# ── Entry point ──────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run(transport="stdio", show_banner=False, log_level="ERROR")
