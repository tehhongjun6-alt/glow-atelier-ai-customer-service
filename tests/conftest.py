"""测试共用的设定：不连网络、不花钱，每次结果都一样
Shared test setup: no network, no cost, the same result every time

和 evals（AI 考试）不同：这里完全不叫 DeepSeek，只测"代码写的规则"。
Unlike evals (the AI exams), DeepSeek is never called here; only rules written in code are tested.
所以几秒就跑完，GitHub 每次 push 都可以跑（CI）。
So it finishes in seconds and GitHub can run it on every push (CI).

用法（在项目文件夹里）：
Usage (in the project folder):
    python -m pytest            跑全部测试
    python -m pytest            run all tests
    python -m pytest -v         显示每一个测试的名字
    python -m pytest -v         show the name of every test
"""

import os
import sys
from pathlib import Path

# 一定要在 import 项目的程序之前设定（.env 不会覆盖已经设定的值）
# Must be set before importing project code (.env never overrides values already set)
# 不送 trace 到 Langfuse
# Send no traces to Langfuse
os.environ["LANGFUSE_TRACING_ENABLED"] = "false"
# 绝不送真的 Telegram 通知
# Never send real Telegram notices
os.environ["TELEGRAM_BOT_TOKEN"] = ""
os.environ["TELEGRAM_CHAT_ID"] = ""
# 客服机器人也不连
# The support bot never connects either
os.environ["TELEGRAM_SUPPORT_BOT_TOKEN"] = ""

# 让测试 import 得到项目的程序
# Let the tests import the project code
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from evals.fake_world import FakeWorld


@pytest.fixture
def world():
    """一个假的世界：假数据库、假日历、假寄信、假 Telegram（和 evals 共用 evals/fake_world.py）。
    A fake world: fake database, calendar, email and Telegram (shared with evals via evals/fake_world.py).
    """
    w = FakeWorld()
    w.install()
    return w
