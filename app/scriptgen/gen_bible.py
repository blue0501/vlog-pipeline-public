"""
Story Bible 生成器 — 连载剧本的「世界观圣经」
===================================================
基于 Pratilipi 团队的长篇叙事架构论文:
  "Beyond the Context Window: Architecting Long-Form Story Generation"

核心思想:
  LLM 单集生成缺乏全局状态 → 剧情矛盾（死人复活、角色动机突变）。
  解决方案: 一次性生成 canonical bible，后续每集都注入 bible 作为约束。

输入: outline.json (含 series + characters + 20集 beats)
输出: bible.md (markdown 圣经，给 gen_manifest.py 作为 SYSTEM 上下文)

用法:
  python scripts/gen_bible.py resources/mirofish/04_吕布成功杀了曹操/outline_lvbu.json
"""

import argparse
import json
import re
import sys
from pathlib import Path

from minimax_client import call_minimax


SYSTEM_BIBLE = """你是一个严谨的历史剧编剧总策划。你的任务是为一个 20 集短视频连载剧写「世界观圣经」(Story Bible)。

核心目标: 确保后续每一集的编剧都能 follow 同一套规则，不会出现死人复活、角色动机突变、时间线矛盾等低级错误。

圣经必须包含以下 5 个章节：

## 1. 核心冲突 (Central Conflict)
- 一句话概括整部剧的主线（不超过30字）
- 主角的核心欲望（他想要什么？）
- 主要阻力（谁/什么在阻止他？）

## 2. 角色档案 (Character Profiles)
对每个核心角色（不超过8个）:
- 角色名
- 核心动机（一句话）
- 开篇状态（第1集开始时他在做什么）
- 结局状态（第20集他的命运）
- 关键弧线（他在哪几集会发生重大转变）

## 3. 主线时间轴 (Timeline)
列出 20 集的关键事件，每集一行，格式：
  ep_XX: [谁] [做了什么] [导致什么后果]
注意：
- 每个重大事件只能发生一次（"曹操死"不能发生5次）
- 每集必须推进主线，不能原地打转
- 死亡/叛变/登基等不可逆事件要明确在哪一集发生

## 4. Hard Constraints (硬约束)
列出后续编剧绝不能违反的规则，例如:
- 曹操在 ep_03 末尾死亡，ep_04 之后不得出现（回忆/幻觉除外且必须标注）
- 关羽从 ep_01 到 ep_15 都效忠刘备，ep_16 才叛变
- 貂蝉的真实身份到 ep_18 才揭示

## 5. 禁忌清单 (Forbidden Patterns)
根据已有失败案例，列出本剧必须避免的写法:
- 不要用"XX死了"作为多集标题
- 不要让同一个悬念重复出现
- 不要让已死角色继续发声

输出严格 markdown 格式，中文，不要代码块包裹。"""


SYSTEM_BIBLE_JUDGE = """你是 Story Bible 一致性审查官。你的任务是检查一份 Story Bible 是否存在内部矛盾。

必须检查以下 5 类问题：

1. **角色身份矛盾**: 同一角色在不同章节里身份/关系/称谓不一致（如 A 既是甲的妻子又被称为乙的妻子）
2. **Timeline 自相矛盾**: 同一事件在 Timeline 和 Hard Constraints 中时间点不同，或事件因果倒置
3. **硬约束冲突**: Hard Constraints 里的规则互相矛盾（如"A 在 ep_08 销毁信" 和 "A 在 ep_14 用该信告密"）
4. **角色弧线断裂**: 角色档案里的弧线跟 Timeline 不吻合（如档案说"ep_06 首次出场"但 Timeline ep_03 已出场）
5. **禁忌违反**: 禁忌清单里的规则跟 Timeline/Hard Constraints 冲突

输出严格 JSON:
{
  "issues": [
    {"type": "身份|Timeline|硬约束|弧线|禁忌", "desc": "一句话描述矛盾", "fix": "一句话修复建议", "severity": "severe|medium"}
  ]
}

如无问题返回 {"issues": []}。不要 markdown，不要代码块。"""


def _judge_bible(bible: str, outline: dict, max_rounds: int = 2) -> str:
    """Bible 自审：生成后用 LLM 审查内部矛盾，有问题则修复"""
    for round_num in range(max_rounds):
        prompt = f"""请审查以下 Story Bible 是否存在内部矛盾。

【Story Bible】
{bible}

【对照大纲 beats】
"""
        for ep in outline.get("episodes", []):
            prompt += f"ep_{ep['num']:02d}: {ep['beat'][:150]}\n"

        prompt += "\n逐项检查角色身份、Timeline、硬约束是否自洽。"

        raw = call_minimax(prompt, system=SYSTEM_BIBLE_JUDGE, max_tokens=4096, temperature=0.1)
        if not raw or len(raw) < 10:
            print(f"  [BIBLE JUDGE] empty response, skipping")
            break

        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()

        try:
            result = json.loads(raw)
        except json.JSONDecodeError:
            m = re.search(r'\{[\s\S]*\}', raw)
            if m:
                try:
                    result = json.loads(m.group())
                except json.JSONDecodeError:
                    print(f"  [BIBLE JUDGE] JSON parse failed, skipping")
                    break
            else:
                print(f"  [BIBLE JUDGE] no JSON found, skipping")
                break

        issues = [i for i in result.get("issues", []) if i.get("severity") == "severe"]
        if not issues:
            print(f"  [BIBLE JUDGE] clean after {round_num + 1} round(s)")
            break

        print(f"  [BIBLE JUDGE round {round_num+1}] found {len(issues)} severe issue(s):")
        for iss in issues:
            print(f"    - [{iss.get('type','?')}] {iss.get('desc','')[:80]}")
            print(f"      fix: {iss.get('fix','')[:80]}")

        # 用 LLM 修复
        fix_instructions = "\n".join([
            f"- [{iss['type']}] {iss['desc']}\n  修复: {iss['fix']}"
            for iss in issues
        ])
        fix_prompt = f"""以下 Story Bible 被审查官发现了严重矛盾，请修复后输出完整的修正版 Bible。

【审查报告】
{fix_instructions}

【原 Bible】
{bible}

请输出修正后的完整 Story Bible（markdown 格式，不要代码块）。只修改有矛盾的部分，其他保持不变。"""

        print(f"  [BIBLE FIX] rewriting...")
        fixed = call_minimax(fix_prompt, system=SYSTEM_BIBLE, max_tokens=196608)
        if fixed and len(fixed) > len(bible) * 0.5:
            if fixed.startswith("```"):
                fixed = fixed.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            bible = fixed
            print(f"  [BIBLE FIX] done ({len(bible)} chars)")
        else:
            print(f"  [BIBLE FIX] fix too short, keeping original")
            break

    return bible


def build_prompt(outline: dict) -> str:
    series = outline["series"]
    characters = outline.get("characters", [])
    profiles = outline.get("character_profiles", {})
    episodes = outline.get("episodes", [])

    prompt = f"""请为以下连载剧生成 Story Bible。

【系列】{series}
【主要角色】{', '.join(characters)}
"""
    if profiles:
        prompt += f"\n【角色资料】\n{json.dumps(profiles, ensure_ascii=False, indent=2)[:2000]}\n"

    prompt += "\n【20 集 beats（大纲）】\n"
    for ep in episodes:
        prompt += f"ep_{ep['num']:02d}: {ep['beat'][:200]}\n"

    prompt += """
请基于上面的角色和 beats，生成完整的 Story Bible。
重点：扫描所有 beats 找出潜在矛盾（例如同一事件多集重复），在 Hard Constraints 中明确规定。
"""
    return prompt


def main():
    parser = argparse.ArgumentParser(description="Story Bible 生成器")
    parser.add_argument("outline", type=Path, help="系列大纲 JSON")
    parser.add_argument("--output", type=Path, help="输出 bible.md 路径")
    parser.add_argument("--no-judge", action="store_true", help="跳过自审环节")
    parser.add_argument("--judge-rounds", type=int, default=2, help="自审最多轮数 (默认 2)")
    args = parser.parse_args()

    outline = json.loads(args.outline.read_text(encoding="utf-8"))
    print(f"Series: {outline.get('series', '?')}")
    print(f"Characters: {len(outline.get('characters', []))}")
    print(f"Episodes: {len(outline.get('episodes', []))}")
    print()

    output = args.output or args.outline.parent / "bible.md"

    prompt = build_prompt(outline)
    print("Generating bible (max_tokens=196608, streaming)...")
    bible = call_minimax(prompt, system=SYSTEM_BIBLE, max_tokens=196608)

    if not bible or len(bible) < 200:
        print(f"ERROR: bible too short ({len(bible)} chars)")
        sys.exit(1)

    if bible.startswith("```"):
        bible = bible.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    print(f"\nBible generated: {len(bible)} chars")

    # ── Bible 自审 ──
    if not args.no_judge:
        print(f"\n[BIBLE JUDGE] reviewing for internal contradictions...")
        bible = _judge_bible(bible, outline, max_rounds=args.judge_rounds)

    output.write_text(bible, encoding="utf-8")
    print(f"\nDone! {output} ({len(bible)} chars)")
    print("\n--- Preview (first 500 chars) ---")
    print(bible[:500])


if __name__ == "__main__":
    main()
