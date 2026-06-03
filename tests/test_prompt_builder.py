"""
Tests for PromptBuilder
"""
import pytest

prompt_builder = pytest.importorskip(
    "core.prompt_builder",
    reason="legacy PromptBuilder module is not present in the current public package",
)
PromptBuilder = prompt_builder.PromptBuilder


class TestPromptBuilder:
    def setup_method(self):
        self.builder = PromptBuilder()
        self.act_data = {
            "video_prompt_en": "Chinese ink painting, warrior on wall, 8K",
            "audio_desc": "Ambient: war drums. Music: epic orchestral",
        }

    def test_basic_build(self):
        result = self.builder.build(self.act_data, frame_count=3)
        assert "@Image1" in result
        assert "@Image2" in result
        assert "@Image3" in result
        assert "war drums" in result
        assert "Chinese ink painting" in result

    def test_with_prev_frame(self):
        """Tail frame from prev clip becomes @Image1 as 首帧."""
        result = self.builder.build(self.act_data, frame_count=2, has_prev_frame=True)
        assert "@Image1 作为首帧" in result  # tail frame
        assert "@Image2" in result           # act frame 1
        assert "@Image3" in result           # act frame 2
        assert "@Video" not in result        # no video reference

    def test_no_prev_frame(self):
        result = self.builder.build(self.act_data, frame_count=2)
        assert "@Image1 作为开场画面" in result
        assert "@Image2 作为本段高潮画面" in result
        assert "@Image3" not in result

    def test_no_audio(self):
        act = {"video_prompt_en": "some prompt"}
        result = self.builder.build(act, frame_count=1)
        assert "@Image1" in result
        assert "some prompt" in result

    def test_single_frame(self):
        result = self.builder.build(self.act_data, frame_count=1)
        assert "@Image1 作为开场画面" in result
        assert "@Image2" not in result

    def test_image_roles(self):
        result = self.builder.build(self.act_data, frame_count=3)
        assert "开场画面" in result
        assert "过渡画面" in result
        assert "高潮画面" in result

    def test_prev_frame_image_count(self):
        """With prev_frame + 3 act frames = 4 total images."""
        result = self.builder.build(self.act_data, frame_count=3, has_prev_frame=True)
        assert "@Image1 作为首帧" in result
        assert "@Image4" in result  # 1(tail) + 3(frames)
        assert "@Image5" not in result

    def test_style_base_injection(self):
        """STYLE_BASE is injected at the top of every prompt for style locking."""
        style = "Q版3D动漫风格，皮克斯级渲染"
        result = self.builder.build(self.act_data, frame_count=2, style_base=style)
        assert "【画风基调】" in result
        assert "Q版3D动漫风格" in result
        # Style base should appear before image references
        style_pos = result.index("画风基调")
        image_pos = result.index("@Image1")
        assert style_pos < image_pos

    def test_no_style_base(self):
        """Without style_base, no style header is added."""
        result = self.builder.build(self.act_data, frame_count=2)
        assert "画风基调" not in result

    def test_transition_hint_non_last_act(self):
        """Non-last acts get a transition hint for occlusion push."""
        result = self.builder.build(self.act_data, frame_count=2, is_last_act=False)
        assert "遮挡物" in result
        assert "最后2秒" in result

    def test_no_transition_hint_last_act(self):
        """Last act should NOT have transition hint."""
        result = self.builder.build(self.act_data, frame_count=2, is_last_act=True)
        assert "遮挡物" not in result

    def test_transition_hint_default_is_non_last(self):
        """Default is_last_act=False, so transition hint should appear."""
        result = self.builder.build(self.act_data, frame_count=2)
        assert "遮挡物" in result
