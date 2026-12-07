"""两段式确认（actions.py）：顾客要亲手输入「确认」，AI 不能偷跑"""

import pytest

import actions
from actions import ActionGate


@pytest.fixture
def gate(monkeypatch):
    committed = []
    monkeypatch.setitem(actions.COMMITS, "booking", lambda payload: committed.append(payload) or {"success": True})
    monkeypatch.setattr(actions.notifications, "send_for", lambda kind, result: (False, None))   # 不寄信
    g = ActionGate()
    g.new_turn("我要预约")
    g.stage("booking", {"name": "陈小明"}, "摘要")
    g.committed = committed
    return g


def test_same_turn_cannot_confirm(gate):
    assert not gate.confirm()["success"]   # 顾客还没看到摘要
    assert gate.committed == []


def test_only_the_word_confirm_counts(gate):
    for reply in ("好", "OK", "可以", "不要"):
        gate.new_turn(reply)
        assert not gate.confirm()["success"]
    assert gate.committed == []


def test_confirm_with_punctuation_commits_once(gate):
    gate.new_turn("确认！")
    assert gate.confirm()["success"]
    assert not gate.confirm()["success"]   # 同一个动作不会被执行两次
    assert len(gate.committed) == 1
