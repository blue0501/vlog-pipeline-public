# Publication Risk Report

Date: 2026-06-03

This report summarizes the current public-readiness scan for `vlog-pipeline`.

## Current Worktree

The current tracked worktree has been cleaned of the known private production defaults that were present before this packaging pass:

- Telegram chat ID
- production VPS IPs
- private Telegram proxy domain
- Cloudflare account ID and zone ID defaults
- local absolute workstation paths
- repo-root SSH private-key fallbacks
- tracked voice-sample MP3 files
- local voice-sample preference catalog

Current voice samples should stay local. The public template is `voice_samples_catalog.example.json`; local `voice_samples_catalog.json` is ignored.

## Verification Commands

Current worktree scan categories:

```powershell
git grep -I -n -E "<private-deployment-identifiers>|<private-paths>|<private-key-shapes>|<common-api-key-shapes>" -- .
```

Result during this pass: no matches.

History secret-shape scan:

```powershell
$commits = git rev-list --all
git grep -I -n -E "BEGIN (RSA |OPENSSH |EC |DSA )?PRIVATE KEY|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}" $commits -- .
```

Result during this pass: no matches.

History private-deployment scan still found older private deployment details in past commits. Affected historical paths include:

- `.codex/skills/vlog-round-launch/SKILL.md`
- `.github/workflows/deploy.yml`
- `app/config.py`
- `app/core/notifier.py`
- `app/dashboard/mcp_server.py`
- `app/mirofish/mcp_server.py`
- `app/uploader/mcp_server.py`
- `cloudflare/telegram-proxy-worker.js`
- `main.py`
- `pipeline.py`
- `pipeline_v2.py`
- `scripts/concat_videos.ps1`
- `scripts/connect_vlog.ps1`
- `scripts/distribute.py`
- `scripts/recompose.py`
- `terraform/main.tf`
- `terraform/variables.tf`
- `tests/test_config.py`

## Recommendation

Do not make the existing commit history public as-is.

Safer options:

1. Create a clean public repository from the current sanitized tree.
2. Or rewrite history with a tool such as `git filter-repo`, then run a dedicated scanner such as gitleaks or trufflehog before changing visibility.

The clean public repository path is simpler and lower risk because previous commits contain private deployment details even though no private-key or common API-key shape was found.

## Test Status

Current test command:

```powershell
python -m pytest tests -q
```

Result during this pass: `11 passed, 5 skipped`.

The skipped tests are legacy tests for modules removed from the current public package. They now skip cleanly when those modules are absent instead of failing during collection.
