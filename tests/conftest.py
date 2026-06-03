"""
Shared test fixtures
"""
import sys
from pathlib import Path

# 让 tests/ 能直接 import app 下的模块
sys.path.insert(0, str(Path(__file__).parent.parent / "app"))
