# vlog-pipeline

AI history short-video production pipeline with script generation, manifest-based rendering, TTS, FFmpeg composition, and MCP-powered operations.

This repository grew out of a real production workflow for short-form historical videos. The public shape is intentionally focused on the reusable engineering pieces: structured story sources, script generation, video manifests, local rendering, operational dashboards, and agent-friendly MCP tools for checking and advancing long-running jobs.

## What It Does

- Reads historical story pools from `app/stories/*.json`.
- Generates outlines, story bibles, manifests, and consistency reports.
- Renders MiroFish-style videos from manifests using cards, image frames, TTS, and FFmpeg.
- Exposes dashboard and MCP surfaces for production status, logs, manifests, and run control.
- Provides uploader workflow scaffolding for social-platform queues without bundling private cookies or account state.

## Architecture

```text
story pool
  -> scriptgen outline/bible/manifest
  -> MiroFish renderer
  -> generated frames + narration
  -> FFmpeg video output
  -> upload queues
  -> MCP/dashboard operations
```

Key directories:

- `app/stories/` - source story pools.
- `app/scriptgen/` - outline, bible, manifest, and quality-check pipeline.
- `app/mirofish/` - manifest-driven video renderer and simulation tooling.
- `app/dashboard/` - local dashboard and MCP server for video production operations.
- `app/uploader/` - upload queue and browser-automation helpers.
- `.codex/skills/` - repo-local agent workflows for daily checks and round launches.
- `docs/` - architecture notes and public-readiness checklists.

## Local Development

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Copy the example environment file and fill in only the services you plan to use:

```powershell
Copy-Item .env.example .env
```

Run tests:

```powershell
python -m pytest tests
```

## Configuration

All private deployment values must come from environment variables, local `.env` files, or GitHub secrets and variables. Do not commit production values.

Common variables:

- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_API_BASE`, `TG_PROXY_KEY`
- `ZAI_API_KEY`, `MINIMAX_API_KEY`, `MINIMAX_AUDIO_API_KEY`, `VOLCENGINE_API_KEY`
- `VLOG_VPS_HOST`, `VLOG_VPS_USER`, `VLOG_VPS_PEM`
- `OPENCLAW_VPS_HOST`, `OPENCLAW_VPS_USER`, `OPENCLAW_VPS_PEM`
- `VLOG_UPLOAD_BASE_DIR`, `VLOG_VPS_TARGET`
- `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_ZONE_ID`, `CLOUDFLARE_DOMAIN`

## MCP Maintainer Tools

The repo contains MCP servers for agent-assisted maintenance:

- `app/dashboard/mcp_server.py` checks video-generation state, logs, manifests, Docker status, and remote commands.
- `app/mirofish/mcp_server.py` manages simulation-oriented MiroFish operations.
- `app/uploader/mcp_server.py` inspects upload queues and browser-automation status.

These tools are meant to support maintenance workflows such as daily production checks, run recovery, PR review, and release validation. They require explicit local configuration before they can access any remote system.

## Security And Privacy

Before making a fork or deployment public, review `docs/PUBLICATION_CHECKLIST.md`.

Never commit:

- `.env` or service credentials
- `*.pem` SSH private keys
- platform cookies or browser storage state
- generated videos, frames, logs, or private upload queues
- real server IPs, private domains, chat IDs, or account IDs
- generated voice sample catalogs; use `voice_samples_catalog.example.json` as the public template

## Contributing

Contributions are welcome once the public interface is stable. Start with `CONTRIBUTING.md` for setup, scope, and testing expectations.

## License

MIT. See `LICENSE`.
