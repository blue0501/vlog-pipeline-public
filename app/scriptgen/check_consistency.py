"""
一致性判官 — LLM-as-judge 扫矛盾 (Pratilipi Critique Loop + ConStory-Checker)
================================================================================
基于:
  - Pratilipi (2026): "Beyond the Context Window" 的 iterative critique loop
  - ConStory-Checker (arxiv): 5 类连载一致性错误分类
    1. Timeline/Plot   — 同一事件多次发生 / 时间线矛盾
    2. Characterization — 角色动机突变 / 行为不合理
    3. World-building   — 世界规则不一致
    4. Factual          — 死人复活 / 位置矛盾
    5. Narrative Style  — 叙事风格断裂

输入: manifest.json (20 集) + 可选的 bible.md
输出: consistency_report.md (按严重程度分类的矛盾清单)

用法:
  python scripts/check_consistency.py resources/mirofish/04_*/manifest_lvbu_v2.json
  python scripts/check_consistency.py manifest.json --bible bible.md --fix
"""

import argparse
import json
import re
import sys
from pathlib import Path

from minimax_client import call_minimax


SYSTEM_JUDGE = """你是一个严苛的连载剧一致性判官。你的任务是扫描 20 集剧本，找出所有矛盾并给出修改建议。

你必须按照 ConStory-Checker 的 5 类错误分类:

## 1. Timeline/Plot (时间线/情节矛盾) — 最严重
- 同一重大事件多集发生（如"X 死了"作为多集核心）
- 已发生事件的前置条件被破坏
- 时间跳跃不合理

## 2. Characterization (角色行为矛盾)
- 角色动机毫无铺垫地突变
- 角色性格不一致（强硬派突然变软弱）
- 角色做出违反其核心价值观的行为

## 3. Factual (事实矛盾) — 最严重
- 已死角色仍然说话/行动
- 已被摧毁的物品/场所被重新使用
- 角色位置矛盾（同一时间在两处）

## 4. World-building (世界规则矛盾)
- 物理规则不一致
- 权力架构反复改变

## 5. Narrative Style (叙事风格断裂)
- 突然切换叙事视角
- 整体基调不一致

扫描要求:
- 逐集对比前后文
- 特别关注死亡、叛变、登基等不可逆事件
- 关注反复作为"核心爆点"的事件（很可能是重复）

输出严格按照下面 markdown 格式，不要代码块包裹:

# 一致性报告: [系列名]

## 严重错误 (必须修复)
### [类型] ep_XX: [一句话概括]
- **矛盾**: 具体描述
- **证据**: 引用原文
- **修复建议**: 具体改法

## 中等错误 (建议修复)
（格式同上）

## 轻微问题 (可选修复)
（格式同上）

## 总结
- 严重错误数: N
- 中等错误数: N
- 轻微问题数: N
- 最关键的 3 个问题: （列出）

如果没有矛盾，输出 "✓ 未发现一致性问题"。"""


def build_judge_prompt(manifest: dict, bible: str = "") -> str:
    series = manifest.get("series", "")
    episodes = manifest.get("episodes", [])

    prompt = f"【系列】{series}\n\n"

    if bible:
        prompt += f"【Story Bible (约束)】\n{bible[:3000]}\n\n===\n\n"

    prompt += "【20 集剧本摘要】\n"
    for ep in episodes:
        prompt += f"\n### ep_{ep.get('id', '?')[-2:]}: {ep.get('title', '')}\n"
        for i, s in enumerate(ep.get("slides", [])):
            # 清除 emotion 标记，取核心内容
            narr = re.sub(r'\[\w+\]', '', s.get("narration", "")).strip()
            author = s.get("card_author", "")
            content = re.sub(r'\[\w+\]', '', s.get("card_content", "")).strip()
            prompt += f"  slide{i}: narr={narr[:100]}"
            if author and content:
                prompt += f" | {author}: {content[:80]}"
            prompt += "\n"

    prompt += "\n\n请全面扫描上面 20 集，找出所有一致性矛盾。"
    return prompt


def parse_report_to_json(report: str) -> dict:
    """从 markdown 报告中提取结构化 JSON (方便程序消费)"""
    result = {"severe": [], "medium": [], "minor": [], "summary": {}}

    current_severity = None
    current_issue = None

    for line in report.split("\n"):
        line_stripped = line.strip()

        # 检测严重程度区域
        if "严重错误" in line_stripped:
            current_severity = "severe"
        elif "中等错误" in line_stripped:
            current_severity = "medium"
        elif "轻微问题" in line_stripped:
            current_severity = "minor"
        elif line_stripped.startswith("## 总结"):
            current_severity = None

        # 检测新错误条目
        if line_stripped.startswith("### ") and current_severity:
            # 提取类型和集数
            ep_match = re.search(r'ep[_\s]*(\d+)', line_stripped)
            type_match = re.match(r'### (\w+)', line_stripped)
            current_issue = {
                "type": type_match.group(1) if type_match else "Unknown",
                "episode": int(ep_match.group(1)) if ep_match else 0,
                "title": line_stripped.lstrip("# ").strip(),
                "detail": "",
                "fix": "",
            }
            result[current_severity].append(current_issue)

        # 填充详情
        if current_issue:
            if line_stripped.startswith("- **矛盾**"):
                current_issue["detail"] = line_stripped.replace("- **矛盾**: ", "").strip()
            elif line_stripped.startswith("- **修复建议**"):
                current_issue["fix"] = line_stripped.replace("- **修复建议**: ", "").strip()

        # 提取总结数字（兼容 "- 严重错误数: 3" 和 "| 严重错误数 | 3 |" 格式）
        if "严重错误数" in line_stripped:
            m = re.search(r'(\d+)', line_stripped.split("严重错误数")[1])
            if m: result["summary"]["severe_count"] = int(m.group(1))
        if "中等错误数" in line_stripped:
            m = re.search(r'(\d+)', line_stripped.split("中等错误数")[1])
            if m: result["summary"]["medium_count"] = int(m.group(1))
        if "轻微问题数" in line_stripped or "轻微错误数" in line_stripped:
            key = "轻微问题数" if "轻微问题数" in line_stripped else "轻微错误数"
            m = re.search(r'(\d+)', line_stripped.split(key)[1])
            if m: result["summary"]["minor_count"] = int(m.group(1))

    # fallback 计数
    result["summary"].setdefault("severe_count", len(result["severe"]))
    result["summary"].setdefault("medium_count", len(result["medium"]))
    result["summary"].setdefault("minor_count", len(result["minor"]))

    return result


def main():
    parser = argparse.ArgumentParser(description="剧本一致性判官")
    parser.add_argument("manifest", type=Path, help="manifest JSON")
    parser.add_argument("--bible", type=Path, help="Story Bible markdown (可选)")
    parser.add_argument("--output", type=Path, help="输出报告 .md")
    parser.add_argument("--json", action="store_true", help="同时输出 JSON 格式 (方便程序消费)")
    args = parser.parse_args()

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    print(f"Series: {manifest.get('series', '?')}")
    print(f"Episodes: {len(manifest.get('episodes', []))}")

    bible = ""
    bible_path = args.bible or args.manifest.parent / "bible.md"
    if bible_path.exists():
        bible = bible_path.read_text(encoding="utf-8")
        print(f"Bible: {bible_path.name} ({len(bible)} chars)")
    else:
        print("Bible: 未提供 (判官会独立扫描)")

    prompt = build_judge_prompt(manifest, bible)
    print(f"\nPrompt size: {len(prompt)} chars")
    print("Scanning for inconsistencies (streaming, max_tokens=196608)...\n")

    report = call_minimax(prompt, system=SYSTEM_JUDGE, max_tokens=196608, temperature=0.1)

    if not report or len(report) < 100:
        print(f"ERROR: report too short ({len(report)} chars)")
        sys.exit(1)

    if report.startswith("```"):
        report = report.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    output = args.output or args.manifest.parent / "consistency_report.md"
    output.write_text(report, encoding="utf-8")
    print(f"\nReport saved: {output} ({len(report)} chars)")

    # 结构化 JSON 输出
    if args.json:
        structured = parse_report_to_json(report)
        json_output = output.with_suffix(".json")
        json_output.write_text(json.dumps(structured, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON report: {json_output}")
        s = structured["summary"]
        print(f"  Severe: {s['severe_count']} | Medium: {s['medium_count']} | Minor: {s['minor_count']}")

    print("\n" + "=" * 60)
    print(report[:2000])
    if len(report) > 2000:
        print(f"\n... (truncated, see {output.name} for full report)")


if __name__ == "__main__":
    main()
