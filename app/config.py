"""
Vlog Pipeline — 统一配置
"""
import os
from pathlib import Path
from datetime import datetime


def _load_dotenv():
    for env_path in [Path(__file__).parent / ".env",
                     Path(__file__).parent.parent / ".env"]:
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())
            break

_load_dotenv()


class Config:
    APP_DIR  = Path(__file__).parent
    TODAY    = datetime.now().strftime("%Y-%m-%d")
    DATA_DIR = APP_DIR / "data" / TODAY
    LOGS_DIR = APP_DIR / "data" / "logs"

    # API Keys
    BOT_TOKEN          = os.getenv("TELEGRAM_BOT_TOKEN", "")
    CHAT_ID            = os.getenv("TELEGRAM_CHAT_ID", "")
    ZAI_API_KEY        = os.getenv("ZAI_API_KEY", "")
    MINIMAX_API_KEY    = os.getenv("MINIMAX_API_KEY", "")
    MINIMAX_AUDIO_API_KEY = os.getenv("MINIMAX_AUDIO_API_KEY", "")
    VOLCENGINE_API_KEY = os.getenv("VOLCENGINE_API_KEY", "")

    # LLM
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "zai")
    LLM_MODEL    = os.getenv("LLM_MODEL", "glm-5.1")

    # Dreamina
    DREAMINA_VIDEO_MODEL = os.getenv("DREAMINA_VIDEO_MODEL", "seedance2.0fast")

    # API Base URLs
    ZAI_BASE       = "https://api.z.ai/api/coding/paas/v4"
    VOLCENGINE_BASE = "https://ark.cn-beijing.volces.com/api/coding/v3"
    MINIMAX_BASE   = "https://api.minimax.io/v1"
