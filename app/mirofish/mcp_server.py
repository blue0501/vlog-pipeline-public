"""
MiroFish MCP Server
===================
Provides tools for managing MiroFish simulations and maintaining the
OpenClaw VPS via SSH + Flask API.  Runs as a stdio MCP server,
auto-started by Claude Code.

Simulation tools:
  sim_list        — List all simulations
  sim_status      — Check run-status of a simulation
  sim_start       — Start a simulation run
  sim_stop        — Stop a running simulation
  sim_clean       — Clean run data, keep prepare files, reset to ready
  sim_export      — Export posts & comments as proper Chinese JSON

VPS maintenance tools:
  vps_memory      — Memory usage overview + top processes
  vps_disk        — Disk usage overview
  vps_processes   — List running processes (top CPU/MEM)
  vps_docker      — List Docker containers
  vps_docker_stop — Stop and remove a Docker container
  vps_logs        — Tail logs from Flask backend or simulation
  vps_run         — Run an arbitrary command on the server
  vps_env         — View or update MiroFish backend .env
  ssh_clean_host  — Remove old SSH host key
  flask_restart   — Kill & restart Flask backend on server
"""

import asyncio
import json
import os
from pathlib import Path

from fastmcp import FastMCP

# ── Constants ────────────────────────────────────────────────

HOST = os.getenv("OPENCLAW_VPS_HOST", "")
USER = os.getenv("OPENCLAW_VPS_USER", "ubuntu")
PEM = str(Path(os.getenv("OPENCLAW_VPS_PEM", "")).expanduser()) if os.getenv("OPENCLAW_VPS_PEM") else ""
FLASK_PORT = 5001
FLASK_BASE = f"http://127.0.0.1:{FLASK_PORT}"
SIM_DIR = "/root/MiroFish/backend/uploads/simulations"
FLASK_BACKEND = "/root/MiroFish/backend"

SSH_OPTS = [
    "ssh", "-i", PEM,
    "-o", "StrictHostKeyChecking=no",
    "-o", "ConnectTimeout=15",
    "-o", "BatchMode=yes",
    "-o", "UserKnownHostsFile=/dev/null",
    f"{USER}@{HOST}",
]

mcp = FastMCP("mirofish")

# ── Helpers ──────────────────────────────────────────────────


async def _ssh(cmd: str, timeout: float = 60) -> str:
    """Run a command on the remote server via SSH."""
    if not HOST:
        return "[ERROR] OPENCLAW_VPS_HOST is not configured"
    if not PEM:
        return "[ERROR] OPENCLAW_VPS_PEM is not configured"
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


async def _ssh_curl(method: str, path: str, data: dict | None = None,
                    timeout: float = 60) -> dict:
    """SSH + curl the remote Flask API, return parsed JSON."""
    url = f"{FLASK_BASE}{path}"
    if method.upper() == "GET":
        cmd = f"curl -s {url}"
    else:
        body = json.dumps(data or {})
        cmd = (
            f"curl -s -X POST {url} "
            f"-H 'Content-Type: application/json' "
            f"-d '{body}'"
        )
    raw = await _ssh(cmd, timeout=timeout)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"success": False, "error": raw}


async def _ssh_stdin(cmd: str, stdin_data: str, timeout: float = 60) -> str:
    """Run a command on remote server via SSH, piping data to stdin."""
    if not HOST:
        return "[ERROR] OPENCLAW_VPS_HOST is not configured"
    if not PEM:
        return "[ERROR] OPENCLAW_VPS_PEM is not configured"
    proc = await asyncio.create_subprocess_exec(
        *SSH_OPTS, cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(input=stdin_data.encode("utf-8")), timeout=timeout
        )
    except asyncio.TimeoutError:
        proc.kill()
        return "[ERROR] SSH command timed out"

    out = stdout.decode("utf-8", errors="replace").strip()
    err = stderr.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0 and not out:
        return f"[ERROR] exit={proc.returncode}\n{err}"
    return out


async def _local(cmd: list[str], timeout: float = 30) -> str:
    """Run a local command."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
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
        return "[ERROR] command timed out"
    out = stdout.decode("utf-8", errors="replace").strip()
    err = stderr.decode("utf-8", errors="replace").strip()
    return out or err


def _fmt(data: dict) -> str:
    """Format dict as readable JSON with Chinese preserved."""
    return json.dumps(data, ensure_ascii=False, indent=2)


# ══════════════════════════════════════════════════════════════
#  Simulation Tools
# ══════════════════════════════════════════════════════════════


@mcp.tool()
async def sim_new(name: str, requirement: str) -> str:
    """Create a new simulation by copying the clean seed. No Flask restart needed.

    Args:
        name: Short name for the sim (e.g. "sunce_alive"). Used as sim ID suffix.
        requirement: The full simulation requirement/topic text (markdown).
    """
    sim_id = f"sim_{name}"
    script = (
        "import json, shutil, os\n"
        "from datetime import datetime\n"
        f"SIM_DIR = '{SIM_DIR}'\n"
        f"seed = os.path.join(SIM_DIR, 'seed_sanguo')\n"
        f"dst = os.path.join(SIM_DIR, '{sim_id}')\n"
        "if os.path.exists(dst):\n"
        "    print('ERROR: sim already exists')\n"
        "    exit(1)\n"
        "shutil.copytree(seed, dst)\n"
        "# Update state.json with new sim_id\n"
        "sp = os.path.join(dst, 'state.json')\n"
        "with open(sp) as f:\n"
        "    s = json.load(f)\n"
        f"s['simulation_id'] = '{sim_id}'\n"
        "s['created_at'] = datetime.now().isoformat()\n"
        "s['updated_at'] = datetime.now().isoformat()\n"
        "with open(sp, 'w') as f:\n"
        "    json.dump(s, f, indent=2, ensure_ascii=False)\n"
        "# Update config with new requirement\n"
        "cp = os.path.join(dst, 'simulation_config.json')\n"
        "with open(cp) as f:\n"
        "    c = json.load(f)\n"
        f"c['simulation_requirement'] = '''{requirement}'''\n"
        f"c['simulation_id'] = '{sim_id}'\n"
        "with open(cp, 'w') as f:\n"
        "    json.dump(c, f, indent=2, ensure_ascii=False)\n"
        "print('OK')\n"
        "for fn in sorted(os.listdir(dst)):\n"
        "    print(f'  {fn}')\n"
    )
    result = await _ssh_stdin("sudo python3 /dev/stdin", script, timeout=15)
    if "ERROR" in result:
        return f"[ERROR] {result}"
    return f"Created {sim_id}\n{result}"


@mcp.tool()
async def sim_list() -> str:
    """List all MiroFish simulations with their status."""
    result = await _ssh_curl("GET", "/api/simulation/list")
    if not result.get("success"):
        return f"[ERROR] {result.get('error', 'unknown')}"

    lines = []
    for sim in result.get("data", []):
        sid = sim["simulation_id"]
        status = sim["status"]
        profiles = sim.get("profiles_count", 0)
        lines.append(f"  {sid}  status={status}  profiles={profiles}")
    header = f"Found {result.get('count', 0)} simulations:"
    return header + "\n" + "\n".join(lines)


@mcp.tool()
async def sim_status(simulation_id: str) -> str:
    """Check the run-status of a simulation (rounds, progress, actions, errors)."""
    result = await _ssh_curl("GET", f"/api/simulation/{simulation_id}/run-status")
    if not result.get("success"):
        return f"[ERROR] {result.get('error', 'unknown')}"
    return _fmt(result["data"])


@mcp.tool()
async def sim_start(simulation_id: str, max_rounds: int = 20,
                    platform: str = "parallel") -> str:
    """Start a simulation run.

    Args:
        simulation_id: The sim ID (e.g. sim_877ec34597e2)
        max_rounds: Max rounds to run (default 20)
        platform: "parallel" (both), "twitter", or "reddit"
    """
    result = await _ssh_curl("POST", "/api/simulation/start", {
        "simulation_id": simulation_id,
        "platform": platform,
        "max_rounds": max_rounds,
    })
    if not result.get("success"):
        return f"[ERROR] {result.get('error', 'unknown')}"
    d = result["data"]
    return (
        f"Started {simulation_id}\n"
        f"  PID: {d.get('process_pid')}\n"
        f"  Rounds: {d.get('total_rounds')}\n"
        f"  Twitter: {'running' if d.get('twitter_running') else 'off'}\n"
        f"  Reddit: {'running' if d.get('reddit_running') else 'off'}"
    )


@mcp.tool()
async def sim_stop(simulation_id: str) -> str:
    """Stop a running simulation."""
    result = await _ssh_curl("POST", "/api/simulation/stop", {
        "simulation_id": simulation_id,
    })
    if not result.get("success"):
        return f"[ERROR] {result.get('error', 'unknown')}"
    d = result["data"]
    return (
        f"Stopped {simulation_id}\n"
        f"  Final round: {d.get('current_round')}/{d.get('total_rounds')}\n"
        f"  Actions: {d.get('total_actions_count')}"
    )


@mcp.tool()
async def sim_clean(simulation_id: str) -> str:
    """Clean all run data for a simulation, keep only prepare files, reset to ready.

    Deletes: *.db, run_state.json, simulation.log, ipc_*/, twitter/, reddit/
    Keeps: simulation_config.json, *_profiles.*, state.json (reset to ready)
    Also restarts Flask to clear in-memory cache.
    """
    # Step 1: try to stop first (ignore errors if not running)
    await _ssh_curl("POST", "/api/simulation/stop", {
        "simulation_id": simulation_id,
    })
    await asyncio.sleep(2)

    # Step 2: delete run data via remote python script piped through stdin
    sim_path = f"{SIM_DIR}/{simulation_id}"
    clean_script = (
        "import os, shutil, json\n"
        "from datetime import datetime\n"
        f"sim_dir = '{sim_path}'\n"
        "keep = {'simulation_config.json', 'twitter_profiles.csv', 'reddit_profiles.json', 'state.json'}\n"
        "deleted = []\n"
        "for item in os.listdir(sim_dir):\n"
        "    if item not in keep:\n"
        "        path = os.path.join(sim_dir, item)\n"
        "        if os.path.isdir(path):\n"
        "            shutil.rmtree(path)\n"
        "        else:\n"
        "            os.remove(path)\n"
        "        deleted.append(item)\n"
        "sp = os.path.join(sim_dir, 'state.json')\n"
        "with open(sp) as f:\n"
        "    s = json.load(f)\n"
        "s['status'] = 'ready'\n"
        "s['error'] = None\n"
        "s['current_round'] = 0\n"
        "s['twitter_status'] = 'not_started'\n"
        "s['reddit_status'] = 'not_started'\n"
        "s['updated_at'] = datetime.now().isoformat()\n"
        "with open(sp, 'w') as f:\n"
        "    json.dump(s, f, indent=2, ensure_ascii=False)\n"
        "remaining = os.listdir(sim_dir)\n"
        "print('DELETED: ' + ', '.join(deleted) if deleted else 'NOTHING_TO_DELETE')\n"
        "print('REMAINING: ' + ', '.join(remaining))\n"
    )
    clean_result = await _ssh_stdin("sudo python3 /dev/stdin", clean_script, timeout=30)

    # Step 3: restart Flask to clear in-memory cache
    await _ssh("sudo pkill -f '/root/MiroFish/backend/.venv/bin/python run.py' || true")
    await asyncio.sleep(3)
    await _ssh(
        f"sudo bash -c 'cd {FLASK_BACKEND} && "
        f"nohup .venv/bin/python run.py > /tmp/mirofish_backend.log 2>&1 &'"
    )
    # Poll health until Flask is up (max 15s)
    health_ok = False
    for _ in range(5):
        await asyncio.sleep(3)
        health_raw = await _ssh(f"curl -s {FLASK_BASE}/health", timeout=5)
        if '"ok"' in health_raw:
            health_ok = True
            break

    # Step 4: verify run-status is clean
    verify = await _ssh(
        f"curl -s {FLASK_BASE}/api/simulation/{simulation_id}/run-status", timeout=5
    )

    status = "Flask: ok" if health_ok else f"Flask: {health_raw}"
    return f"Cleaned {simulation_id}\n{clean_result}\n{status}\nVerify: {verify}"


@mcp.tool()
async def sim_export(simulation_id: str, save_to: str = "") -> str:
    """Export simulation data as standardized JSON for vlog-pipeline.

    Fetches raw data from OpenClaw and normalizes into the standard format:
      {
        "simulation_id": "sim_xxx",
        "agent_names": {"0": "曹操", "1": "刘备", ...},
        "posts": [
          {"post_id": 1, "platform": "twitter", "name": "曹操",
           "content": "...", "round": 0,
           "comments": [{"name": "刘备", "content": "..."}]}
        ]
      }

    Args:
        simulation_id: The sim ID
        save_to: Optional local file path to save the JSON. If empty, returns as text.
    """
    # Run normalization script on the server to avoid transferring raw DBs
    normalize_script = (
        "import json, sys\n"
        "import urllib.request\n"
        f"BASE = '{FLASK_BASE}'\n"
        f"SIM_ID = '{simulation_id}'\n"
        "\n"
        "def api_get(path):\n"
        "    r = urllib.request.urlopen(f'{BASE}{path}', timeout=30)\n"
        "    return json.loads(r.read())\n"
        "\n"
        "# Build agent_names from users\n"
        "agent_names = {}\n"
        "for platform in ('twitter', 'reddit'):\n"
        "    try:\n"
        "        data = api_get(f'/api/simulation/{SIM_ID}/posts?platform={platform}')\n"
        "    except Exception:\n"
        "        continue\n"
        "    # Get user list from the detail endpoint\n"
        "    try:\n"
        "        detail = api_get(f'/api/simulation/{SIM_ID}/run-status/detail')\n"
        "    except Exception:\n"
        "        detail = {}\n"
        "\n"
        "# Try getting users from the simulation DB directly\n"
        "import sqlite3, os\n"
        f"sim_dir = '{SIM_DIR}/{simulation_id}'\n"
        "for db_name in ('twitter_simulation.db', 'reddit_simulation.db'):\n"
        "    db_path = os.path.join(sim_dir, db_name)\n"
        "    if not os.path.exists(db_path):\n"
        "        continue\n"
        "    try:\n"
        "        conn = sqlite3.connect(db_path)\n"
        "        rows = conn.execute('SELECT user_id, name FROM user').fetchall()\n"
        "        for uid, name in rows:\n"
        "            if name and str(uid) not in agent_names:\n"
        "                clean = name.rsplit('_', 1)[0] if '_' in name and name.rsplit('_', 1)[-1].isdigit() else name\n"
        "                agent_names[str(uid)] = clean\n"
        "        conn.close()\n"
        "    except Exception:\n"
        "        pass\n"
        "\n"
        "# Build posts\n"
        "posts = []\n"
        "for platform in ('twitter', 'reddit'):\n"
        "    try:\n"
        "        data = api_get(f'/api/simulation/{SIM_ID}/posts?platform={platform}')\n"
        "    except Exception:\n"
        "        continue\n"
        "    for p in data.get('data', {}).get('posts', []):\n"
        "        uid = p.get('user_id', 0)\n"
        "        name = agent_names.get(str(uid), f'Agent_{uid}')\n"
        "        comments = []\n"
        "        # Get comments for this post\n"
        "        try:\n"
        "            cdata = api_get(f'/api/simulation/{SIM_ID}/comments?platform={platform}')\n"
        "            for c in cdata.get('data', {}).get('comments', []):\n"
        "                if c.get('post_id') == p['post_id']:\n"
        "                    c_uid = c.get('user_id', 0)\n"
        "                    comments.append({\n"
        "                        'name': agent_names.get(str(c_uid), f'Agent_{c_uid}'),\n"
        "                        'content': c['content'],\n"
        "                    })\n"
        "        except Exception:\n"
        "            pass\n"
        "        posts.append({\n"
        "            'post_id': p['post_id'],\n"
        "            'platform': platform,\n"
        "            'name': name,\n"
        "            'content': p.get('content', ''),\n"
        "            'round': p.get('created_at', 0),\n"
        "            'comments': comments,\n"
        "        })\n"
        "\n"
        "result = {\n"
        "    'simulation_id': SIM_ID,\n"
        "    'agent_names': agent_names,\n"
        "    'posts': posts,\n"
        "}\n"
        "print(json.dumps(result, ensure_ascii=False))\n"
    )
    raw = await _ssh_stdin("sudo python3 /dev/stdin", normalize_script, timeout=120)

    try:
        export = json.loads(raw)
    except json.JSONDecodeError:
        return f"[ERROR] Failed to parse export:\n{raw[:500]}"

    agents = export.get("agent_names", {})
    posts = export.get("posts", [])
    summary = f"{len(agents)} agents, {len(posts)} posts"

    # Save to file if requested
    if save_to:
        save_path = Path(save_to)
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_text(
            json.dumps(export, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return f"Exported {simulation_id} ({summary}) → {save_to}"

    return (
        f"Export {simulation_id} ({summary})\n"
        f"---\n"
        f"{json.dumps(export, ensure_ascii=False, indent=2)}"
    )


# ══════════════════════════════════════════════════════════════
#  VPS Maintenance Tools
# ══════════════════════════════════════════════════════════════


@mcp.tool()
async def vps_memory() -> str:
    """Show VPS memory usage: free -h + top memory-consuming processes."""
    mem = await _ssh("free -h")
    procs = await _ssh("ps aux --sort=-%mem | head -12")
    return f"=== Memory ===\n{mem}\n\n=== Top Processes (by MEM) ===\n{procs}"


@mcp.tool()
async def vps_disk() -> str:
    """Show VPS disk usage overview."""
    df = await _ssh("df -h / /tmp")
    du = await _ssh("sudo du -sh /root/MiroFish/ /root/MiroFish/backend/uploads/ 2>/dev/null")
    return f"=== Disk ===\n{df}\n\n=== MiroFish Data ===\n{du}"


@mcp.tool()
async def vps_processes(sort_by: str = "mem") -> str:
    """List running processes sorted by CPU or memory.

    Args:
        sort_by: "mem" (default) or "cpu"
    """
    sort_flag = "-%mem" if sort_by == "mem" else "-%cpu"
    result = await _ssh(f"ps aux --sort={sort_flag} | head -20")
    return result


@mcp.tool()
async def vps_docker() -> str:
    """List all Docker containers (running and stopped)."""
    result = await _ssh("sudo docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}\t{{.Image}}'")
    return result


@mcp.tool()
async def vps_docker_stop(container_name: str) -> str:
    """Stop and remove a Docker container.

    Args:
        container_name: Name of the container to stop and remove
    """
    stop = await _ssh(f"sudo docker stop {container_name} && sudo docker rm {container_name}")
    return f"Stopped and removed: {stop}"


@mcp.tool()
async def vps_logs(target: str = "flask", lines: int = 50) -> str:
    """Tail logs from Flask backend or simulation.

    Args:
        target: "flask" for backend log, "sim" for simulation log, or a simulation_id
        lines: Number of lines to tail (default 50)
    """
    if target == "flask":
        return await _ssh(f"tail -n {lines} /tmp/mirofish_backend.log 2>/dev/null || echo 'No flask log found'")
    elif target == "sim":
        # Find latest simulation log
        return await _ssh(
            f"ls -t {SIM_DIR}/*/simulation.log 2>/dev/null | head -1 | xargs tail -n {lines} 2>/dev/null "
            f"|| echo 'No simulation log found'"
        )
    else:
        # Assume it's a simulation_id
        return await _ssh(f"tail -n {lines} {SIM_DIR}/{target}/simulation.log 2>/dev/null || echo 'No log found for {target}'")


@mcp.tool()
async def vps_run(command: str) -> str:
    """Run an arbitrary command on the OpenClaw VPS via SSH.

    Args:
        command: The shell command to execute (automatically uses sudo)
    """
    return await _ssh(command, timeout=30)


@mcp.tool()
async def vps_env(action: str = "show", key: str = "", value: str = "") -> str:
    """View or update MiroFish backend .env file.

    Args:
        action: "show" to display current .env, "set" to update a key
        key: Environment variable name (required for "set")
        value: New value (required for "set")
    """
    env_path = f"{FLASK_BACKEND}/.env"
    if action == "show":
        return await _ssh(f"sudo cat {env_path}")
    elif action == "set":
        if not key:
            return "[ERROR] key is required for set action"
        # Use python to safely update .env
        script = (
            "import re\n"
            f"path = '{env_path}'\n"
            "with open(path) as f:\n"
            "    content = f.read()\n"
            f"key, val = '{key}', '{value}'\n"
            "pattern = rf'^{key}=.*$'\n"
            "replacement = f'{key}={val}'\n"
            "if re.search(pattern, content, re.MULTILINE):\n"
            "    content = re.sub(pattern, replacement, content, flags=re.MULTILINE)\n"
            "else:\n"
            "    content += f'\\n{replacement}\\n'\n"
            "with open(path, 'w') as f:\n"
            "    f.write(content)\n"
            "print(f'Set {key}={val[:30]}...' if len(val) > 30 else f'Set {key}={val}')\n"
        )
        return await _ssh_stdin("sudo python3 /dev/stdin", script, timeout=15)
    else:
        return f"[ERROR] Unknown action: {action}. Use 'show' or 'set'."


@mcp.tool()
async def ssh_clean_host() -> str:
    """Remove old SSH host key for the configured OpenClaw server.
    Run this when SSH complains about changed host key."""
    if not HOST:
        return "[ERROR] OPENCLAW_VPS_HOST is not configured"
    result = await _local(["ssh-keygen", "-R", HOST])
    return result or "Host key removed"


@mcp.tool()
async def flask_restart() -> str:
    """Kill and restart the MiroFish Flask backend on the server.
    Also clears in-memory simulation state cache."""
    # Kill existing
    await _ssh("sudo pkill -f '/root/MiroFish/backend/.venv/bin/python run.py' || true")
    await asyncio.sleep(2)

    # Start new process
    await _ssh(
        f"sudo bash -c 'cd {FLASK_BACKEND} && "
        f"nohup .venv/bin/python run.py > /tmp/mirofish_backend.log 2>&1 &'"
    )
    await asyncio.sleep(5)

    # Health check
    health_raw = await _ssh(f"curl -s {FLASK_BASE}/health")
    try:
        health = json.loads(health_raw)
        if health.get("status") == "ok":
            return "Flask restarted successfully (health: ok)"
        return f"Flask restarted but health check returned: {health_raw}"
    except json.JSONDecodeError:
        return f"Flask restarted but health check failed: {health_raw}"


# ── Entry point ──────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run(transport="stdio", show_banner=False, log_level="ERROR")
