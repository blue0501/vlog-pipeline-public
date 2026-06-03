"""
Vlog Pipeline MCP Server
========================
Provides tools for managing a configured vlog-pipeline VPS
where MiroFish video production runs inside Docker.

Video production tools:
  vlog_status       — Check video generation status (running/idle)
  vlog_episodes     — List generated episodes with details
  vlog_manifests    — List available manifests
  vlog_run          — Start video generation from a manifest
  vlog_stop         — Stop current video generation
  vlog_logs         — Tail video generation logs
  vlog_history      — View generation history
  vlog_upload       — Upload simulation + manifest files (from local)

VPS maintenance tools:
  vlog_memory       — Memory usage overview
  vlog_disk         — Disk usage overview
  vlog_docker       — List Docker containers
  vlog_docker_logs  — Docker container logs
  vlog_ssh          — Run arbitrary command on vlog VPS
  vlog_ssh_clean    — Remove old SSH host key
"""

import asyncio
import json
import os
from pathlib import Path

from fastmcp import FastMCP

# ── Constants ────────────────────────────────────────────────

HOST = os.getenv("VLOG_VPS_HOST", "")
USER = os.getenv("VLOG_VPS_USER", "root")
PEM = str(Path(os.getenv("VLOG_VPS_PEM", "")).expanduser()) if os.getenv("VLOG_VPS_PEM") else ""
CONTAINER = "vlog-pipeline"
DASHBOARD_PORT = 8000
DASHBOARD_BASE = f"http://127.0.0.1:{DASHBOARD_PORT}"

SSH_OPTS = [
    "ssh", "-i", PEM,
    "-o", "StrictHostKeyChecking=no",
    "-o", "ConnectTimeout=15",
    "-o", "BatchMode=yes",
    "-o", "UserKnownHostsFile=/dev/null",
    f"{USER}@{HOST}",
]

mcp = FastMCP("vlog")

# ── Helpers ──────────────────────────────────────────────────


async def _ssh(cmd: str, timeout: float = 60) -> str:
    """Run a command on the vlog VPS via SSH."""
    if not HOST:
        return "[ERROR] VLOG_VPS_HOST is not configured"
    if not PEM:
        return "[ERROR] VLOG_VPS_PEM is not configured"
    proc = await asyncio.create_subprocess_exec(
        *SSH_OPTS, cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=timeout
        )
    except asyncio.TimeoutError:
        proc.kill()
        return "[ERROR] SSH command timed out"

    out = stdout.decode("utf-8", errors="replace").strip()
    err = stderr.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0 and not out:
        return f"[ERROR] exit={proc.returncode}\n{err}"
    return out


async def _docker_exec(cmd: str, timeout: float = 60) -> str:
    """Run a command inside the vlog-pipeline Docker container."""
    return await _ssh(f"docker exec {CONTAINER} {cmd}", timeout=timeout)


async def _api(method: str, path: str, timeout: float = 60) -> dict:
    """Call the dashboard API inside the container via curl."""
    url = f"{DASHBOARD_BASE}{path}"
    if method.upper() == "GET":
        cmd = f"curl -s {url}"
    else:
        cmd = f"curl -s -X POST {url}"
    raw = await _docker_exec(cmd, timeout=timeout)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"success": False, "error": raw}



def _fmt(data) -> str:
    """Format as readable JSON with Chinese preserved."""
    return json.dumps(data, ensure_ascii=False, indent=2)


# ══════════════════════════════════════════════════════════════
#  Video Production Tools
# ══════════════════════════════════════════════════════════════


@mcp.tool()
async def vlog_status() -> str:
    """Check if video generation is currently running or idle."""
    result = await _api("GET", "/api/mirofish/status")
    return _fmt(result)


@mcp.tool()
async def vlog_episodes() -> str:
    """List all generated episodes with their files and metadata."""
    result = await _api("GET", "/api/mirofish/episodes")
    return _fmt(result)


@mcp.tool()
async def vlog_manifests() -> str:
    """List available manifests (scripts) for video generation."""
    result = await _api("GET", "/api/mirofish/manifests")
    return _fmt(result)


@mcp.tool()
async def vlog_gen_manifest(
    outline_path: str,
    output_path: str = "",
    export_path: str = "",
    workers: int = 1,
    episodes: str = "",
) -> str:
    """Generate a manifest (episode scripts) using MiniMax M2.7.

    Calls scripts/gen_manifest.py locally. Serial mode (workers=1) ensures
    episode continuity. Stops on first failure to avoid broken storylines.

    Args:
        outline_path: Path to outline JSON (series name, characters, episode beats)
        output_path: Output manifest.json path (default: same dir as outline)
        export_path: Optional MiroFish export JSON for referencing AI dialogue
        workers: Parallel workers (1=serial for continuity, 2-4 for speed)
        episodes: Episode range (e.g. "1-10", "5,6,7"), empty for all
    """
    script = str(Path(__file__).resolve().parent.parent.parent / "scripts" / "gen_manifest.py")
    cmd = ["python", script, outline_path, "--workers", str(workers)]
    if output_path:
        cmd += ["--output", output_path]
    if export_path:
        cmd += ["--export", export_path]
    if episodes:
        cmd += ["--episodes", episodes]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=1200)
    except asyncio.TimeoutError:
        proc.kill()
        return "[ERROR] gen_manifest timed out (20min)"
    output = (stdout.decode("utf-8", errors="replace") + stderr.decode("utf-8", errors="replace"))
    if proc.returncode != 0:
        return f"[ERROR] exit={proc.returncode}\n{output[-500:]}"
    return output[-1000:]


@mcp.tool()
async def vlog_check_manifest(manifest_path: str, fix: bool = False) -> str:
    """Check a manifest for quality issues and optionally fix them.

    Checks:
      - Narrations with >15 chars without punctuation (TTS will read in one breath)
      - Empty slides
      - Titles too long (>55 chars for Douyin)
      - Missing narration text

    Args:
        manifest_path: Path to manifest.json
        fix: If True, auto-fix punctuation issues using rules (no API needed)
    """
    import re

    mp = Path(manifest_path)
    if not mp.exists():
        return f"[ERROR] File not found: {manifest_path}"

    data = json.loads(mp.read_text(encoding="utf-8"))
    episodes = data.get("episodes", [])
    issues = []
    fixes_made = 0
    punct = set("，。！？；：、\n")

    for ep in episodes:
        ep_id = ep.get("id", "?")
        slides = ep.get("slides", [])

        # Check empty slides
        if not slides:
            issues.append(f"{ep_id}: NO SLIDES")
            continue

        # Check title length
        title = ep.get("title", "")
        if len(title) > 55:
            issues.append(f"{ep_id}: title too long ({len(title)} chars): {title[:60]}...")

        for si, s in enumerate(slides):
            narr = s.get("narration", "")

            # Check missing narration
            if not narr.strip():
                issues.append(f"{ep_id} slide {si}: EMPTY narration")
                continue

            # Check long runs without punctuation
            run_start = 0
            run_len = 0
            for j, c in enumerate(narr):
                if c in punct:
                    if run_len > 15:
                        snippet = narr[run_start:j]
                        issues.append(f"{ep_id} slide {si}: [{run_len}字无标点] {snippet[:50]}...")

                        if fix:
                            # Rule-based fix: insert commas at natural break points
                            fixed = _auto_punctuate(snippet)
                            if fixed != snippet:
                                narr = narr[:run_start] + fixed + narr[j:]
                                s["narration"] = narr
                                fixes_made += 1
                    run_len = 0
                    run_start = j + 1
                else:
                    run_len += 1
            # Check trailing run
            if run_len > 15:
                snippet = narr[run_start:]
                issues.append(f"{ep_id} slide {si}: [{run_len}字无标点] {snippet[:50]}...")
                if fix:
                    fixed = _auto_punctuate(snippet)
                    if fixed != snippet:
                        s["narration"] = narr[:run_start] + fixed
                        fixes_made += 1

    if fix and fixes_made > 0:
        mp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = f"Checked {len(episodes)} episodes, {len(issues)} issues found"
    if fix:
        summary += f", {fixes_made} auto-fixed"
    if issues:
        return summary + "\n\n" + "\n".join(issues[:50])
    return summary + " ✓"


def _auto_punctuate(text: str) -> str:
    """Rule-based punctuation insertion for Chinese text."""
    import re
    # Common patterns that need commas
    patterns = [
        # 在"而/但/却/则/乃/若/虽/且"前加逗号
        (r'(?<=[^\s，。！？；：、])([而但却则乃若虽且])', r'，\1'),
        # 在引述动词后加冒号："说/道/言/曰/问/答/叹"
        (r'(说|道|言|曰|问|答|叹)([^，。：！？])', r'\1：\2'),
        # 四字成语/短语后加逗号（连续4个汉字无标点，后面还有内容）
        (r'([\u4e00-\u9fff]{4})(?=[\u4e00-\u9fff]{4,})', r'\1，'),
    ]
    result = text
    for pattern, replacement in patterns:
        result = re.sub(pattern, replacement, result)
    return result


@mcp.tool()
async def vlog_run(manifest: str, clean: bool = True) -> str:
    """Start video generation from a manifest.

    Automatically kills old driver processes and cleans partial files before starting.

    Args:
        manifest: Manifest filename (e.g. manifest_sunce.json)
        clean: If True (default), kill old processes and clean temp files first
    """
    manifest_path = f"/app/data/mirofish/uploads/{manifest}"

    # 0. Check manifest exists
    check = await _docker_exec(f"test -f {manifest_path} && echo OK || echo MISSING")
    if "MISSING" in check:
        return f"[ERROR] Manifest not found: {manifest_path}"

    if clean:
        # 1. Kill any existing driver processes (no ps/kill in container, use Python)
        kill_result = await _docker_exec(
            "python3 -c \""
            "import pathlib, os, signal;"
            "killed = [];"
            "[killed.append(p.name) or os.kill(int(p.name), signal.SIGKILL) "
            "for p in pathlib.Path('/proc').iterdir() "
            "if p.name.isdigit() and 'mirofish.driver' in "
            "(p/'cmdline').read_bytes().decode('utf-8','replace')];"
            "print(f'Killed {len(killed)} old processes')"
            "\""
        )

        # 2. Clean partial temp files (_clip_*, _video_only, _audio_merged)
        prefix = manifest.replace("manifest_", "").replace(".json", "")
        clean_result = await _docker_exec(
            f"find /app/data/mirofish/ep_{prefix}_*/ -name '_clip_*' -o -name '_video_only*' "
            f"-o -name '_audio_merged*' -o -name '_silence*' 2>/dev/null | xargs rm -f 2>/dev/null; "
            f"echo 'Cleaned temp files'"
        )

    # 3. Get log filename from manifest prefix
    prefix = manifest.replace("manifest_", "").replace(".json", "")
    log_file = f"/app/data/mirofish/run_{prefix}.log"

    # 4. Start driver in background
    start_cmd = (
        f"sh -c 'python -m mirofish.driver {manifest_path} "
        f"> {log_file} 2>&1 &'"
    )
    await _docker_exec(start_cmd)

    # 5. Wait a few seconds and verify it's running
    await asyncio.sleep(5)
    verify = await _docker_exec("python3 -c \"import pathlib; [print(p.name) for p in pathlib.Path('/proc').iterdir() if p.name.isdigit() and 'mirofish.driver' in (p/'cmdline').read_bytes().decode('utf-8','replace')]\" | wc -l")
    running = verify.strip() != "0"

    if running:
        # Read first few lines of log
        log_head = await _docker_exec(f"head -10 {log_file} 2>/dev/null")
        return f"Started! Log: {log_file}\n{log_head}"
    else:
        log_tail = await _docker_exec(f"tail -10 {log_file} 2>/dev/null")
        return f"[ERROR] Process exited immediately.\n{log_tail}"


@mcp.tool()
async def vlog_stop() -> str:
    """Stop any running video generation processes."""
    result = await _docker_exec(
        "python3 -c \""
        "import pathlib, os, signal;"
        "killed = [];"
        "[killed.append(p.name) or os.kill(int(p.name), signal.SIGKILL) "
        "for p in pathlib.Path('/proc').iterdir() "
        "if p.name.isdigit() and 'mirofish.driver' in "
        "(p/'cmdline').read_bytes().decode('utf-8','replace')];"
        "print(f'Stopped {len(killed)} processes')"
        "\""
    )
    return result


@mcp.tool()
async def vlog_progress(prefix: str = "") -> str:
    """Check video generation progress.

    Args:
        prefix: Episode prefix to check (e.g. "sunce", "qinshi"). Empty for auto-detect.
    """
    # Try run_state.json first (most reliable)
    run_state_raw = await _docker_exec(
        "python3 -c \"import json,pathlib; "
        "f=pathlib.Path('/app/data/mirofish/run_state.json'); "
        "print(f.read_text() if f.exists() else '{}')\""
    )
    try:
        run_state = json.loads(run_state_raw)
    except json.JSONDecodeError:
        run_state = {}

    if run_state:
        status = run_state.get("status", "unknown")
        series = run_state.get("series", "?")
        completed = run_state.get("completed", 0)
        total = run_state.get("total_episodes", 0)
        failed = run_state.get("failed", 0)
        current = run_state.get("current_episode", "?")
        pct = f"{completed}/{total} ({round(completed/total*100)}%)" if total else "?"

        # Get latest log lines
        log_tail = await _docker_exec("tail -5 /app/data/mirofish/run_*.log 2>/dev/null | tail -5")

        return (
            f"Series: {series}\n"
            f"Status: {status.upper()}\n"
            f"Progress: {pct}\n"
            f"Current: {current}\n"
            f"Failed: {failed}\n"
            f"\nLatest log:\n{log_tail}"
        )

    # Fallback: auto-detect from prefix
    if not prefix:
        return "No generation running and no run_state.json found."

    ep_count = await _docker_exec(
        f"ls -d /app/data/mirofish/ep_{prefix}_*/ 2>/dev/null | wc -l"
    )
    mp4_count = await _docker_exec(
        f"find /app/data/mirofish/ep_{prefix}_*/ -name '*.mp4' 2>/dev/null | wc -l"
    )
    log_tail = await _docker_exec(f"tail -5 /app/data/mirofish/run_{prefix}.log 2>/dev/null")

    return (
        f"Episodes: {ep_count.strip()} dirs, {mp4_count.strip()} videos\n"
        f"\nLatest log:\n{log_tail}"
    )


@mcp.tool()
async def vlog_logs(lines: int = 80) -> str:
    """Tail video generation logs.

    Args:
        lines: Number of lines to show (default 80)
    """
    result = await _api("GET", f"/api/mirofish/logs?lines={lines}")
    if isinstance(result, dict) and "logs" in result:
        return result["logs"]
    return _fmt(result)


@mcp.tool()
async def vlog_history(limit: int = 20) -> str:
    """View video generation history (recent runs).

    Args:
        limit: Max entries to return (default 20)
    """
    result = await _api("GET", f"/api/mirofish/history?limit={limit}")
    return _fmt(result)


@mcp.tool()
async def vlog_upload(manifest_json: str, simulation_json: str = "") -> str:
    """Upload manifest (required) + optional simulation export to the vlog VPS.

    Args:
        manifest_json: Local path to the manifest JSON (required)
        simulation_json: Local path to the simulation export JSON (optional)
    """
    if not HOST:
        return "[ERROR] VLOG_VPS_HOST is not configured"
    if not PEM:
        return "[ERROR] VLOG_VPS_PEM is not configured"

    man_path = Path(manifest_json)
    if not man_path.exists():
        return f"[ERROR] Manifest file not found: {manifest_json}"

    files_to_upload = [man_path]
    if simulation_json:
        sim_path = Path(simulation_json)
        if not sim_path.exists():
            return f"[ERROR] Simulation file not found: {simulation_json}"
        files_to_upload.append(sim_path)

    # SCP files to server
    upload_dir = "/tmp/mirofish_upload"
    await _ssh(f"mkdir -p {upload_dir}")

    for local_path in files_to_upload:
        proc = await asyncio.create_subprocess_exec(
            "scp", "-i", PEM,
            "-o", "StrictHostKeyChecking=no",
            "-o", "BatchMode=yes",
            "-o", "UserKnownHostsFile=/dev/null",
            str(local_path),
            f"{USER}@{HOST}:{upload_dir}/{local_path.name}",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace")
            return f"[ERROR] SCP failed for {local_path.name}: {err}"

    # Copy into Docker container's upload dir
    container_upload = "/app/data/mirofish/uploads"
    for local_path in files_to_upload:
        await _ssh(
            f"docker cp {upload_dir}/{local_path.name} {CONTAINER}:{container_upload}/{local_path.name}"
        )

    # Cleanup temp
    await _ssh(f"rm -rf {upload_dir}")

    uploaded = "\n".join(f"  {f.name}" for f in files_to_upload)
    return f"Uploaded to {CONTAINER}:{container_upload}/\n{uploaded}"


# ══════════════════════════════════════════════════════════════
#  VPS Maintenance Tools
# ══════════════════════════════════════════════════════════════


@mcp.tool()
async def vlog_memory() -> str:
    """Show vlog VPS memory usage and top processes."""
    mem = await _ssh("free -h")
    procs = await _ssh("ps aux --sort=-%mem | head -12")
    return f"=== Memory ===\n{mem}\n\n=== Top Processes ===\n{procs}"


@mcp.tool()
async def vlog_disk() -> str:
    """Show vlog VPS disk usage."""
    df = await _ssh("df -h / /tmp")
    data = await _ssh(
        f"docker exec {CONTAINER} du -sh /app/data/ /app/data/mirofish/ "
        f"/app/data/mirofish/uploads/ 2>/dev/null"
    )
    return f"=== Disk ===\n{df}\n\n=== App Data ===\n{data}"


@mcp.tool()
async def vlog_docker() -> str:
    """List Docker containers on the vlog VPS."""
    return await _ssh(
        "docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}\t{{.Image}}'"
    )


@mcp.tool()
async def vlog_docker_logs(lines: int = 50) -> str:
    """Show Docker container logs for vlog-pipeline.

    Args:
        lines: Number of lines to tail (default 50)
    """
    return await _ssh(f"docker logs --tail {lines} {CONTAINER} 2>&1")


@mcp.tool()
async def vlog_ssh(command: str) -> str:
    """Run an arbitrary command on the vlog VPS.

    Args:
        command: Shell command to execute as root
    """
    return await _ssh(command, timeout=30)


@mcp.tool()
async def vlog_ssh_clean() -> str:
    """Remove old SSH host key for the configured vlog VPS."""
    if not HOST:
        return "[ERROR] VLOG_VPS_HOST is not configured"
    proc = await asyncio.create_subprocess_exec(
        "ssh-keygen", "-R", HOST,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await proc.communicate()
    return "Host key removed"


# ── Entry point ──────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run(transport="stdio", show_banner=False, log_level="ERROR")
