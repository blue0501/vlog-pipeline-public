"""
Tests for Notifier
"""
from core.notifier import DEFAULT_TG_API, Notifier


class TestNotifier:
    def test_enabled_with_both(self):
        n = Notifier("token", "chat_id")
        assert n.enabled is True

    def test_disabled_without_token(self):
        n = Notifier("", "chat_id")
        assert n.enabled is False

    def test_disabled_without_chat_id(self):
        n = Notifier("token", "")
        assert n.enabled is False

    def test_send_no_crash_when_disabled(self, capsys):
        n = Notifier("", "")
        n.send("test message")
        captured = capsys.readouterr()
        assert "NOTIFY" in captured.err or "test message" in captured.err

    def test_default_api_is_public_telegram(self):
        assert DEFAULT_TG_API == "https://api.telegram.org"
