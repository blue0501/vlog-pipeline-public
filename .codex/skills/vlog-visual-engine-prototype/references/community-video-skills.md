# Community Video Skill Shortlist

Use this as a starting map, not as permanent truth. Re-check primary sources before installing or depending on any tool.

## Best Fit For This Repo

### HyperFrames

- Source: https://github.com/heygen-com/hyperframes
- Docs: https://hyperframes.heygen.com/
- Install path: `npx hyperframes skills --codex` or `npx skills add heygen-com/hyperframes`
- Fit: strong for AI-agent-authored HTML videos, knowledge cards, captions, animated timelines, simple data visualizations, and explainer clips.
- Why it fits: HTML/CSS/JS is easier for agents to author than React/TSX; deterministic frame capture matches our need for repeatable local rendering.
- Constraints: Node.js 22+ and FFmpeg required. Treat as experimental until a local proof renders reliably on Windows/WSL.
- Local note: avoid running multiple `npx hyperframes ...` commands in parallel on Windows; npm cache extraction can emit tar warnings. When parsing `--json`, redirect stderr away from stdout.
- Useful skill ideas to borrow: design.md first, narration/script/storyboard gates, layout-before-animation, data attributes for timing, lint/inspect/validate loop, transcript-to-caption workflow.

### Frontend Slides

- Source: https://github.com/zarazhangrui/frontend-slides
- Fit: strong for slide-style knowledge episodes and PPT-to-web-slide conversion.
- Why it fits: single-file HTML slides, no heavy runtime, curated styles, and PowerPoint extraction map well to "knowledge points + voiceover".
- Constraint: it is presentation-first, not video-first; pair with MiniMax TTS and FFmpeg/HyperFrames for final MP4.

### Claude Code Video Toolkit

- Source: https://github.com/digitalsamba/claude-code-video-toolkit
- Fit: strong reference architecture for full agent video production.
- Why it fits: separates Remotion, FFmpeg, voice, image, music, screen recording, MoviePy, and cloud GPU concerns into skills.
- Constraint: assumes providers such as ElevenLabs, Qwen, LTX, RunPod/Modal. For this repo, borrow structure but replace provider calls with MiniMax and local renderers.

## Useful But Not Default

### Remotion Skills

- Source: https://github.com/remotion-dev/remotion/tree/main/packages/skills
- Fit: mature programmatic video rendering when React/TSX is acceptable.
- Constraint: heavier authoring surface than HyperFrames and licensing must be checked for the intended commercial context.

### claude-shorts

- Source: https://github.com/AgriciDaniel/claude-shorts
- Fit: useful reference for transcript-first short-video extraction, word-level captions, segment scoring, boundary snapping, and platform export settings.
- Constraint: built for editing existing long videos, not generating history episodes from knowledge packets.

### ppt-to-video-workflow

- Source: https://github.com/jkf87/ppt-yt-gen
- Registry: https://skills.rest/skill/ppt-to-video-workflow
- Fit: useful reference for converting PPTX/JSON slides to narrated video with subtitles and FFmpeg.
- Constraint: early/community skill; inspect scripts before adopting.

### Weftly Editing Skills

- Source: https://github.com/woven-record-media/weftly-plugins
- Fit: useful reference for local transcript-driven edit decisions and the split between "identify" and "execute".
- Constraint: geared toward editing recordings and may depend on Weftly for transcription flows.

### Watch Video Skill

- Source: https://github.com/Newuxtreme/watch-video-skill
- Fit: useful for style mining: transcript plus sampled frames lets an agent study a reference video before making our own.
- Constraint: analysis-side skill, not a renderer.

### HeyGen Skills

- Source: https://github.com/heygen-com/skills
- Fit: avatar/talking-head workflows and agent-facing install/auth patterns.
- Constraint: requires HeyGen API/MCP and does not match the current MiniMax-only assumption.

### Codeywood

- Source: https://github.com/kaigani/codeywood
- Site: https://codeywood.com/
- Fit: good reference for modular story-generation skills and quality gates.
- Constraint: currently oriented toward Claude, fal.ai, image/video providers such as Kling/Veo, not our MiniMax-only stack.

## Adaptation Rule For vlog-pipeline

Borrow workflow structure before provider choices:

1. Knowledge packet or source extraction.
2. Script/narration document.
3. Natural MiniMax TTS.
4. Transcript/cue/timeline mapping.
5. Deterministic local render.
6. FFmpeg composition.
7. Visual/sync validation.

Do not import a community skill wholesale into production. Prototype in `app/data/visual_engine_prototypes/<date>/`, then promote only the pieces that improve our existing pipeline.
