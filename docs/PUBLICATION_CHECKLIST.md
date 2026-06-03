# Publication Checklist

Use this checklist before making the repository public or submitting it to an OSS support program.

## Required Before Public Release

- [ ] Confirm the GitHub repository visibility can be changed safely.
- [ ] Run a current secret scan over tracked files.
- [ ] Run a history-aware secret and private-asset scan before exposing existing commit history.
- [ ] Decide whether to publish this repository history or create a clean public repository. A clean public repository is safest if past commits contain generated logs, private deployment details, or media with unclear redistribution rights.
- [ ] Confirm `LICENSE` is the intended public license.
- [ ] Confirm `README.md` accurately describes the public project, not private production state.
- [ ] Review `docs/PUBLICATION_RISK_REPORT.md`.
- [ ] Confirm `.env.example` contains placeholders only.
- [ ] Confirm GitHub Actions use secrets and variables, not literal production values.
- [ ] Confirm Terraform defaults do not expose private account IDs, zone IDs, domains, or server IPs.
- [ ] Confirm MCP server defaults require explicit host configuration before remote access.
- [ ] Confirm generated voice samples are either removed from Git history or have redistribution-safe licenses.

## Files And Values To Keep Private

- `.env`, `app/.env`
- `*.pem`
- `bili_cookies.json`
- Playwright or browser storage state
- Dreamina credentials
- Telegram bot tokens and chat IDs
- provider API keys
- real VPS IPs and SSH usernames
- Cloudflare account IDs, zone IDs, and private domains
- generated videos, audio, frames, and logs
- local upload queues and downloaded manifests
- local voice sample catalogs and preference notes

## Known Areas To Review

- `.github/workflows/deploy.yml`
- `terraform/*.tf`
- `app/dashboard/mcp_server.py`
- `app/mirofish/mcp_server.py`
- `app/uploader/mcp_server.py`
- `scripts/distribute.py`
- `.codex/skills/*.md`
- historical tracked voice samples under `app/dashboard/static/voice_samples/`
- historical commits that previously contained `data/logs/*`

## Codex For OSS Positioning

Describe this as an active maintainer automation project for an AI short-video pipeline:

- long-running script and video generation workflows
- manifest-based rendering
- operational MCP tools
- agent-assisted daily checks, PR review, and recovery
- public packaging work that turns private production lessons into reusable OSS workflows

Avoid claiming adoption metrics that do not exist yet. Lead with real maintenance complexity, public usefulness, and the concrete workflows Codex can help maintain.
