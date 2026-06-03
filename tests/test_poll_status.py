"""
Tests for Dreamina poll status handling in relay and generator.

Ensures all possible gen_status values from Dreamina API are correctly
recognized, especially "fail" vs "failed" which caused an infinite poll bug.
"""
import json
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

relay_module = pytest.importorskip(
    "core.relay",
    reason="legacy relay module is not present in the current public package",
)
polling_module = pytest.importorskip(
    "core.polling",
    reason="legacy polling module is not present in the current public package",
)
_retry_strategy = relay_module._retry_strategy
poll_generation = polling_module.poll_generation


class FakeDreamina:
    """Mock DreaminaClient that returns configurable query_result responses."""

    def __init__(self, responses: list[dict]):
        self._responses = list(responses)
        self._call_count = 0

    def query_result(self, submit_id: str) -> dict:
        if self._call_count < len(self._responses):
            r = self._responses[self._call_count]
        else:
            r = self._responses[-1]
        self._call_count += 1
        return r

    def download(self, url: str, path: Path, retries: int = 3):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake video data")


# ── Relay _poll_result tests ──────────────────────────────────────────────────

class TestPollGeneration:
    @patch("core.polling.time.sleep")
    @patch("core.polling.state")
    def test_success_status(self, mock_state, mock_sleep):
        dreamina = FakeDreamina([
            {"gen_status": "success", "result_json": {"videos": [{"video_url": "http://example.com/v.mp4"}]}}
        ])
        result, reason = poll_generation(dreamina, "abc123", "ep_01", "video", "act1 video")
        assert result is not None
        assert reason == ""

    @patch("core.polling.time.sleep")
    @patch("core.polling.state")
    def test_done_status(self, mock_state, mock_sleep):
        dreamina = FakeDreamina([
            {"gen_status": "done", "result_json": {"images": [{"image_url": "http://example.com/img.png"}]}}
        ])
        result, reason = poll_generation(dreamina, "abc123", "ep_01", "image", "act1/frame1")
        assert result is not None

    @patch("core.polling.time.sleep")
    @patch("core.polling.state")
    def test_fail_status(self, mock_state, mock_sleep):
        """Dreamina returns 'fail' (not 'failed') for TNS rejection."""
        dreamina = FakeDreamina([
            {"gen_status": "fail", "fail_reason": "pre-TNS check did not pass"}
        ])
        result, reason = poll_generation(dreamina, "abc123", "ep_01", "video", "act1 video")
        assert result is None
        assert "TNS" in reason
        mock_sleep.assert_not_called()

    @patch("core.polling.time.sleep")
    @patch("core.polling.state")
    def test_failed_status(self, mock_state, mock_sleep):
        dreamina = FakeDreamina([
            {"gen_status": "failed", "fail_reason": "generation error"}
        ])
        result, reason = poll_generation(dreamina, "abc123", "ep_01", "video", "act1 video")
        assert result is None
        assert "generation error" in reason

    @patch("core.polling.time.sleep")
    @patch("core.polling.state")
    def test_querying_then_success(self, mock_state, mock_sleep):
        dreamina = FakeDreamina([
            {"gen_status": "querying", "queue_info": {"queue_idx": 5}},
            {"gen_status": "querying", "queue_info": {"queue_idx": 0}},
            {"gen_status": "success", "result_json": {"videos": [{"video_url": "http://example.com/v.mp4"}]}}
        ])
        result, reason = poll_generation(dreamina, "abc123", "ep_01", "video", "act1 video")
        assert result is not None
        assert mock_sleep.call_count == 2

    @patch("core.polling.time.sleep")
    @patch("core.polling.state")
    def test_querying_then_fail(self, mock_state, mock_sleep):
        dreamina = FakeDreamina([
            {"gen_status": "querying", "queue_info": {"queue_idx": 3}},
            {"gen_status": "fail", "fail_reason": "content violation"}
        ])
        result, reason = poll_generation(dreamina, "abc123", "ep_01", "video", "act1 video")
        assert result is None
        assert "content violation" in reason
        assert mock_sleep.call_count == 1

    # No max_polls — Dreamina always returns terminal status, poll runs until done/fail


# ── Retry strategy tests ─────────────────────────────────────────────────────

class TestRetryStrategy:
    def test_face_detection(self):
        assert _retry_strategy("识别到你上传的素材中包含人脸信息") == "regen_all"

    def test_tns_check(self):
        assert _retry_strategy("generation failed: pre-TNS check did not pass") == "regen_all"

    def test_material_issue(self):
        assert _retry_strategy("素材不符合要求") == "regen_all"

    def test_image_issue(self):
        assert _retry_strategy("image content rejected") == "regen_all"

    def test_content_violation(self):
        assert _retry_strategy("content violation detected") == "regen_prompt"

    def test_moderation(self):
        assert _retry_strategy("moderation rejected") == "regen_prompt"

    def test_compliance(self):
        assert _retry_strategy("AigcComplianceConfirmationRequired") == "regen_prompt"

    def test_transient_error(self):
        assert _retry_strategy("internal server error") == "retry"

    def test_unknown_error(self):
        assert _retry_strategy("final generation failed") == "retry"

    def test_empty_reason(self):
        assert _retry_strategy("") == "retry"


    # Generator uses poll_generation internally — covered by TestPollGeneration above


# ── PromptBuilder narration test ─────────────────────────────────────────────

class TestPromptBuilderNarration:
    def test_narration_not_in_dreamina_prompt(self):
        """Narration is overlaid via FFmpeg TTS, NOT sent to Dreamina."""
        from core.prompt_builder import PromptBuilder
        act = {
            "video_prompt_cn": "史诗风格画面",
            "audio_desc": "环境音：战鼓。配乐：交响乐",
            "narration_cn": "盘古沉睡万八千年",
        }
        result = PromptBuilder.build(act, frame_count=1)
        assert "盘古沉睡万八千年" not in result  # narration NOT sent to Dreamina
        assert "史诗风格画面" in result

    def test_video_prompt_cn_preferred(self):
        from core.prompt_builder import PromptBuilder
        act = {
            "video_prompt_cn": "中文画面描述",
            "video_prompt_en": "English prompt",
        }
        result = PromptBuilder.build(act, frame_count=1)
        assert "中文画面描述" in result
        assert "English prompt" not in result

    def test_fallback_to_en(self):
        from core.prompt_builder import PromptBuilder
        act = {"video_prompt_en": "English fallback"}
        result = PromptBuilder.build(act, frame_count=1)
        assert "English fallback" in result


# ── TTS先行：plan_segments tests ──────────────────────────────────────────────

class TestPlanSegments:
    def test_short_narration(self):
        from core.relay import plan_segments
        assert plan_segments(8.3) == [8]

    def test_exact_15(self):
        from core.relay import plan_segments
        assert plan_segments(15.0) == [15]

    def test_under_15(self):
        from core.relay import plan_segments
        assert plan_segments(12.7) == [13]

    def test_minimum_clamp(self):
        from core.relay import plan_segments
        assert plan_segments(2.0) == [5]

    def test_split_18(self):
        """18s → two segments of 9s each."""
        from core.relay import plan_segments
        assert plan_segments(18.0) == [9, 9]

    def test_split_16(self):
        """16s → two segments of 8s each."""
        from core.relay import plan_segments
        assert plan_segments(16.0) == [8, 8]

    def test_split_25(self):
        """25s → two segments: 13 + 12."""
        from core.relay import plan_segments
        result = plan_segments(25.0)
        assert len(result) == 2
        assert sum(result) == 25
        assert all(5 <= s <= 15 for s in result)

    def test_split_32(self):
        """32s → three segments."""
        from core.relay import plan_segments
        result = plan_segments(32.0)
        assert len(result) == 3
        assert sum(result) == 32
        assert all(5 <= s <= 15 for s in result)

    def test_all_segments_valid_range(self):
        """All segments must be 5-15s for various inputs."""
        from core.relay import plan_segments
        for dur in [5, 10, 15, 16, 18, 20, 25, 30, 45, 60]:
            result = plan_segments(float(dur))
            assert all(5 <= s <= 15 for s in result), f"dur={dur} → {result}"
            assert sum(result) == max(5, dur), f"dur={dur} → sum={sum(result)}"
