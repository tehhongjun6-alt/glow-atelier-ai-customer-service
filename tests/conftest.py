"""测试共用的设定：不连网络、不花钱，每次结果都一样

和 evals（AI 考试）不同：这里完全不叫 DeepSeek，只测"代码写的规则"。
所以几秒就跑完，GitHub 每次 push 都可以跑（CI）。

用法（在 AI Customer Service 1 这个文件夹里）：
    python -m pytest            跑全部测试
    python -m pytest -v         显示每一个测试的名字
"""

import os
import sys
from pathlib import Path

# 一定要在 import 项目的程序之前设定（.env 不会覆盖已经设定的值）
os.environ["LANGFUSE_TRACING_ENABLED"] = "false"   # 不送 trace 到 Langfuse
os.environ["TELEGRAM_BOT_TOKEN"] = ""              # 绝不送真的 Telegram 通知
os.environ["TELEGRAM_CHAT_ID"] = ""
os.environ["TELEGRAM_SUPPORT_BOT_TOKEN"] = ""      # 客服机器人也不连

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # 让测试 import 得到项目的程序

import pytest

from evals.fake_world import FakeWorld


@pytest.fixture
def world():
    """一个假的世界：假数据库、假日历、假寄信、假 Telegram（和 evals 共用 evals/fake_world.py）。"""
    w = FakeWorld()
    w.install()
    return w
