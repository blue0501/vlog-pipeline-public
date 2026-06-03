# Contributing

Thanks for taking a look at `vlog-pipeline`.

This project is being prepared as a reusable AI video-production pipeline. Keep contributions focused on code, docs, tests, and operational workflows that can be shared safely in a public repository.

## Development Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest tests
```

Use `.env.example` as the template for local configuration. Real credentials belong only in local `.env` files, GitHub secrets, or your own deployment environment.

## Scope

Good first contribution areas:

- Improve scriptgen reliability and tests.
- Add renderer tests for manifest parsing and video metadata.
- Improve public docs and examples.
- Make MCP tools safer and more configurable.
- Add small, focused quality checks for generated manifests.

Please avoid:

- Adding service credentials, private account data, or production logs.
- Hardcoding personal paths, server IPs, domains, chat IDs, or cookies.
- Committing generated audio/video/frame output.
- Reworking unrelated modules while making a focused fix.

## Pull Request Checklist

- The change is narrow and tied to the PR goal.
- `python -m pytest tests` passes, or the PR states why a narrower check was used.
- No private values appear in tracked files.
- New configuration has safe defaults and is documented in `.env.example`.
- User-facing workflow changes are reflected in `README.md` or `docs/`.

## Maintainer Workflows

Codex or another coding agent may be used for:

- PR review
- issue triage
- release checklist generation
- MCP smoke tests
- docs cleanup
- focused refactors with tests

Agent-generated changes should still be reviewed like normal human contributions.
