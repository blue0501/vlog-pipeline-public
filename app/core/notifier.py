"""
Telegram 通知（通过 Cloudflare Worker 代理，国内可用）
"""
import os
import requests
from pathlib import Path
from core.log import log

# Default to Telegram's public API. Set TELEGRAM_API_BASE for a private proxy.
DEFAULT_TG_API = "https://api.telegram.org"


class Notifier:
    def __init__(self, bot_token: str, chat_id: str,
                 api_base: str = None, proxy_key: str = None):
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.api_base = api_base or os.getenv("TELEGRAM_API_BASE", DEFAULT_TG_API)
        self.proxy_key = proxy_key or os.getenv("TG_PROXY_KEY", "")

    @property
    def enabled(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def send(self, msg: str):
        log("NOTIFY", msg[:80])
        if not self.enabled:
            return
        try:
            headers = {}
            if self.proxy_key:
                headers["X-Proxy-Key"] = self.proxy_key
            requests.post(
                f"{self.api_base}/bot{self.bot_token}/sendMessage",
                data={"chat_id": self.chat_id, "text": msg},
                headers=headers,
                timeout=10,
            )
        except Exception as e:
            log("NOTIFY", f"send failed: {e}")

    def send_video(self, path: Path, caption: str):
        if not self.enabled:
            return
        try:
            log("NOTIFY", f"sending video {path.name}...")
            headers = {}
            if self.proxy_key:
                headers["X-Proxy-Key"] = self.proxy_key
            with open(path, "rb") as f:
                requests.post(
                    f"{self.api_base}/bot{self.bot_token}/sendVideo",
                    data={"chat_id": self.chat_id, "caption": caption},
                    files={"video": f},
                    headers=headers,
                    timeout=120,
                )
            log("NOTIFY", f"video sent: {path.name}")
        except Exception as e:
            log("NOTIFY", f"send_video failed: {e}")
