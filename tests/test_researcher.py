"""
Tests for Researcher
"""
import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

researcher_module = pytest.importorskip(
    "core.researcher",
    reason="legacy Researcher module is not present in the current public package",
)
Researcher = researcher_module.Researcher


class TestResearcher:
    def setup_method(self):
        self.tmp = tempfile.mkdtemp()
        self.data_dir = Path(self.tmp) / "data" / "2026-04-03"
        self.logs_dir = Path(self.tmp) / "logs"
        self.data_dir.mkdir(parents=True)
        self.logs_dir.mkdir(parents=True)
        self.llm = MagicMock()
        self.researcher = Researcher(self.llm, self.data_dir, self.logs_dir)

    def test_get_current_era_default(self):
        era = self.researcher.get_current_era()
        assert "炎黄" in era or "公元前" in era

    def test_update_and_get_era(self):
        self.researcher.update_era("约公元前1600年·商朝")
        era = self.researcher.get_current_era()
        assert "商朝" in era

    def test_get_produced_titles_empty(self):
        titles = self.researcher.get_produced_titles()
        assert titles == []

    def test_get_produced_titles_reads_log(self):
        log_file = self.logs_dir / "episodes.jsonl"
        log_file.write_text(
            json.dumps({"title": "Test Episode", "status": "done"}) + "\n"
        )
        titles = self.researcher.get_produced_titles()
        assert "Test Episode" in titles

    def test_load_all_stories(self):
        stories_dir = Path(__file__).parent.parent / "app" / "data" / "stories"
        if stories_dir.exists():
            result = self.researcher.load_all_stories()
            assert isinstance(result, list)
            assert len(result) > 0
            assert "story" in result[0]

    def test_get_available_stories_filters_produced(self):
        # Write a produced title
        log_file = self.logs_dir / "episodes.jsonl"
        log_file.write_text(
            json.dumps({"title": "盘古开天辟地", "status": "done"}) + "\n"
        )
        available = self.researcher.get_available_stories()
        titles = [s["story"] for s in available]
        assert "盘古开天辟地" not in titles
