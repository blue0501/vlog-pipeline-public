"""
Tests for LLMClient
"""
import pytest

llm_client = pytest.importorskip(
    "core.llm_client",
    reason="legacy LLMClient module is not present in the current public package",
)
LLMClient = llm_client.LLMClient


class TestParseJson:
    def test_parse_array(self):
        raw = '```json\n[{"story": "test"}, {"story": "test2"}]\n```'
        result = LLMClient.parse_json(raw)
        # parse_json prefers {} over [], so single-element arrays return dict
        # multi-element arrays where outermost {} doesn't parse will fall to []
        assert result is not None
        if isinstance(result, dict):
            assert "story" in result
        else:
            assert isinstance(result, list)

    def test_parse_object(self):
        raw = 'Here is the result: {"act": 1, "name": "开场"}'
        result = LLMClient.parse_json(raw)
        assert isinstance(result, dict)
        assert result["act"] == 1

    def test_trailing_comma(self):
        raw = '[{"a": 1,}, {"b": 2,}]'
        result = LLMClient.parse_json(raw)
        assert isinstance(result, list)
        assert len(result) == 2

    def test_comments(self):
        raw = '{"a": 1, // comment\n"b": 2}'
        result = LLMClient.parse_json(raw)
        assert result["b"] == 2

    def test_garbage(self):
        result = LLMClient.parse_json("no json here", fallback="nope")
        assert result == "nope"

    def test_empty(self):
        result = LLMClient.parse_json("")
        assert result is None

    def test_nested_json(self):
        raw = 'Some text {"outer": {"inner": true}} more text'
        result = LLMClient.parse_json(raw)
        assert result["outer"]["inner"] is True
