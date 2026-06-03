"""
MiniMax API 客户端 — 共用模块（Anthropic SDK + Streaming）
==========================================================
用 Anthropic SDK streaming 调用 MiniMax M2.7，避免超时。
thinking 和 text 天然分离，提供 call_minimax() 给 gen_outline.py / gen_manifest.py 等脚本使用。
"""

import os
import re
import time
from pathlib import Path

import anthropic

API_URL = "https://api.minimax.io/anthropic"
MODEL = "MiniMax-M2.7"
APP_DIR = Path(__file__).resolve().parent.parent  # app/


def get_api_key() -> str:
    """获取 MiniMax API Key: 环境变量 → app/.env → 项目根 .env"""
    key = os.environ.get("MINIMAX_API_KEY", "")
    if not key:
        for env_file in [APP_DIR / ".env", APP_DIR.parent / ".env"]:
            if env_file.exists():
                for line in env_file.read_text().splitlines():
                    if line.startswith("MINIMAX_API_KEY="):
                        key = line.split("=", 1)[1].strip().strip('"')
                        break
            if key:
                break
    return key


def call_minimax(prompt: str, system: str = "", max_tokens: int = 196608,
                  temperature: float | None = None) -> str:
    """调用 MiniMax M2.7 生成文本（Streaming 模式，不会超时）

    - Streaming 接收，get_final_message() 获取完整结果
    - 5 次重试
    - 返回纯 text 内容，thinking 已自动剥离

    Args:
        temperature: 0.0~1.0, None=模型默认。judge 任务建议 0.1，创作任务建议 0.7+
    """
    api_key = get_api_key()
    if not api_key:
        raise ValueError("MINIMAX_API_KEY not found")

    client = anthropic.Anthropic(base_url=API_URL, api_key=api_key)

    messages = [{"role": "user", "content": prompt}]
    kwargs = {
        "model": MODEL,
        "max_tokens": max_tokens,
        "messages": messages,
    }
    if system:
        kwargs["system"] = system
    if temperature is not None:
        kwargs["temperature"] = temperature

    for attempt in range(5):
        try:
            text_parts = []
            thinking_text = ""
            stop_reason = "unknown"

            # Streaming: 逐 token 接收拼接
            with client.messages.stream(**kwargs) as stream:
                for text in stream.text_stream:
                    text_parts.append(text)

                # 获取完整消息用于 stop_reason 和 thinking
                response = stream.get_final_message()
                stop_reason = response.stop_reason
                for block in response.content:
                    if hasattr(block, 'thinking') and block.thinking:
                        thinking_text += block.thinking

            result = "".join(text_parts).strip()
            chars = len(result)
            print(f"    M2.7 response: {chars} chars (stop={stop_reason})")

            if not result and thinking_text:
                # text 为空，从 thinking 中尝试提取 JSON（兜底）
                m = re.search(r'\{[\s\S]*\}', thinking_text)
                if m:
                    result = m.group()
                    print(f"    Extracted {len(result)} chars from thinking block")

            # 空响应（M2.7 thinking 吞了所有 token）→ 真正重试
            if not result:
                print(f"  Empty response (stop={stop_reason}), retrying... (attempt {attempt+1})")
                time.sleep(5)
                continue

            return result

        except anthropic.APIStatusError as e:
            if e.status_code == 529:
                print(f"  Server overloaded, waiting 30s... (attempt {attempt+1})")
                time.sleep(30)
            elif e.status_code == 429:
                print(f"  Rate limited, waiting 60s... (attempt {attempt+1})")
                time.sleep(60)
            else:
                print(f"  Retry {attempt+1}: HTTP {e.status_code} {e.message}")
                time.sleep(10)
        except Exception as e:
            print(f"  Retry {attempt+1}: {e}")
            time.sleep(10)

    raise RuntimeError("MiniMax API failed after 5 retries")
