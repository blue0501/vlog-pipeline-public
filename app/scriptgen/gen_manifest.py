"""
剧本生成器 — 用 MiniMax M2.7 三段式生成 manifest
==================================================
输入: 系列大纲 + 推演导出数据
输出: 完整的 manifest.json (20集)

三段式生成：每集 3 次 API 调用，各阶段专注不同目标
  1. 开头 (hook) — 2秒内抓住观众
  2. 中间 (conflict) — 角色对话冲突推进
  3. 结尾 (cliffhanger) — 悬念 + 互动引导

M2.7 只负责创作内容，技术字段（type/voice/highlight_agents）由代码补全。

用法:
  python scripts/gen_manifest.py outline.json --output manifest.json
  python scripts/gen_manifest.py outline.json --workers 1
"""

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from minimax_client import call_minimax

VALID_EMOTIONS = ("happy", "sad", "angry", "fearful", "disgusted", "surprised", "neutral")
TITLE_MAX_LEN = 18
TITLE_MIN_LEN = 4
WEAK_TITLE_PATTERNS = (
    "等等",
    "然后呢",
    "后来",
    "结果",
    "没想到",
    "出事了",
)

# ── 三段式 System Prompts ────────────────────────────────────

SYSTEM_HOOK = """你是一个抖音爆款历史短视频的开场编剧。你只负责写开场的第一张幻灯片。

核心目标：前2秒抓住观众！观众的手指随时准备划走，你的第一句话必须让他停下来。

规则：
1. narration 的第一句话必须是全集最炸的一句，10字以内，像抖音爆款标题
1a. 第一话尽量直接点名一个核心人物（如朱元璋/蓝玉/朱标），不要只写空泛感叹
2. 不要铺垫历史背景！直接抛冲突、抛反转、抛悬念
3. 总字数控制在40-60字，语速快，信息密度高
4. 语气口语化、有网感，像朋友在跟你爆料
5. 标点符号很重要！每句不超过15字就要有逗号或句号
6. 用[emotion]标记情感切换，标记必须从以下7个选择：
   [happy] [sad] [angry] [fearful] [disgusted] [surprised] [neutral]
   禁止使用其他标记如[laughing][excited][calm]等，只能用上面7个！

示例好开场：
- "[surprised]关羽没死！[fearful]东吴全慌了！[neutral]吕蒙连夜......"
- "[angry]曹操拍案而起：谁走漏了消息！[fearful]满朝文武没人敢吭声。"

输出严格JSON，不要markdown，只需要这3个字段：
{
  "narration": "[surprised]开场hook...[fearful]紧张部分...",
  "emotion": "surprised",
  "ink_prompt": "English ink wash painting description, dramatic moment"
}

emotion只能从以下7个选择：happy, sad, angry, fearful, disgusted, surprised, neutral"""

SYSTEM_CONFLICT = """你是一个历史短视频的对话冲突编剧。你只负责写中间的角色对话部分（2-3张幻灯片）。

核心目标：用精彩的角色对话推进剧情！观众最爱看的是"谁怼了谁"、"谁说了一句狠话"。

规则：
1. 每张卡片必须有一个核心冲突点
2. card_content 是角色原话台词，要精彩有冲击力，50字以内
3. card_comments 是其他角色的回应/反驳，1-2条，每条30字以内
4. narration 是旁白补充背景和情绪，不要重复台词内容，80-120字
5. 每3秒要有新信息量，不要拖沓
6. 语气口语化，标点每15字内必须有
7. 用[emotion]标记情感切换，至少2种，标记必须从以下7个选择：
   [happy] [sad] [angry] [fearful] [disgusted] [surprised] [neutral]
   禁止使用其他标记！

输出JSON数组（2-3个对象），不要markdown，每个对象只需要这些字段：
[
  {
    "narration": "[neutral]旁白...[angry]情绪转变...",
    "emotion": "angry",
    "card_title": "场景标题",
    "card_subtitle": "副标题",
    "card_author": "说话的角色名",
    "card_content": "角色原话(50字以内)",
    "card_comments": [{"name": "回应者", "content": "回应(30字以内)"}]
  }
]

emotion只能从以下选择：happy, sad, angry, fearful, disgusted, surprised, neutral"""

SYSTEM_ENDING = """你是一个历史短视频的结尾编剧。你只负责写最后一张幻灯片：悬念 + 观众互动。

核心目标：让观众想看下一集，并且在评论区留言！

规则：
1. 必须制造强悬念：抛出一个未解的问题、一个意外的转折、或一句让人心惊的台词
2. narration 结尾必须自然地引导观众互动，但不要生硬
3. 互动引导示例（选一种风格，不要照搬）：
   - "你觉得他会怎么选？"
   - "这个结局，你猜到了吗？"
   - "评论区留下你的看法。"
   - "如果是你，你会怎么做？"
4. 总字数60-80字，悬念感要强
5. 标点每15字内必须有，用[emotion]标记情感，标记必须从以下7个选择：
   [happy] [sad] [angry] [fearful] [disgusted] [surprised] [neutral]
   禁止使用其他标记！

输出严格JSON，不要markdown，只需要这些字段：
{
  "narration": "[neutral]旁白...[fearful]悬念...",
  "emotion": "fearful",
  "card_title": "悬念标题",
  "card_subtitle": "副标题",
  "card_author": "说话的角色名",
  "card_content": "最后一句关键台词(制造悬念)",
  "card_comments": []
}

emotion只能从以下选择：happy, sad, angry, fearful, disgusted, surprised, neutral"""


# ── Prompt 构建 ──────────────────────────────────────────────

def _base_context(outline: dict, ep_beat: dict, prev_summary: str = "", bible: str = "") -> str:
    """共享的基础上下文"""
    series = outline["series"]
    characters = outline.get("characters", [])
    ep_num = ep_beat["num"]
    beat = ep_beat["beat"]

    ctx = ""
    if bible:
        ctx += f"""【Story Bible — 全局约束，必须严格遵守】
{bible}

===

"""

    ctx += f"""系列: {series}
核心角色: {', '.join(characters)}
当前集数: 第{ep_num}集 (共{len(outline['episodes'])}集)
本集节拍: {beat}
"""

    # Layered Outline: 注入 state_before / state_after 作为 checkpoint
    state_before = ep_beat.get("state_before")
    state_after = ep_beat.get("state_after")
    if state_before or state_after:
        ctx += "\n【本集状态约束 — 必须严格遵守】\n"
        if state_before:
            ctx += f"- 本集开始时的世界状态:\n"
            for k, v in state_before.items():
                ctx += f"  · {k}: {v}\n"
        if state_after:
            ctx += f"- 本集结束时必须达到的状态（checkpoint target）:\n"
            for k, v in state_after.items():
                ctx += f"  · {k}: {v}\n"
        ctx += "  重要：本集剧情必须从 state_before 平滑过渡到 state_after，不能跳过关键变化。\n"

    if prev_summary:
        ctx += f"\n前情提要（延续剧情线，不要重复）:\n{prev_summary}\n"
    if bible:
        ctx += "\n重要: 本集内容必须符合上面 Story Bible 的 Hard Constraints 和 Timeline。不得让已死角色出现，不得重复已发生事件。\n"
    return ctx


def _build_hook_prompt(outline: dict, ep_beat: dict, prev_summary: str = "", bible: str = "") -> str:
    ctx = _base_context(outline, ep_beat, prev_summary, bible)
    return ctx + "\n请写本集的开场 hook（第1张幻灯片）。记住：第一句话10字以内，必须是最炸的！"


def _build_conflict_prompt(outline: dict, ep_beat: dict, hook_slide: dict, prev_summary: str = "", bible: str = "") -> str:
    ctx = _base_context(outline, ep_beat, prev_summary, bible)
    hook_narr = hook_slide.get("narration", "")
    ctx += f"\n已生成的开场 hook（你要接着这个写，保持连贯）:\n{hook_narr}\n"
    ctx += "\n请写本集的中间对话部分（2-3张卡片）。紧接开场 hook 展开冲突，每张卡片一个核心冲突点。"
    return ctx


def _build_ending_prompt(outline: dict, ep_beat: dict, hook_slide: dict, conflict_slides: list, prev_summary: str = "", bible: str = "") -> str:
    ctx = _base_context(outline, ep_beat, prev_summary, bible)
    hook_narr = hook_slide.get("narration", "")
    conflict_narrs = " -> ".join(s.get("narration", "")[:60] for s in conflict_slides)
    ctx += f"\n已生成的内容（你要接着写结尾，保持连贯）:\n开场: {hook_narr}\n对话: {conflict_narrs}\n"
    ctx += "\n请写本集的结尾（最后1张卡片）。制造强悬念，并自然引导观众在评论区互动。"
    return ctx


# ── 后处理：代码补全技术字段 ─────────────────────────────────

def _fix_emotion(emotion: str) -> str:
    """将非法 emotion 映射到合法值"""
    if emotion in VALID_EMOTIONS:
        return emotion
    # 常见映射
    MAP = {
        "calm": "neutral", "formal": "neutral", "deep": "neutral",
        "serious": "neutral", "confident": "neutral", "determined": "neutral",
        "calculating": "neutral", "scheming": "neutral", "commanding": "neutral",
        "resolute": "neutral", "contemplative": "neutral", "solemn": "neutral",
        "furious": "angry", "warrior": "angry", "stern": "angry",
        "defiant": "angry", "menacing": "angry", "fierce": "angry",
        "smug": "happy", "smirk": "happy", "excited": "happy",
        "triumphant": "happy", "hopeful": "happy",
        "desperate": "fearful", "anxious": "fearful", "suspicious": "fearful",
        "worried": "fearful", "shocked": "surprised",
        "grave": "sad", "resigned": "sad", "bitter": "sad",
        "sorrowful": "sad", "weary": "sad", "pensive": "sad",
        "mocking": "disgusted", "scornful": "disgusted", "contemptuous": "disgusted",
    }
    return MAP.get(emotion, "neutral")


def _extract_agents(slide: dict, characters: list[str]) -> list[str]:
    """从 slide 内容中提取出现的角色名"""
    text = slide.get("narration", "") + slide.get("card_author", "") + slide.get("card_content", "")
    for c in slide.get("card_comments", []):
        if isinstance(c, dict):
            text += c.get("name", "") + c.get("content", "")
        elif isinstance(c, str):
            text += c
    found = [c for c in characters if c in text]
    return found[:3] if found else characters[:1]


def _strip_emotions(text: str) -> str:
    return re.sub(r'\[\w+\]', '', text or '').strip()


def _split_clauses(text: str) -> list[str]:
    text = _strip_emotions(text)
    if not text:
        return []
    parts = re.split(r'[，。！？?!；;：:\n]+', text)
    return [p.strip("“”\"'·- ") for p in parts if p.strip("“”\"'·- ")]


def _truncate_title(text: str, max_len: int = TITLE_MAX_LEN) -> str:
    text = re.sub(r'\s+', '', text or '').strip("，。！？?!；;：:、")
    if len(text) <= max_len:
        return text
    cut = text[:max_len].rstrip("，。！？?!；;：:、")
    return cut or text[:max_len]


def _pick_title_character(slides: list[dict], characters: list[str]) -> str:
    counts = {}
    for slide in slides:
        for agent in slide.get("highlight_agents", []) or []:
            if agent in characters:
                counts[agent] = counts.get(agent, 0) + 1
    if counts:
        return sorted(counts.items(), key=lambda item: (-item[1], characters.index(item[0])))[0][0]
    return characters[0] if characters else ""


def _score_title_candidate(candidate: str, characters: list[str]) -> tuple[int, int]:
    score = 0
    if any(name in candidate for name in characters):
        score += 4
    if TITLE_MIN_LEN <= len(candidate) <= TITLE_MAX_LEN:
        score += 2
    if any(tok in candidate for tok in ("？", "！", ":", "：", "没", "敢", "竟", "突然", "当朝", "连夜")):
        score += 1
    if any(pattern == candidate for pattern in WEAK_TITLE_PATTERNS):
        score -= 5
    if len(candidate) < TITLE_MIN_LEN:
        score -= 3
    return score, -len(candidate)


def _build_episode_title(slides: list[dict], characters: list[str], ep_num: int) -> str:
    raw_candidates = []
    for slide in slides:
        raw_candidates.extend(_split_clauses(slide.get("narration", ""))[:2])
        if slide.get("card_content"):
            raw_candidates.extend(_split_clauses(slide.get("card_content", ""))[:1])

    seen = set()
    candidates = []
    for candidate in raw_candidates:
        candidate = _truncate_title(candidate)
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        candidates.append(candidate)

    if not candidates:
        return f"第{ep_num}集"

    best = max(candidates, key=lambda candidate: _score_title_candidate(candidate, characters))
    title_character = _pick_title_character(slides, characters)

    if title_character and title_character not in best:
        if best in WEAK_TITLE_PATTERNS or len(best) < 6:
            best = f"{title_character}{best}"
        else:
            best = f"{title_character}：{best}"

    best = _truncate_title(best)
    if len(best) < TITLE_MIN_LEN:
        return f"{title_character}出手了" if title_character else f"第{ep_num}集"
    return best


def _normalize_hook_first_sentence(slide: dict, characters: list[str]) -> dict:
    """Clamp hook opening to a punchier first clause so title extraction and TTS stay aligned."""
    narration = slide.get("narration", "")
    if not narration:
        return slide

    # Multi-emotion hooks drive segmented TTS; rewriting them here would drop
    # downstream emotion markers unless we fully re-tokenize the narration.
    if len(re.findall(r'\[\w+\]', narration)) > 1:
        return slide

    clauses = _split_clauses(narration)
    if not clauses:
        return slide

    first_clause = clauses[0]
    if len(first_clause) <= 10 and not any(p == first_clause for p in WEAK_TITLE_PATTERNS):
        return slide

    replacement = ""
    for clause in clauses[1:]:
        if len(clause) <= 10 and not any(p == clause for p in WEAK_TITLE_PATTERNS):
            replacement = clause
            break

    if not replacement:
        title_character = _pick_title_character([slide], characters)
        shortened = _truncate_title(first_clause, 10)
        if title_character and title_character not in shortened and len(title_character) + len(shortened) <= 10:
            replacement = f"{title_character}{shortened}"
        else:
            replacement = shortened

    cleaned = _strip_emotions(narration)
    remainder = cleaned[len(first_clause):].lstrip("，。！？?!；;：: ")
    if remainder:
        slide["narration"] = f"[{slide['voice'].split(':')[-2]}]{replacement}，{remainder}"
    else:
        slide["narration"] = f"[{slide['voice'].split(':')[-2]}]{replacement}"
    return slide


def _complete_slide(slide: dict, phase: str, characters: list[str]) -> dict:
    """补全技术字段：type, voice, highlight_agents"""
    # type
    if phase == "hook":
        slide["type"] = "ink_scene"
    else:
        slide["type"] = "debate_card"

    # emotion → voice
    emotion = _fix_emotion(slide.pop("emotion", "neutral"))
    slide["voice"] = f"minimax:audiobook_male_1:{emotion}:0"

    # highlight_agents
    if "highlight_agents" not in slide:
        slide["highlight_agents"] = _extract_agents(slide, characters)

    # debate_card 必要字段
    if slide["type"] == "debate_card":
        slide.setdefault("card_author", slide.get("highlight_agents", ["旁白"])[0])
        slide.setdefault("card_content", "")
        slide.setdefault("card_title", "")
        slide.setdefault("card_subtitle", "")
        # 修正 card_comments 格式：确保每项都是 dict
        comments = slide.get("card_comments", [])
        fixed = []
        for c in comments:
            if isinstance(c, dict):
                fixed.append(c)
            elif isinstance(c, str) and c.strip():
                fixed.append({"name": "旁白", "content": c})
        slide["card_comments"] = fixed

    # ink_scene 必要字段
    if slide["type"] == "ink_scene":
        slide.setdefault("ink_prompt", "English ink wash painting, dramatic historical scene")

    return slide


# ── 三段式生成 ───────────────────────────────────────────────

def _parse_json(raw: str) -> dict | list:
    """从 MiniMax 输出中提取 JSON"""
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    # 直接尝试解析
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # 搜索 JSON 数组
    m = re.search(r'\[[\s\S]*\{[\s\S]*\}[\s\S]*\]', raw)
    if m:
        try:
            return json.loads(m.group())
        except json.JSONDecodeError:
            pass

    # 搜索 JSON 对象
    m = re.search(r'\{[\s\S]*\}', raw)
    if m:
        try:
            return json.loads(m.group())
        except json.JSONDecodeError:
            pass

    raise json.JSONDecodeError("No valid JSON found", raw[:200], 0)


def generate_episode(
    outline: dict,
    ep_beat: dict,
    export_data: dict = None,
    prev_summary: str = "",
    bible: str = "",
) -> dict:
    """三段式生成单集剧本"""
    ep_num = ep_beat["num"]
    prefix = outline.get("prefix", "ep")
    characters = outline.get("characters", [])

    for attempt in range(5):
        try:
            # ── 第1段：开场 Hook ──
            hook_prompt = _build_hook_prompt(outline, ep_beat, prev_summary, bible)
            hook_raw = call_minimax(hook_prompt, system=SYSTEM_HOOK, max_tokens=196608)
            hook_slide = _parse_json(hook_raw)
            if isinstance(hook_slide, list):
                hook_slide = hook_slide[0]
            if not isinstance(hook_slide, dict):
                raise ValueError(f"hook returned {type(hook_slide).__name__}, not dict")
            hook_slide = _complete_slide(hook_slide, "hook", characters)
            hook_slide = _normalize_hook_first_sentence(hook_slide, characters)
            print(f"  [P1 hook] ep_{ep_num:02d} ok")

            # ── 第2段：对话冲突 ──
            conflict_prompt = _build_conflict_prompt(outline, ep_beat, hook_slide, prev_summary, bible)
            conflict_raw = call_minimax(conflict_prompt, system=SYSTEM_CONFLICT, max_tokens=196608)
            conflict_slides = _parse_json(conflict_raw)
            if isinstance(conflict_slides, dict):
                conflict_slides = [conflict_slides]
            conflict_slides = [s for s in conflict_slides if isinstance(s, dict)]
            if not conflict_slides:
                raise ValueError("conflict returned no valid dict slides")
            conflict_slides = [_complete_slide(s, "conflict", characters) for s in conflict_slides]
            print(f"  [P2 conflict] ep_{ep_num:02d} ok ({len(conflict_slides)} slides)")

            # ── 第3段：结尾悬念 ──
            ending_prompt = _build_ending_prompt(outline, ep_beat, hook_slide, conflict_slides, prev_summary, bible)
            ending_raw = call_minimax(ending_prompt, system=SYSTEM_ENDING, max_tokens=196608)
            ending_slide = _parse_json(ending_raw)
            if isinstance(ending_slide, list):
                ending_slide = ending_slide[0]
            if not isinstance(ending_slide, dict):
                raise ValueError(f"ending returned {type(ending_slide).__name__}, not dict")
            ending_slide = _complete_slide(ending_slide, "ending", characters)
            print(f"  [P3 ending] ep_{ep_num:02d} ok")

            # ── 组装 ──
            all_slides = [hook_slide] + conflict_slides + [ending_slide]

            title_candidate = _build_episode_title(all_slides, characters, ep_num)

            ep = {
                "id": f"{prefix}_{ep_num:02d}",
                "title": title_candidate or f"第{ep_num}集",
                "slides": all_slides,
            }

            print(f"  [OK] ep_{ep_num:02d}: {ep['title']} ({len(all_slides)} slides)")
            return ep

        except json.JSONDecodeError as e:
            print(f"  [RETRY {attempt+1}] ep_{ep_num:02d}: JSON parse failed: {e}")
            time.sleep(5)
        except Exception as e:
            print(f"  [RETRY {attempt+1}] ep_{ep_num:02d}: {e}")
            import traceback; traceback.print_exc()
            if "529" in str(e) or "overload" in str(e).lower():
                time.sleep(30)
            else:
                time.sleep(10)

    # Fallback
    return {
        "id": f"{prefix}_{ep_num:02d}",
        "title": f"第{ep_num}集",
        "slides": [],
    }


# ── Iterative Critique Loop (Pratilipi) ─────────────────────

SYSTEM_MINI_JUDGE = """你是连载剧一致性判官，专扫本集与前文的矛盾。只报严重错误（Factual/Timeline/Characterization突变），忽略细枝末节。

输出严格 JSON:
{
  "severe_count": <int>,
  "issues": [
    {"type": "Factual|Timeline|Character", "slide": <int>, "desc": "一句话", "fix_hint": "一句话修复建议"}
  ]
}

slide 字段是出问题的 slide 编号（从 0 开始）。如果是跨 slide 的全局问题，slide 填 -1。
如无严重错误，返回 {"severe_count": 0, "issues": []}。不要 markdown，不要代码块。"""


def _mini_judge_episode(ep: dict, prior_eps: list, bible: str = "") -> dict:
    """对单集做快速一致性检查，返回 {severe_count, issues}"""
    def _clean(t):
        return re.sub(r'\[\w+\]', '', t or '').strip()

    prompt = ""
    if bible:
        prompt += f"【Bible 硬约束】\n{bible[:3000]}\n\n"

    prompt += "【已通过审查的前文剧集（作为 ground truth）】\n"
    for pe in prior_eps[-8:]:  # 最多看前 8 集
        prompt += f"\n### {pe['id']}: {pe.get('title', '')}\n"
        for i, s in enumerate(pe.get('slides', [])):
            narr = _clean(s.get('narration', ''))[:80]
            author = s.get('card_author', '')
            content = _clean(s.get('card_content', ''))[:60]
            prompt += f"  slide{i}: {narr}"
            if author: prompt += f" | {author}: {content}"
            prompt += "\n"

    prompt += f"\n\n【待审查的本集】\n### {ep['id']}: {ep.get('title', '')}\n"
    for i, s in enumerate(ep.get('slides', [])):
        narr = _clean(s.get('narration', ''))[:120]
        author = s.get('card_author', '')
        content = _clean(s.get('card_content', ''))[:100]
        prompt += f"  slide{i}: {narr}"
        if author: prompt += f" | {author}: {content}"
        prompt += "\n"

    prompt += "\n扫描本集是否与 Bible 或前文矛盾。只报严重错误。"

    try:
        raw = call_minimax(prompt, system=SYSTEM_MINI_JUDGE, max_tokens=4096, temperature=0.1)
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        result = json.loads(raw)
        if "severe_count" not in result:
            result["severe_count"] = len(result.get("issues", []))
        return result
    except json.JSONDecodeError as e:
        print(f"  [WARN] mini_judge JSON parse failed: {e}")
        # 解析失败 → 保守处理，标记为需检查
        return {"severe_count": 1, "issues": [{"type": "ParseError", "desc": f"judge 输出无法解析: {str(e)[:80]}", "fix_hint": "重新生成本集"}]}
    except Exception as e:
        print(f"  [WARN] mini_judge failed: {e}")
        return {"severe_count": 0, "issues": []}


SYSTEM_SLIDE_FIX = """你是一个历史短视频编剧。你的任务是修复一张幻灯片中的矛盾，保持其他内容不变。

规则：
1. 只修改有问题的部分，保留原有的情感标记 [emotion] 和整体风格
2. narration 保持相同长度（±20字）
3. 如果是台词错误，只改台词；如果是旁白错误，只改旁白
4. 用[emotion]标记情感，只能用: happy, sad, angry, fearful, disgusted, surprised, neutral

输出严格 JSON（与原 slide 相同字段），不要 markdown。"""


def _fix_slide(ep: dict, slide_idx: int, issue: dict, prior_eps: list,
               bible: str, characters: list) -> dict | None:
    """修复单个 slide，返回修复后的 slide 或 None（失败）"""
    slides = ep.get("slides", [])
    if slide_idx < 0 or slide_idx >= len(slides):
        return None

    old_slide = slides[slide_idx]
    prompt = f"""修复以下 slide 中的矛盾。

【矛盾】
- [{issue.get('type', '?')}] {issue.get('desc', '')}
- 修复建议: {issue.get('fix_hint', '')}

【Bible 约束】
{bible[:2000]}

"""
    # 提供前后 slide 作为上下文
    if slide_idx > 0:
        prev_s = slides[slide_idx - 1]
        prompt += f"【前一张 slide（参考上下文）】\nnarration: {prev_s.get('narration', '')[:100]}\n\n"
    if slide_idx < len(slides) - 1:
        next_s = slides[slide_idx + 1]
        prompt += f"【后一张 slide（参考上下文）】\nnarration: {next_s.get('narration', '')[:100]}\n\n"

    # 前文
    if prior_eps:
        last = prior_eps[-1]
        last_narr = re.sub(r'\[.*?\]', '', last['slides'][-1].get('narration', ''))[:100]
        prompt += f"【上集结尾】{last.get('title', '')}: {last_narr}\n\n"

    prompt += f"【需要修复的 slide（原文）】\n{json.dumps(old_slide, ensure_ascii=False)}\n\n"
    prompt += "请输出修复后的完整 slide JSON。只改有矛盾的部分，其他保持原样。"

    try:
        raw = call_minimax(prompt, system=SYSTEM_SLIDE_FIX, max_tokens=2048, temperature=0.3)
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        fixed = json.loads(raw)
        if not isinstance(fixed, dict):
            return None
        # 保留原 slide 的技术字段
        fixed["type"] = old_slide.get("type", "debate_card")
        fixed["voice"] = old_slide.get("voice", "minimax:audiobook_male_1:neutral:0")
        if "highlight_agents" not in fixed:
            fixed["highlight_agents"] = old_slide.get("highlight_agents", [])
        return fixed
    except Exception as e:
        print(f"    [WARN] slide fix failed: {e}")
        return None


def _fix_episode(ep: dict, outline: dict, ep_beat: dict, prior_eps: list,
                 bible: str, judge_report: dict, prev_summary: str = "") -> dict:
    """根据判官报告修复本集 — 优先 slide 级修复，回退到整集重写"""
    characters = outline.get("characters", [])
    issues = judge_report.get("issues", [])

    # 尝试 slide 级修复：所有 issue 都有明确 slide 编号
    slide_issues = [iss for iss in issues if isinstance(iss.get("slide"), int) and iss["slide"] >= 0]

    if slide_issues and len(slide_issues) == len(issues):
        # 全部是 slide 级问题，逐个修
        fixed_ep = dict(ep)
        fixed_slides = list(ep.get("slides", []))
        all_ok = True
        for iss in slide_issues:
            idx = iss["slide"]
            print(f"    [SLIDE FIX] slide_{idx}: {iss.get('desc', '')[:60]}")
            fixed_slide = _fix_slide(ep, idx, iss, prior_eps, bible, characters)
            if fixed_slide:
                fixed_slides[idx] = fixed_slide
            else:
                all_ok = False
                break
        if all_ok:
            fixed_ep["slides"] = fixed_slides
            return fixed_ep
        print(f"    [FALLBACK] slide fix failed, regenerating entire episode")

    # 回退：整集重写
    issues_text = "\n".join([
        f"- [{iss['type']}] {iss['desc']}\n  修复建议: {iss['fix_hint']}"
        for iss in issues
    ])

    fix_note = f"""
【重要：本集之前的版本被判官发现以下严重矛盾，请修复】
{issues_text}

请按修复建议重写，保持结构（1 hook + 2-3 conflict + 1 ending）。
"""

    modified_beat = dict(ep_beat)
    modified_beat["beat"] = ep_beat["beat"] + "\n\n" + fix_note

    if prior_eps:
        last_narr = re.sub(r'\[.*?\]', '', prior_eps[-1]['slides'][-1].get('narration', ''))[:120]
        strong_prev = prev_summary + f"\n\n上集关键状态（不可违反）: {prior_eps[-1].get('title', '')} - {last_narr}"
    else:
        strong_prev = prev_summary

    return generate_episode(outline, modified_beat, None, strong_prev, bible)


def _save_progress(manifest: dict, output: Path):
    """中间保存 manifest，防止崩溃丢失已完成的集数"""
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def _build_manifest(outline: dict, episodes: list, export_path: Path = None) -> dict:
    """组装完整 manifest，统一品牌名和 ID 修正"""
    prefix = outline.get("prefix", "ep").rstrip("_")
    for ep in episodes:
        ep_id = ep.get("id", "")
        if "__" in ep_id or not ep_id.startswith(prefix):
            num = ep_id.rsplit("_", 1)[-1]
            ep["id"] = f"{prefix}_{num}"

    series_name = outline["series"]
    if "鸡翅AI史官" not in series_name:
        topic = series_name
        for strip in ["三国平行宇宙 · ", "三国平行宇宙·", "《", "》", "鸡翅AI史官 · ", "鸡翅AI史官·"]:
            topic = topic.replace(strip, "")
        series_name = f"鸡翅AI史官 · {topic.strip()}"

    return {
        "series": series_name,
        "simulation_json": export_path.name if export_path else "",
        "voice": "minimax:audiobook_male_1:neutral:0",
        "ratio": "9:16",
        "characters": outline.get("characters", []),
        "episodes": episodes,
    }


def _normalize_judge_report(report: str) -> str:
    """Strip markdown fences before persisting or parsing a judge report."""
    if report.startswith("```"):
        return report.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    return report


def _extract_severe_count(report: str) -> int:
    """Extract the severe-error count from a consistency report."""
    m = re.search(r'严重错误数\**\s*[：:|\s]\s*\|?\s*(\d+)', report)
    if m:
        return int(m.group(1))

    severe_section = report.split("## 中等")[0] if "## 中等" in report else report
    return severe_section.count("### ")


def _run_global_judge_report(manifest: dict, bible: str, output: Path, label: str) -> tuple[str, int]:
    """Run one global-judge pass, refresh consistency_report.md, and return the result."""
    from check_consistency import build_judge_prompt, SYSTEM_JUDGE

    print(f"\n[{label}] scanning full series...")
    prompt = build_judge_prompt(manifest, bible)
    report = call_minimax(prompt, system=SYSTEM_JUDGE, max_tokens=196608, temperature=0.1)
    report = _normalize_judge_report(report)
    if not report or len(report) < 100:
        raise RuntimeError(f"{label} empty/short response ({len(report)} chars)")

    report_path = output.parent / "consistency_report.md"
    report_path.write_text(report, encoding="utf-8")
    print(f"[{label}] report: {report_path}")

    severe_count = _extract_severe_count(report)
    print(f"[{label}] severe errors: {severe_count}")
    return report, severe_count


def _global_judge_and_fix(manifest: dict, outline: dict, bible: str, output: Path,
                          max_fix_rounds: int = 2) -> tuple[dict, int | None]:
    """Run global consistency checks, auto-fix severe issues, and refresh the final report."""
    actual_rounds = 0
    final_severe_count = None

    for _ in range(max_fix_rounds + 5):
        if actual_rounds >= max_fix_rounds:
            break

        try:
            report, severe_count = _run_global_judge_report(
                manifest, bible, output, f"GLOBAL JUDGE round {actual_rounds+1}"
            )
        except Exception as e:
            print(f"[GLOBAL JUDGE] API failed: {e} - not counting as a round")
            continue

        actual_rounds += 1

        if severe_count == 0:
            print(f"[GLOBAL JUDGE] clean after {actual_rounds} round(s)!")
            final_severe_count = 0
            break

        fix_eps = set()
        severe_section = re.split(r"##\s*中等", report, maxsplit=1)[0]
        for section in severe_section.split("### "):
            ep_match = re.search(r'ep[_\s]*(\d+)', section)
            if ep_match:
                fix_eps.add(int(ep_match.group(1)))

        if not fix_eps:
            print("[GLOBAL JUDGE] found errors but could not extract episode numbers, skipping auto-fix")
            break

        print(f"[GLOBAL JUDGE] fixing episodes: {sorted(fix_eps)}")

        beat_by_num = {b["num"]: b for b in outline["episodes"]}
        episodes = manifest["episodes"]

        for ep_idx, ep in enumerate(episodes):
            ep_num = int(ep["id"].rsplit("_", 1)[-1])
            if ep_num not in fix_eps:
                continue

            beat = beat_by_num.get(ep_num)
            if not beat:
                continue

            prior = episodes[:ep_idx]
            prev_summary = ""
            if prior:
                last = prior[-1]
                last_narr = re.sub(r'\[.*?\]', '', last['slides'][-1].get('narration', ''))[:120]
                prev_summary = f"第{ep_num-1}集「{last.get('title', '')}」: {last_narr}"

            ep_issues = []
            for line in report.split("\n"):
                if f"ep_{ep_num:02d}" in line or f"ep_{ep_num}" in line:
                    ep_issues.append(line.strip())
            issue_text = "\n".join(ep_issues[:5])

            judge_report = {
                "severe_count": 1,
                "issues": [{
                    "type": "GlobalJudge",
                    "desc": issue_text[:200],
                    "fix_hint": "根据全局审查意见修复严重问题"
                }]
            }

            print(f"  [FIX] ep_{ep_num:02d}: {issue_text[:80]}...")
            fixed = _fix_episode(ep, outline, beat, prior, bible, judge_report, prev_summary)
            if fixed.get("slides"):
                episodes[ep_idx] = fixed
            else:
                print(f"  [WARN] ep_{ep_num:02d} fix failed, keeping original")

        manifest["episodes"] = episodes
        _save_progress(manifest, output)

    try:
        _, final_severe_count = _run_global_judge_report(
            manifest, bible, output, "GLOBAL JUDGE final"
        )
    except Exception as e:
        print(f"[GLOBAL JUDGE] final rescan failed: {e}")

    if final_severe_count and final_severe_count > 0:
        print(f"[GLOBAL JUDGE] WARNING: final manifest still has {final_severe_count} severe errors")

    return manifest, final_severe_count


def main():
    parser = argparse.ArgumentParser(description="MiniMax M2.7 三段式剧本生成器")
    parser.add_argument("outline", type=Path, help="系列大纲 JSON")
    parser.add_argument("--export", type=Path, help="推演导出 JSON (可选)")
    parser.add_argument("--output", type=Path, help="输出 manifest.json")
    parser.add_argument("--workers", type=int, default=1, help="并行数 (默认1，保证连贯)")
    parser.add_argument("--episodes", help="指定集数 (如 1-10, 5,6,7)")
    parser.add_argument("--bible", type=Path, help="Story Bible markdown (可选，强烈建议使用)")
    parser.add_argument("--iterative", action="store_true", help="每集生成后立即用 mini_judge 扫矛盾并修复")
    parser.add_argument("--global-judge", action="store_true", help="全部生成后做全剧判官 + 自动返修关键集")
    parser.add_argument("--max-fix-rounds", type=int, default=3, help="每集最多修复轮数 (默认 3)")
    parser.add_argument("--global-fix-rounds", type=int, default=2, help="全局审查+返修最多轮数 (默认 2)")
    parser.add_argument("--resume", action="store_true", help="断点续传：读取已有 manifest，跳过已完成集")
    args = parser.parse_args()

    outline = json.loads(args.outline.read_text(encoding="utf-8"))
    print(f"Series: {outline['series']}")
    print(f"Episodes: {len(outline['episodes'])}")
    print(f"Characters: {', '.join(outline.get('characters', []))}")
    flags = []
    if args.iterative: flags.append("iterative")
    if args.global_judge: flags.append("global-judge")
    if args.resume: flags.append("resume")
    print(f"Mode: 三段式 (3 API calls/ep){' + ' + '+'.join(flags) if flags else ''}\n")

    # 加载 Story Bible
    bible = ""
    bible_path = args.bible or (args.outline.parent / "bible.md")
    if bible_path.exists():
        bible = bible_path.read_text(encoding="utf-8")
        print(f"Bible: {bible_path.name} ({len(bible)} chars)\n")
    else:
        print(f"Bible: NOT FOUND ({bible_path.name}) — run scripts/gen_bible.py first\n")

    # 加载推演数据
    export_data = None
    if args.export and args.export.exists():
        export_data = json.loads(args.export.read_text(encoding="utf-8"))
        print(f"Export: {len(export_data.get('posts', []))} posts loaded")

    # 过滤集数
    ep_beats = outline["episodes"]
    if args.episodes:
        ep_filter = set()
        for part in args.episodes.split(","):
            if "-" in part:
                a, b = part.split("-")
                ep_filter.update(range(int(a), int(b) + 1))
            else:
                ep_filter.add(int(part))
        ep_beats = [e for e in ep_beats if e["num"] in ep_filter]

    output = args.output or args.outline.parent / "manifest.json"

    # ── 统计 ──
    stats = {"total_eps": 0, "fix_rounds": 0, "eps_fixed": 0, "eps_clean": 0, "eps_resumed": 0}

    # ── 断点续传：加载已有 manifest ──
    episodes = []
    done_nums = set()
    prev_context = ""
    if args.resume and output.exists():
        try:
            existing = json.loads(output.read_text(encoding="utf-8"))
            episodes = existing.get("episodes", [])
            done_nums = {int(ep["id"].rsplit("_", 1)[-1]) for ep in episodes if ep.get("slides")}
            stats["eps_resumed"] = len(done_nums)
            if episodes:
                last = episodes[-1]
                narrations = " | ".join(s.get("narration", "")[:80] for s in last.get("slides", []))
                last_num = int(last["id"].rsplit("_", 1)[-1])
                prev_context = f"第{last_num}集「{last.get('title', '')}」: {narrations}"
            print(f"Resume: loaded {len(done_nums)} completed episodes from {output.name}")
            print(f"  Remaining: {len([b for b in ep_beats if b['num'] not in done_nums])} episodes\n")
        except Exception as e:
            print(f"Resume: failed to load ({e}), starting fresh\n")
            episodes = []
            done_nums = set()

    print(f"Generating {len(ep_beats)} episodes (workers={args.workers})...\n")

    if args.workers <= 1:
        for beat in ep_beats:
            if beat["num"] in done_nums:
                print(f"  [SKIP] ep_{beat['num']:02d} already done")
                continue
            ep = generate_episode(outline, beat, export_data, prev_context, bible)
            if not ep.get("slides"):
                print(f"\n[STOP] ep_{beat['num']:02d} failed, stopping.")
                break
            stats["total_eps"] += 1

            # ── Per-episode Critique Loop ──
            if args.iterative:
                ep_fixed = False
                real_rounds = 0
                for _ in range(args.max_fix_rounds + 3):  # 额外 3 次容错 API 失败
                    if real_rounds >= args.max_fix_rounds:
                        break
                    report = _mini_judge_episode(ep, episodes, bible)
                    # ParseError = API 问题，不计入轮数
                    is_api_error = any(iss.get("type") == "ParseError" for iss in report.get("issues", []))
                    severe = report.get("severe_count", 0)
                    if severe == 0:
                        if ep_fixed:
                            print(f"  [CLEAN] ep_{beat['num']:02d} passed after {real_rounds} fix(es)")
                        break
                    if is_api_error:
                        print(f"  [JUDGE] ep_{beat['num']:02d} API error, retrying (not counting as fix round)...")
                        continue
                    ep_fixed = True
                    real_rounds += 1
                    stats["fix_rounds"] += 1
                    print(f"  [JUDGE] ep_{beat['num']:02d} found {severe} severe issue(s), fixing (round {real_rounds})...")
                    for iss in report.get("issues", []):
                        print(f"    - [{iss.get('type','?')}] {iss.get('desc','')[:80]}")
                    ep = _fix_episode(ep, outline, beat, episodes, bible, report, prev_context)
                    if not ep.get("slides"):
                        print(f"  [WARN] fix failed, keeping last version")
                        break
                else:
                    if args.max_fix_rounds > 0:
                        print(f"  [WARN] ep_{beat['num']:02d} still has issues after {real_rounds} rounds")
                if ep_fixed:
                    stats["eps_fixed"] += 1
                else:
                    stats["eps_clean"] += 1

            episodes.append(ep)
            narrations = " | ".join(s.get("narration", "")[:80] for s in ep["slides"])
            prev_context = f"第{beat['num']}集「{ep.get('title','')}」: {narrations}"

            # ── 中间保存（每 5 集或最后 1 集）──
            if len(episodes) % 5 == 0 or beat == ep_beats[-1]:
                manifest = _build_manifest(outline, episodes, args.export)
                _save_progress(manifest, output)
                print(f"  [SAVE] {len(episodes)}/{len(ep_beats)} episodes saved")
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(generate_episode, outline, beat, export_data, "", bible): beat
                for beat in ep_beats
            }
            for future in as_completed(futures):
                ep = future.result()
                episodes.append(ep)
                stats["total_eps"] += 1
        episodes.sort(key=lambda e: int(e.get("id", "0").rsplit("_", 1)[-1]))

    manifest = _build_manifest(outline, episodes, args.export)
    _save_progress(manifest, output)
    print(f"\nGeneration done! {len(episodes)} episodes -> {output}")

    # ── Stats ──
    print(f"\n--- Stats ---")
    if stats["eps_resumed"]:
        print(f"  Resumed from:       {stats['eps_resumed']} episodes")
    print(f"  Episodes generated: {stats['total_eps']}")
    if args.iterative:
        print(f"  Clean on first try: {stats['eps_clean']}")
        print(f"  Required fixes:     {stats['eps_fixed']}")
        print(f"  Total fix rounds:   {stats['fix_rounds']}")

    # ── Global Judge + Auto-Fix ──
    if args.global_judge:
        try:
            manifest, final_severe_count = _global_judge_and_fix(
                manifest, outline, bible, output,
                max_fix_rounds=args.global_fix_rounds
            )
            _save_progress(manifest, output)
            if final_severe_count and final_severe_count > 0:
                print(f"[WARN] Final manifest still has {final_severe_count} severe consistency errors")
        except Exception as e:
            print(f"[GLOBAL JUDGE] failed: {e}")
            import traceback; traceback.print_exc()

    print(f"\nAll done! Final manifest: {output}")


if __name__ == "__main__":
    main()
