"""
大纲增强器 — 为每集 beat 补充 state_before / state_after (Layered Outline Phase 2)
===============================================================================

V2: 逐集生成 state，代码强制 before[i+1] = after[i]，chain 物理上不可能断。

输入: outline.json + bible.md
输出: outline_enriched.json (每个 episode 多出 state_before + state_after 字段)

用法:
  python enrich_outline.py outline.json
  python enrich_outline.py outline.json --output outline_enriched.json --bible bible.md
"""

import argparse
import json
import re
import sys
from pathlib import Path

from minimax_client import call_minimax


SYSTEM_ENRICH_SINGLE = """你是一个连载剧结构师。你的任务是根据本集 beat 和开始状态，推演本集的「结束状态」。

结束状态必须包含 5 个字段（每个字段 **30 字以内，极简精炼**）:
- alive: 主要角色存活名单（逗号分隔，最多8个）
- where: 最关键 1-2 个角色此时在哪里
- power: 当前谁掌权（一句话，不超15字）
- pending: 未解悬念（一句话，不超25字）
- stances: 关键角色立场（"角色:立场" 用 | 分隔，最多4个）

规则:
1. 结束状态必须反映本集 beat 带来的变化
2. 不可逆事件（死亡/登基/叛变）必须在 alive/stances 中记录
3. 如果 beat 提到"XX被抓/被杀"，alive 或 where 必须体现
4. 只输出 state_after 的 JSON 对象，不要 markdown

输出严格 JSON:
{"alive":"A,B,C","where":"...","power":"...","pending":"...","stances":"A:x|B:y"}"""


def _parse_json_obj(raw: str) -> dict:
    """解析 JSON 对象，容错"""
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        m = re.search(r'\{[^{}]*\}', raw)
        if m:
            return json.loads(m.group())
        raise


def _generate_initial_state(outline: dict, bible: str) -> dict:
    """生成 ep_01 的 state_before（开局状态）"""
    series = outline["series"]
    ep1 = outline["episodes"][0]

    prompt = f"""为连载剧「{series}」生成第1集开始前的初始世界状态。

【Story Bible 硬约束】
{bible[:3000]}

【第1集 beat】
{ep1['beat'][:300]}

输出 5 个字段的 JSON 对象（每字段 30 字以内）:
{{"alive":"主要角色","where":"关键角色位置","power":"谁掌权","pending":"初始悬念","stances":"角色:立场"}}"""

    raw = call_minimax(prompt, system=SYSTEM_ENRICH_SINGLE, max_tokens=1024, temperature=0.1)
    return _parse_json_obj(raw)


def _generate_state_after(ep_beat: dict, state_before: dict, bible_snippet: str, prev_beats: str = "") -> dict:
    """根据本集 beat + state_before 生成 state_after"""
    prompt = f"""【本集开始状态（不可修改）】
{json.dumps(state_before, ensure_ascii=False)}

【Bible 关键约束】
{bible_snippet}

"""
    if prev_beats:
        prompt += f"【前文 beats（参考）】\n{prev_beats}\n\n"

    prompt += f"""【本集 beat】
ep_{ep_beat['num']:02d}: {ep_beat['beat'][:400]}

根据本集 beat 的事件，推演本集结束后的世界状态。
注意：只改变本集 beat 涉及的内容，未提及的字段保持不变。
输出 state_after 的 JSON 对象。"""

    raw = call_minimax(prompt, system=SYSTEM_ENRICH_SINGLE, max_tokens=1024, temperature=0.1)
    return _parse_json_obj(raw)


def main():
    parser = argparse.ArgumentParser(description="Layered Outline 大纲增强器 (V2 逐集)")
    parser.add_argument("outline", type=Path, help="outline.json")
    parser.add_argument("--bible", type=Path, help="bible.md (默认 outline 同目录)")
    parser.add_argument("--output", type=Path, help="输出 outline_enriched.json")
    args = parser.parse_args()

    outline = json.loads(args.outline.read_text(encoding="utf-8"))
    print(f"Series: {outline.get('series', '?')}")
    print(f"Episodes: {len(outline.get('episodes', []))}")

    bible_path = args.bible or args.outline.parent / "bible.md"
    if not bible_path.exists():
        print(f"ERROR: bible.md not found, run gen_bible.py first")
        sys.exit(1)
    bible = bible_path.read_text(encoding="utf-8")
    print(f"Bible: {bible_path.name} ({len(bible)} chars)")

    # Bible 精简版用于逐集 prompt（取 Hard Constraints + Timeline）
    bible_snippet = bible[:4000]

    episodes = outline["episodes"]
    print(f"\nEnriching {len(episodes)} episodes sequentially...\n")

    # ── Step 1: 生成初始状态 ──
    print(f"  [INIT] Generating initial state...")
    try:
        initial_state = _generate_initial_state(outline, bible)
        print(f"  [INIT] OK: {json.dumps(initial_state, ensure_ascii=False)[:120]}")
    except Exception as e:
        print(f"  [INIT] Failed: {e}, using empty state")
        initial_state = {"alive": "", "where": "", "power": "", "pending": "", "stances": ""}

    # ── Step 2: 逐集生成 state_after，代码强制 chain ──
    current_state = initial_state
    prev_beats = ""

    for i, ep in enumerate(episodes):
        # before = 上集 after（代码复制，不是 M2.7 生成）
        ep["state_before"] = dict(current_state)

        # 生成 after
        try:
            state_after = _generate_state_after(
                ep, current_state, bible_snippet,
                prev_beats=prev_beats[-1500:]  # 最近几集 beats 作为参考
            )
            ep["state_after"] = state_after
            print(f"  [ep_{ep['num']:02d}] OK")
        except Exception as e:
            print(f"  [ep_{ep['num']:02d}] Failed: {e}, copying before as after")
            ep["state_after"] = dict(current_state)

        # 推进 chain
        current_state = dict(ep["state_after"])
        prev_beats += f"ep_{ep['num']:02d}: {ep['beat'][:100]}\n"

    # ── 保存 ──
    output = args.output or args.outline.parent / "outline_enriched.json"
    output.write_text(json.dumps(outline, ensure_ascii=False, indent=2), encoding="utf-8")

    enriched = sum(1 for ep in episodes if "state_after" in ep)
    print(f"\nDone! {output}")
    print(f"Enriched: {enriched}/{len(episodes)} episodes")

    # ── Chain Validation（应该全 OK）──
    print(f"\n--- State Chain Validation ---")
    chain_errors = 0
    for i in range(1, len(episodes)):
        prev_after = episodes[i-1].get("state_after", {})
        curr_before = episodes[i].get("state_before", {})
        if prev_after != curr_before:
            chain_errors += 1
            print(f"  [BREAK] ep_{episodes[i-1]['num']:02d} -> ep_{episodes[i]['num']:02d}")
    if chain_errors == 0:
        print(f"  All {len(episodes)-1} transitions OK (guaranteed by design)")
    else:
        print(f"  {chain_errors} break(s) — this should not happen!")

    # 预览
    print(f"\n--- Preview ep_01 ---")
    ep1 = episodes[0]
    print(f"beat: {ep1['beat'][:100]}")
    print(f"state_before: {json.dumps(ep1.get('state_before', {}), ensure_ascii=False)[:150]}")
    print(f"state_after:  {json.dumps(ep1.get('state_after', {}), ensure_ascii=False)[:150]}")


if __name__ == "__main__":
    main()
