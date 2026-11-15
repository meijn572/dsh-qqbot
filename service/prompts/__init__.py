"""任务提示词。每个任务一个模块。

只放内容，不放逻辑 —— 逻辑在 tasks.py，取数在 inputs.py。
"""
from __future__ import annotations

from pathlib import Path
import sys

# 让 `from prompts.profile import ...` 在服务端任意位置都能用
_HERE = Path(__file__).resolve().parent
if str(_HERE.parent) not in sys.path:
    sys.path.insert(0, str(_HERE.parent))
