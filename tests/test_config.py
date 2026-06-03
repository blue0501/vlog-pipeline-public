"""
Tests for Config
"""
from pathlib import Path
from config import Config


class TestConfig:
    def test_app_dir_exists(self):
        assert Config.APP_DIR.exists()

    def test_today_format(self):
        assert len(Config.TODAY) == 10  # YYYY-MM-DD
        assert Config.TODAY.count("-") == 2

    def test_data_dir_contains_today(self):
        assert Config.TODAY in str(Config.DATA_DIR)

    def test_chat_id_default_is_empty(self):
        assert Config.CHAT_ID == ""

    def test_llm_model_default(self):
        assert "glm" in Config.LLM_MODEL

    def test_zai_base_url(self):
        assert "z.ai" in Config.ZAI_BASE
