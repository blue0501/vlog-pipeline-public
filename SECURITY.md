# Security Policy

## Supported Versions

This repository is early-stage public packaging work. Security fixes should target `main` unless a release branch is introduced.

## Reporting A Vulnerability

Please do not open a public issue containing credentials, cookies, private logs, server addresses, or account identifiers.

Report privately to the maintainer through the contact method listed on the GitHub profile. Include:

- affected file or workflow
- reproduction steps
- impact
- whether any credential or private deployment data may be exposed

## Secret Handling

Never commit:

- `.env`, `app/.env`, or service credentials
- SSH private keys such as `*.pem`
- Bilibili, Douyin, YouTube, Telegram, Cloudflare, Alicloud, or model-provider secrets
- browser cookies, Playwright storage state, or uploader session data
- generated production logs, videos, frames, or private upload queues

Use `.env.example`, GitHub Actions secrets, and GitHub Actions variables for configuration.
